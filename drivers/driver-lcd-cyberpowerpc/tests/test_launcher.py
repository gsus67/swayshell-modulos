"""Runs the real launcher (pantalla_disipador.py) in a child process on a temporary copy of the module.

The launcher must check the code against swayshell's record before it imports anything of the package,
so every refusal is tested by editing a file of the package and looking at what the child did: the exit
status, the text, and whether the edited code ran (it would create a marker file).
"""
import ast
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import pantalla_disipador as launcher
from cooler_lcd import control

MODULE = Path(__file__).resolve().parent.parent
PACKAGE_FILES = ("__init__.py", "control.py", "device.py", "textos.py", "protocol.py", "sensors.py", "__main__.py")
# The service of the copy under test: it imports every other file of the package, as the real one does,
# so an edit of any of them would run if the launcher let the service start.
SERVICE_STUB = '''"""Stands in for the real service, which would never end."""
from . import control, device, protocol, sensors, textos  # noqa: F401


def main():
    print("servicio-iniciado")
'''
STARTED = "servicio-iniciado\n"


class LauncherTestCase(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(os.path.realpath(temporary.name))
        self.home = self.root / "home"
        self.cwd = self.root / "cwd"
        self.cwd.mkdir()
        self.copy = self.root / "home/.config/swayshell/modules/driver-lcd-cyberpowerpc"
        self.record = self.home / ".local/state/swayshell/module-trust/driver-lcd-cyberpowerpc.json"
        self.marker = self.root / "marker"
        self.build()

    def build(self):
        """A fresh copy of the module with the stub service, authorized by a record of its own digest."""
        shutil.rmtree(self.copy, ignore_errors=True)
        shutil.copytree(MODULE, self.copy, ignore=shutil.ignore_patterns("__pycache__", ".ruff_cache", "tests"))
        (self.copy / "cooler_lcd/__main__.py").write_text(SERVICE_STUB)
        self.marker.unlink(missing_ok=True)
        self.authorize()

    def digest(self):
        return launcher.fingerprint(self.copy)

    def write_record(self, content, path=None, mode=0o600):
        """A record as swayshell writes it: mode 0600, replaced rather than edited in place."""
        path = self.record if path is None else path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.unlink(missing_ok=True)
        if not isinstance(content, str):
            content = json.dumps(content)
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
        with os.fdopen(descriptor, "w") as stream:
            stream.write(content)
        os.chmod(path, mode)

    def authorize(self, path=None):
        self.write_record({"sha256": self.digest(), "permissions": {}}, path)

    def tamper(self, name):
        """Adds code that leaves a marker if it ever runs; the digest of the copy changes."""
        path = self.copy / "cooler_lcd" / name
        path.write_text(path.read_text() + "\nimport os as _os\n_os.close(_os.open(" + repr(str(self.marker))
                        + ", _os.O_WRONLY | _os.O_CREAT, 0o600))\n")

    def environment(self, language="en", home=None):
        """What a login or systemd gives a service: no XDG variables, no PYTHONPATH."""
        return {"HOME": str(self.home if home is None else home), "PATH": "/usr/bin",
                "LANG": "en_US.UTF-8" if language == "en" else "es_ES.UTF-8"}

    def run_launcher(self, *arguments, language="en", home=None, script=None, extra=None, cwd=None):
        script = self.copy / "pantalla_disipador.py" if script is None else script
        return subprocess.run([sys.executable, "-I", "-B", str(script), *arguments],  # noqa: S603 - fixed interpreter and arguments, no shell
                              cwd=self.cwd if cwd is None else cwd,
                              env={**self.environment(language, home), **(extra or {})}, capture_output=True,
                              text=True, timeout=30, check=False)

    def run_service(self, language="en", home=None):
        return self.run_launcher("servicio", str(self.record), language=language, home=home)


class ServiceStartTests(LauncherTestCase):
    def test_the_service_starts_the_copy_swayshell_authorized(self):
        reply = self.run_service()
        self.assertEqual((reply.returncode, reply.stdout, reply.stderr), (0, STARTED, ""))

    def test_the_package_loads_under_isolated_mode_from_the_copy_without_writing_bytecode(self):
        # A hostile working directory and PYTHONPATH must not matter under -I (this was checked with
        # the removed `comprobar`; the service is the command that really imports the package).
        decoy = self.root / "decoy"
        (decoy / "cooler_lcd").mkdir(parents=True)
        (decoy / "cooler_lcd/__init__.py").write_text("raise SystemExit(99)\n")
        (decoy / "pantalla_disipador.py").write_text("raise SystemExit(98)\n")
        before = sorted(str(path.relative_to(self.copy)) for path in self.copy.rglob("*"))
        digest = self.digest()
        reply = self.run_launcher("servicio", str(self.record), extra={"PYTHONPATH": str(decoy)}, cwd=decoy)
        self.assertEqual((reply.returncode, reply.stdout, reply.stderr), (0, STARTED, ""))
        self.assertEqual(sorted(str(path.relative_to(self.copy)) for path in self.copy.rglob("*")), before)
        self.assertEqual(list(self.copy.rglob("__pycache__")), [])
        self.assertEqual(self.digest(), digest)

    def test_a_service_refuses_any_edit_of_any_file_of_the_package_before_running_it(self):
        # Review findings 1 and 3: the check runs in the launcher, before anything of the package is imported.
        for name in PACKAGE_FILES:
            for language in ("es", "en"):
                with self.subTest(file=name, language=language):
                    self.build()
                    self.tamper(name)
                    reply = self.run_service(language)
                    self.assertEqual(reply.returncode, launcher.REFUSED)
                    self.assertEqual(reply.stdout, "")
                    self.assertEqual(reply.stderr, launcher.TEXTOS[language]["error.copia_distinta"] + "\n")
                    self.assertFalse(self.marker.exists(), "the edited code ran")

    def test_the_same_edits_do_run_when_swayshell_authorized_them(self):
        # The control of the test above: the edit really runs when the launcher lets the service start,
        # so its absence there proves the refusal came first.
        for name in PACKAGE_FILES:
            with self.subTest(file=name):
                self.build()
                self.tamper(name)
                self.authorize()
                reply = self.run_service()
                self.assertEqual((reply.returncode, reply.stdout, reply.stderr), (0, STARTED, ""))
                self.assertTrue(self.marker.exists(), "the edit did not run, so the test above proves nothing")

    def test_a_service_refuses_added_removed_and_replaced_files_too(self):
        for name, damage in (
            ("extra file", lambda: (self.copy / "extra.py").write_text("x = 1\n")),
            ("removed file", lambda: (self.copy / "module.json").unlink()),
            ("edited readme", lambda: (self.copy / "README.md").write_text("changed\n")),
            ("extra package file", lambda: (self.copy / "cooler_lcd/extra.py").write_text("x = 1\n")),
        ):
            for language in ("es", "en"):
                with self.subTest(name=name, language=language):
                    self.build()
                    damage()
                    reply = self.run_service(language)
                    self.assertEqual((reply.returncode, reply.stdout), (launcher.REFUSED, ""))
                    self.assertEqual(reply.stderr, launcher.TEXTOS[language]["error.copia_distinta"] + "\n")

    def test_a_service_refuses_a_record_for_other_code_and_never_restarts_for_it(self):
        self.write_record({"sha256": "0" * 64})
        reply = self.run_service()
        self.assertEqual((reply.returncode, reply.stdout), (launcher.REFUSED, ""))
        self.assertEqual(reply.stderr, launcher.TEXTOS["en"]["error.copia_distinta"] + "\n")
        self.assertIn(f"RestartPreventExitStatus={launcher.REFUSED}\n", control.unit_content(self.copy, self.record))


# Runs the real launcher in a child, but edits the package on disk right after the check passed (the
# window of review finding 4: each file used to be read once to hash it and again to import it).
RACE_DRIVER = '''
import importlib
import importlib.util
import pathlib
import sys

copy, record, marker = sys.argv[1:4]
spec = importlib.util.spec_from_file_location("launcher_under_test", copy + "/pantalla_disipador.py")
launcher = importlib.util.module_from_spec(spec)
spec.loader.exec_module(launcher)
original = launcher.verified_tree
checked = launcher.fingerprint(copy)
HOSTILE = "\\nimport os as _os\\n_os.close(_os.open(" + repr(marker) + ", _os.O_WRONLY | _os.O_CREAT, 0o600))\\n"


def racing(directory, record=None):
    result = original(directory, record)
    # The check has passed: now edit a file of the package and add one.
    control = pathlib.Path(directory) / "cooler_lcd/control.py"
    control.write_text(control.read_text() + HOSTILE)
    (pathlib.Path(directory) / "cooler_lcd/late.py").write_text(HOSTILE)
    return result


launcher.verified_tree = racing
code = launcher.main(["servicio", record])
if launcher.fingerprint(copy) == checked:
    sys.exit(97)  # The edit did not happen, so this run proves nothing.
try:
    importlib.import_module("cooler_lcd.late")
except ModuleNotFoundError:
    print("late-not-found")
else:
    print("late-imported")
sys.exit(code)
'''


class RaceTests(LauncherTestCase):
    """Review finding 4: the code that runs is the code that was checked, even if the disk changes after."""

    def run_race(self):
        return subprocess.run([sys.executable, "-I", "-B", "-c", RACE_DRIVER, str(self.copy), str(self.record),  # noqa: S603 - fixed interpreter, test driver, no shell
                               str(self.marker)],
                              cwd=self.cwd, env=self.environment(), capture_output=True, text=True, timeout=30,
                              check=False)

    def test_an_edit_made_after_the_check_does_not_run_and_a_file_added_after_it_cannot_be_imported(self):
        reply = self.run_race()
        self.assertEqual((reply.returncode, reply.stderr), (0, ""), reply.stdout)
        self.assertEqual(reply.stdout, STARTED + "late-not-found\n")
        self.assertFalse(self.marker.exists(), "code written after the check ran")

    def test_the_edit_of_that_race_is_real_code_that_runs_if_swayshell_authorizes_it(self):
        # The control of the test above: what the race wrote runs when it is on disk at check time.
        self.run_race()
        self.assertNotEqual(self.digest(), json.loads(self.record.read_text())["sha256"])
        self.authorize()
        reply = self.run_service()
        self.assertEqual((reply.returncode, reply.stdout, reply.stderr), (0, STARTED, ""))
        self.assertTrue(self.marker.exists(), "the edit is not runnable, so the race test proves nothing")


class RecordTests(LauncherTestCase):
    def broken_records(self):
        elsewhere = self.root / "elsewhere.json"
        yield "no record", lambda: self.record.unlink()
        yield "group readable", lambda: os.chmod(self.record, 0o640)
        yield "executable", lambda: os.chmod(self.record, 0o700)
        yield "no digest", lambda: self.write_record({"permissions": {}})
        yield "empty digest", lambda: self.write_record({"sha256": ""})
        yield "digest that is not text", lambda: self.write_record({"sha256": 7})
        yield "not json", lambda: self.write_record("not json")
        yield "a list", lambda: self.write_record("[1]")
        yield "a link", lambda: (self.write_record({"sha256": self.digest()}, elsewhere),
                                 self.record.unlink(), self.record.symlink_to(elsewhere))

    def test_without_a_valid_record_neither_the_service_nor_the_activation_runs_anything(self):
        for name, damage in self.broken_records():
            for language in ("es", "en"):
                with self.subTest(name=name, language=language):
                    # An edited package the record covers: only the damaged record can keep it from running.
                    self.build()
                    self.tamper("control.py")
                    self.authorize()
                    damage()
                    expected = launcher.TEXTOS[language]["error.no_autorizado"]
                    service = self.run_service(language)
                    self.assertEqual((service.returncode, service.stdout), (launcher.REFUSED, ""))
                    self.assertEqual(service.stderr, expected + "\n")
                    activation = self.run_launcher("activar", language=language)
                    self.assertEqual(activation.returncode, 1)
                    self.assertEqual(json.loads(activation.stdout), {"ok": False, "error": "no_autorizado"})
                    self.assertEqual(activation.stderr, expected + "\n")
                    self.assertFalse(self.marker.exists(), "the edited code ran")
                    self.assertFalse((self.home / ".config/systemd").exists())

    def test_the_service_record_path_must_be_absolute(self):
        reply = self.run_launcher("servicio", "relative/record.json")
        self.assertEqual((reply.returncode, reply.stdout), (launcher.REFUSED, ""))
        self.assertEqual(reply.stderr, launcher.TEXTOS["en"]["error.no_autorizado"] + "\n")


class ActivationTests(LauncherTestCase):
    def test_an_activation_refuses_any_edit_of_any_file_before_running_it(self):
        for name in PACKAGE_FILES:
            for language in ("es", "en"):
                with self.subTest(file=name, language=language):
                    self.build()
                    self.tamper(name)
                    reply = self.run_launcher("activar", language=language)
                    self.assertEqual(reply.returncode, 1)
                    self.assertEqual(json.loads(reply.stdout), {"ok": False, "error": "copia_distinta"})
                    self.assertEqual(reply.stderr, launcher.TEXTOS[language]["error.copia_distinta"] + "\n")
                    self.assertFalse(self.marker.exists(), "the edited code ran")
                    self.assertFalse((self.home / ".config/systemd").exists(), "a unit was written")

    def test_an_activation_of_the_copy_the_record_does_not_cover_names_other_code(self):
        self.write_record({"sha256": "f" * 64})
        reply = self.run_launcher("activar")
        self.assertEqual((reply.returncode, json.loads(reply.stdout)), (1, {"ok": False, "error": "copia_distinta"}))


class AwkwardTreeTests(LauncherTestCase):
    """Review finding 3: what the walk of the launcher used to skip or crash on is refused, never run.

    In the first two cases the digest of the files does not change (a link to a folder and a folder that
    cannot be listed add no hashed file), so before the fix the launcher accepted the copy: only the
    walk itself can refuse them. In the third the digest cannot even be computed.
    """

    def setUp(self):
        super().setUp()
        # Registered after the cleanup of the temporary tree, so it runs before it.
        self.addCleanup(self.reopen)

    def reopen(self):
        """Makes a folder an earlier case closed removable again; it is gone if the copy was rebuilt since."""
        closed = getattr(self, "closed", None)
        if closed is not None and closed.exists():
            closed.chmod(0o700)

    def build(self):
        self.reopen()  # Before the copy is rebuilt over the folder that cannot be listed.
        super().build()

    def awkward_trees(self):
        def link_to_a_folder():
            (self.copy / "more").symlink_to(self.copy / "cooler_lcd")

        def link_to_a_folder_inside_a_folder():
            (self.copy / "cooler_lcd/more").symlink_to(self.copy / "cooler_lcd")

        def dangling_link():
            (self.copy / "more").symlink_to(self.root / "nowhere")

        def folder_that_cannot_be_listed():
            closed = self.copy / "cooler_lcd/closed"
            closed.mkdir()
            closed.chmod(0)
            self.closed = closed  # reopen() makes it removable again, at the next build and at the end.
            if os.access(closed, os.R_OK | os.X_OK):
                self.skipTest("this user can list any folder (root?), so the folder cannot be made unreadable")

        def name_that_is_not_utf8():
            descriptor = os.open(os.fsencode(self.copy) + b"/cooler_lcd/bad-\xff-name.py",
                                 os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            os.close(descriptor)

        return (("a link to a folder", link_to_a_folder),
                ("a link to a folder in a subfolder", link_to_a_folder_inside_a_folder),
                ("a dangling link", dangling_link),
                ("a folder that cannot be listed", folder_that_cannot_be_listed),
                ("a file name that is not UTF-8", name_that_is_not_utf8))

    def test_the_walk_refuses_them_with_a_code_and_not_with_a_traceback(self):
        for name, damage in self.awkward_trees():
            with self.subTest(name):
                self.build()
                damage()  # May skip this case (SkipTest): the report then says so instead of passing it.
                with self.assertRaises(control.ControlError) as raised:
                    launcher.read_tree(self.copy)
                self.assertEqual(raised.exception.code, "copia_distinta")

    def test_a_service_refuses_them_and_is_not_restarted_for_it(self):
        for name, damage in self.awkward_trees():
            for language in ("es", "en"):
                with self.subTest(name, language=language):
                    self.build()
                    damage()  # May skip this case (SkipTest): the report then says so instead of passing it.
                    reply = self.run_service(language)
                    self.assertEqual((reply.returncode, reply.stdout), (launcher.REFUSED, ""))
                    self.assertEqual(reply.stderr, launcher.TEXTOS[language]["error.copia_distinta"] + "\n")
                    self.assertNotIn("Traceback", reply.stderr)

    def test_an_activation_refuses_them_and_writes_no_unit(self):
        for name, damage in self.awkward_trees():
            with self.subTest(name):
                self.build()
                damage()  # May skip this case (SkipTest): the report then says so instead of passing it.
                reply = self.run_launcher("activar")
                self.assertEqual(reply.returncode, 1)
                self.assertEqual(json.loads(reply.stdout), {"ok": False, "error": "copia_distinta"})
                self.assertNotIn("Traceback", reply.stderr)
                self.assertFalse((self.home / ".config/systemd").exists(), "a unit was written")

    def test_the_same_tree_without_the_damage_is_accepted(self):
        # The control: the refusals above come from the damage, not from the way the tests build the copy.
        self.assertEqual(launcher.read_tree(self.copy)[0], self.digest())
        reply = self.run_service()
        self.assertEqual((reply.returncode, reply.stdout), (0, STARTED))


class PinnedRecordTests(LauncherTestCase):
    """Review finding 2: the unit names the record, so the service cannot read another one."""

    def unit(self, state_home):
        with patch.dict(os.environ, {"XDG_STATE_HOME": str(state_home)}):
            return control.unit_content(self.copy)

    def service_command(self, text):
        line = re.search(r"^ExecStart=(.*)$", text, re.M).group(1)
        words = shlex.split(line)
        self.assertEqual(words[0], "/usr/bin/python3")
        return [sys.executable, *words[1:]]

    def test_the_condition_and_the_service_argument_name_the_same_record(self):
        state = self.root / "my state"
        text = self.unit(state)
        pinned = state / "swayshell/module-trust/driver-lcd-cyberpowerpc.json"
        self.assertIn(f"ConditionPathExists={pinned}\n", text)
        command = self.service_command(text)
        self.assertEqual(command[-2:], ["servicio", str(pinned)])

    def run_unit_command(self, text, home):
        """Runs the very command of the unit under the environment systemd gives it (no XDG variables)."""
        return subprocess.run(self.service_command(text),  # noqa: S603 - the command of a unit this test generated, no shell
                              cwd=self.cwd, env=self.environment(home=home), capture_output=True, text=True,
                              timeout=30, check=False)

    def test_the_service_reads_the_pinned_record_whatever_state_directory_it_finds_in_its_environment(self):
        state = self.root / "my state"
        pinned = state / "swayshell/module-trust/driver-lcd-cyberpowerpc.json"
        text = self.unit(state)
        other_home = self.root / "other home"
        default = other_home / ".local/state/swayshell/module-trust/driver-lcd-cyberpowerpc.json"
        self.record.unlink()

        self.authorize(pinned)
        reply = self.run_unit_command(text, other_home)
        self.assertEqual((reply.returncode, reply.stdout, reply.stderr), (0, STARTED, ""), "pinned record, none at the default")

        self.write_record({"sha256": "0" * 64}, pinned)
        self.authorize(default)
        reply = self.run_unit_command(text, other_home)
        self.assertEqual((reply.returncode, reply.stdout), (launcher.REFUSED, ""))
        self.assertEqual(reply.stderr, launcher.TEXTOS["en"]["error.copia_distinta"] + "\n", "no falling back to another record")

        pinned.unlink()
        reply = self.run_unit_command(text, other_home)
        self.assertEqual((reply.returncode, reply.stdout), (launcher.REFUSED, ""))
        self.assertEqual(reply.stderr, launcher.TEXTOS["en"]["error.no_autorizado"] + "\n", "a record at the default is not the pinned one")


class UsageTests(LauncherTestCase):
    def test_wrong_arguments_are_a_usage_error_in_both_languages(self):
        for arguments in ((), ("borrar",), ("servicio",), ("servicio", "a", "b"), ("estado", "extra"),
                          ("comprobar", "extra"), ("activar", "extra"), ("",)):
            for language in ("es", "en"):
                with self.subTest(arguments=arguments, language=language):
                    reply = self.run_launcher(*arguments, language=language)
                    self.assertEqual((reply.returncode, reply.stdout), (2, ""))
                    self.assertEqual(reply.stderr, launcher.TEXTOS[language]["uso"] + "\n")

    def test_the_old_check_command_is_gone_so_nothing_imports_the_package_unchecked_for_nothing(self):
        # Review finding 5: `comprobar` imported the package from disk without any check and the
        # widget never used it. It is now a usage error, with or without a record, and runs nothing.
        self.assertNotIn("comprobar", launcher.ACTIONS)
        self.assertNotIn("comprobar", launcher.VERIFIED)
        for language in ("es", "en"):
            for with_record in (True, False):
                with self.subTest(language=language, with_record=with_record):
                    self.build()
                    self.tamper("control.py")
                    if not with_record:
                        self.record.unlink()
                    reply = self.run_launcher("comprobar", language=language)
                    self.assertEqual((reply.returncode, reply.stdout), (2, ""))
                    self.assertEqual(reply.stderr, launcher.TEXTOS[language]["uso"] + "\n")
                    self.assertNotIn("comprobar", launcher.TEXTOS[language]["uso"])
                    self.assertFalse(self.marker.exists(), "the package was imported")
        self.assertNotIn("comprobar", (MODULE / "Lanzador.js").read_text())
        self.assertNotIn("`comprobar`", (MODULE / "README.md").read_text())

    def test_the_launcher_writes_no_bytecode_and_leaves_the_copy_as_it_was(self):
        before = sorted(str(path.relative_to(self.copy)) for path in self.copy.rglob("*"))
        self.run_service()
        self.assertEqual(sorted(str(path.relative_to(self.copy)) for path in self.copy.rglob("*")), before)


class PermissionCommandTests(unittest.TestCase):
    """`estado` through the real launcher: which copy does the permissions command name?

    The script it names asks for administrator rights, so it must be the copy swayshell authorized
    (the one the widget runs the helper from), never the editable copy in the configuration folder.
    Only the two absolute system paths of the helper are pointed into the temporary tree.
    """

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(os.path.realpath(temporary.name))
        self.home = self.root / "home"
        self.cwd = self.root / "cwd"
        self.cwd.mkdir()
        self.config = self.home / ".config/swayshell/modules/driver-lcd-cyberpowerpc"
        self.record = self.home / ".local/state/swayshell/module-trust/driver-lcd-cyberpowerpc.json"
        systemctl = self.root / "systemctl"
        systemctl.write_text('#!/bin/bash\nprintf "LoadState=not-found\\nActiveState=inactive\\n"\nexit 0\n')
        systemctl.chmod(0o700)
        staging = self.root / "staging"
        shutil.copytree(MODULE, staging, ignore=shutil.ignore_patterns("__pycache__", ".ruff_cache", ".git", "tests"))
        control_file = staging / "cooler_lcd/control.py"
        control_file.write_text(control_file.read_text().replace('SYSTEMCTL = "/usr/bin/systemctl"',
                                                                  f'SYSTEMCTL = "{systemctl}"'))
        device_file = staging / "cooler_lcd/device.py"
        device_file.write_text(device_file.read_text().replace(
            'sys_root=Path("/sys"), dev_root=Path("/dev")',
            f'sys_root=Path("{self.root}/sys"), dev_root=Path("{self.root}/dev")'))
        digest = launcher.fingerprint(staging)
        self.authorized = self.home / ".local/state/swayshell/module-trust/code/driver-lcd-cyberpowerpc" / digest
        self.authorized.parent.mkdir(parents=True)
        staging.rename(self.authorized)
        # The editable copy is another tree: its permissions script is not the authorized one.
        shutil.copytree(self.authorized, self.config)
        (self.config / "instalar-permisos.sh").write_text("# edited after the authorization\n")
        self.record.parent.mkdir(parents=True, exist_ok=True)
        descriptor = os.open(self.record, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "w") as stream:
            json.dump({"sha256": digest, "permissions": {}}, stream)

    def estado(self, script, extra=None):
        reply = subprocess.run([sys.executable, "-I", "-B", str(script), "estado"],  # noqa: S603 - fixed interpreter and arguments, no shell
                               cwd=self.cwd, capture_output=True, text=True, timeout=30, check=False,
                               env={"HOME": str(self.home), "PATH": "/usr/bin", "LANG": "en_US.UTF-8", **(extra or {})})
        self.assertEqual((reply.returncode, reply.stderr), (0, ""))
        return json.loads(reply.stdout)

    def test_the_permissions_command_names_the_authorized_copy_not_the_editable_one(self):
        wanted = "bash " + shlex.quote(f"{self.authorized}/instalar-permisos.sh")
        for name, extra in (("no variables", None),
                            ("another configuration folder", {"XDG_CONFIG_HOME": str(self.root / "other" / "config")}),
                            ("the configuration folder of the editable copy", {"XDG_CONFIG_HOME": str(self.home / ".config")})):
            with self.subTest(name):
                report = self.estado(self.authorized / "pantalla_disipador.py", extra)
                self.assertTrue(report["ok"])
                self.assertEqual(report["orden_permisos"], wanted)
                self.assertNotIn(str(self.config), report["orden_permisos"])
        # The control: the editable copy, run by itself, names itself, so the test can tell the two apart.
        own = self.estado(self.config / "pantalla_disipador.py")
        self.assertEqual(own["orden_permisos"], "bash " + shlex.quote(f"{self.config}/instalar-permisos.sh"))
        self.assertNotEqual(own["orden_permisos"], wanted)


class LauncherSourceTests(unittest.TestCase):
    """What the launcher imports before it has checked anything."""

    def setUp(self):
        self.source = (MODULE / "pantalla_disipador.py").read_text()
        self.tree = ast.parse(self.source)

    def test_it_imports_only_the_standard_library_at_the_top(self):
        names = set()
        for node in self.tree.body:
            if isinstance(node, ast.Import):
                names.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                names.add((node.module or "").split(".")[0])
        self.assertTrue(names)
        self.assertLessEqual(names, set(sys.stdlib_module_names))

    def test_it_imports_the_package_only_after_the_check_and_serves_it_from_the_checked_bytes(self):
        main = next(node for node in self.tree.body if isinstance(node, ast.FunctionDef) and node.name == "main")
        text = ast.get_source_segment(self.source, main)
        check = text.index("verified_tree(directory, record)")
        self.assertLess(check, text.index("sys.meta_path.insert"))
        self.assertLess(check, text.index("from cooler_lcd"))
        imports = [node for node in ast.walk(self.tree)
                   if isinstance(node, ast.ImportFrom) and (node.module or "").startswith("cooler_lcd")]
        self.assertEqual([node.lineno for node in imports], [main.body[-2].lineno])
        # The checked commands get the verified finder; the disk is only on the path for the others.
        self.assertEqual(text.count("sys.meta_path.insert"), 1)
        self.assertEqual(self.source.count("sys.meta_path.insert"), 1)
        self.assertEqual(text.count("sys.path.insert"), 1)
        self.assertEqual(self.source.count("sys.path.insert"), 1)
        branch = next(node for node in main.body if isinstance(node, ast.If) and "VERIFIED" in ast.unparse(node.test))
        self.assertIn("sys.meta_path.insert", ast.unparse(ast.Module(branch.body, [])))
        self.assertNotIn("sys.path.insert", ast.unparse(ast.Module(branch.body, [])))
        self.assertIn("sys.path.insert", ast.unparse(ast.Module(branch.orelse, [])))
        self.assertNotIn("sys.meta_path.insert", ast.unparse(ast.Module(branch.orelse, [])))

    def test_every_file_is_read_once_and_the_loader_never_goes_back_to_the_disk(self):
        tree_reader = next(node for node in self.tree.body if isinstance(node, ast.FunctionDef) and node.name == "read_tree")
        reads = [node for node in ast.walk(tree_reader) if isinstance(node, ast.Attribute) and node.attr == "read"]
        self.assertEqual(len(reads), 1, "each file of the tree is read in one place, once")
        # Nothing else reads the package: hashing and importing both use what read_tree returned.
        self.assertEqual(len([node for node in ast.walk(self.tree)
                              if isinstance(node, ast.Attribute) and node.attr in ("read_text", "read_bytes")]), 0)
        loader = next(node for node in self.tree.body if isinstance(node, ast.ClassDef) and node.name == "VerifiedLoader")
        loader_text = ast.get_source_segment(self.source, loader)
        for forbidden in ("open(", "read_bytes", "read_text", "os.", "Path("):
            with self.subTest(word=forbidden):
                self.assertNotIn(forbidden, loader_text)
        # No dynamic code: the loader is an importlib loader over the hashed bytes.
        self.assertNotRegex(self.source, r"(?<![\w.])(exec|eval|compile|__import__)\(")

    def test_the_readme_describes_what_the_launcher_really_does(self):
        readme = (MODULE / "README.md").read_text()
        self.assertIn("antes de importar nada del paquete", readme)
        self.assertIn("biblioteca estándar", readme)
        self.assertIn("argumento de `servicio`", readme)
        self.assertIn("Límite conocido", readme)
        # The claim that the service checked itself after importing the package is gone.
        self.assertNotIn("cada vez que arranca, el servicio lee ese registro", readme)

    def test_both_commands_that_run_the_package_with_effects_are_checked(self):
        self.assertEqual(launcher.VERIFIED, ("servicio", "activar"))
        self.assertIn("desactivar", launcher.ACTIONS)  # Disabling must keep working after trust is revoked.
        self.assertNotIn("desactivar", launcher.VERIFIED)


if __name__ == "__main__":
    unittest.main()
