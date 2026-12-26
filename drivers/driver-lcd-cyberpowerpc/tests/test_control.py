import contextlib
import errno
import hashlib
import inspect
import io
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

import driver_lcd as launcher
from cooler_lcd import control
from cooler_lcd.control import ControlError

MODULE = Path(__file__).resolve().parent.parent


class FailingStream:
    """A real binary stream whose write fails. It is closed only by leaving its with block."""

    def __init__(self, stream, failure):
        self.stream, self.failure = stream, failure

    def __enter__(self):
        return self

    def __exit__(self, *exception):
        return self.stream.__exit__(*exception)

    def write(self, data):
        raise self.failure

    def flush(self):
        self.stream.flush()

    def fileno(self):
        return self.stream.fileno()


class FakeSystemctl:
    """Stands in for subprocess.run; nothing here reaches the real user manager."""

    def __init__(self, show="LoadState=loaded\nActiveState=active\nUnitFileState=enabled\n", failing=None):
        self.show, self.failing, self.calls = show, failing, []

    def __call__(self, command, **kwargs):
        self.calls.append(list(command))
        if kwargs.get("timeout") != control.TIMEOUT:
            raise AssertionError("every call needs the module's deadline")
        if kwargs.get("shell") is not None:
            raise AssertionError("no shell")
        verb = command[2]
        if verb == self.failing:
            return subprocess.CompletedProcess(command, 1, "", "failed")
        return subprocess.CompletedProcess(command, 0, self.show if verb == "show" else "", "")

    def verbs(self):
        return [call[2] for call in self.calls]


class ControlTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.home = self.root / "home"
        self.source = self.root / "source"
        for name in ("driver_lcd.py", "cooler_lcd/__main__.py", "module.json"):
            path = self.source / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("# " + name + "\n")
        self.installed = self.home / ".config/swayshell/modules/driver-lcd-cyberpowerpc"
        self.installed.parent.mkdir(parents=True)
        shutil.copytree(self.source, self.installed)
        environment = patch.dict(os.environ, {"HOME": str(self.home)})
        environment.start()
        self.addCleanup(environment.stop)
        os.environ.pop("XDG_CONFIG_HOME", None)
        os.environ.pop("XDG_STATE_HOME", None)
        # The authorization record swayshell keeps for a trusted module.
        self.record = self.home / ".local/state/swayshell/module-trust/driver-lcd-cyberpowerpc.json"
        self.record.parent.mkdir(parents=True)
        self.sha = launcher.fingerprint(self.installed)
        self.write_record({"sha256": self.sha, "permissions": {}})
        for patcher in (patch.object(control, "module_dir", return_value=self.source),
                        patch("cooler_lcd.control.os.geteuid", return_value=1000),
                        patch("cooler_lcd.control.send", return_value="found")):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.unit = self.home / ".config/systemd/user/driver-lcd-cyberpowerpc.service"

    def write_record(self, content, mode=0o600):
        """The record as swayshell writes it: mode 0600, replaced rather than edited in place."""
        if self.record.is_dir() and not self.record.is_symlink():
            self.record.rmdir()
        self.record.unlink(missing_ok=True)
        if not isinstance(content, (str, bytes)):
            content = json.dumps(content)
        descriptor = os.open(self.record, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(content if isinstance(content, bytes) else content.encode())
        os.chmod(self.record, mode)

    def run_control(self, fake, function):
        with patch("cooler_lcd.control.subprocess.run", fake):
            return function()

    def test_unit_is_hardened_and_runs_the_installed_copy_isolated(self):
        text = control.unit_content(self.installed)
        script = f'"{self.installed}/driver_lcd.py"'
        # The record the service reads is the very file the unit's condition checks, fixed in the unit.
        self.assertIn(f'ExecStart=/usr/bin/python3 -I -B {script} servicio "{self.record}"\n', text)
        for line in ("NoNewPrivileges=true", "ProtectSystem=strict", "ProtectHome=read-only",
                     "ProtectProc=invisible", "PrivateTmp=true", "PrivateNetwork=true",
                     "RestrictAddressFamilies=AF_UNIX", "MemoryDenyWriteExecute=true",
                     "SystemCallFilter=@system-service", "CapabilityBoundingSet=",
                     "ProtectKernelModules=true", "ProtectKernelTunables=true", "RestrictSUIDSGID=true",
                     "LockPersonality=true", "UMask=0077", "WantedBy=default.target"):
            self.assertIn(line + "\n", text)
        self.assertNotIn("User=", text)
        self.assertNotIn("sudo", text)

    def test_unit_description_uses_the_short_name_of_the_driver(self):
        text = control.unit_content(self.installed)
        self.assertIn("Description=Driver LCD CyberPowerPC (USB 5131:2007)\n", text)
        self.assertNotIn("Pantalla LCD", text)

    def test_unit_only_starts_while_swayshell_still_authorizes_the_module(self):
        text = control.unit_content(self.installed)
        unit_section = text.split("[Service]")[0]
        self.assertIn(f"ConditionPathExists={self.record}\n", unit_section)
        self.assertEqual(self.record, launcher.trust_record())
        # Review finding 2: the service is told the same path, whatever environment systemd gives it.
        pinned = re.search(r'ExecStart=.* servicio "([^"]+)"\n', text)
        self.assertIsNotNone(pinned)
        self.assertEqual(Path(pinned.group(1)), self.record)

    def test_the_unit_pins_the_record_of_the_environment_it_was_written_in(self):
        elsewhere = self.root / "other state"
        with patch.dict(os.environ, {"XDG_STATE_HOME": str(elsewhere)}):
            text = control.unit_content(self.installed)
        expected = elsewhere / "swayshell/module-trust/driver-lcd-cyberpowerpc.json"
        self.assertIn(f"ConditionPathExists={expected}\n", text)
        self.assertIn(f' servicio "{expected}"\n', text)

    def test_trust_record_follows_the_swayshell_state_directory_rule(self):
        self.assertEqual(launcher.state_home({"XDG_STATE_HOME": "/x/s"}), Path("/x/s"))
        self.assertEqual(launcher.state_home({"XDG_STATE_HOME": "rel"}), self.home / ".local/state")
        self.assertEqual(launcher.state_home({}), self.home / ".local/state")
        self.assertEqual(launcher.trust_record({"XDG_STATE_HOME": "/x/s"}),
                         Path("/x/s/swayshell/module-trust/driver-lcd-cyberpowerpc.json"))

    def test_unit_path_is_quoted_and_special_characters_are_escaped_or_refused(self):
        text = control.unit_content(Path("/home/a b/50%$x"))
        self.assertIn('"/home/a b/50%%$$x/driver_lcd.py"', text)
        text = control.unit_content(self.installed, Path("/home/a b/50%x/record.json"))
        self.assertIn("ConditionPathExists=/home/a b/50%%x/record.json\n", text)
        for bad in ('/home/a"b', "/home/a\\b", "/home/a\nb", "relative/path"):
            with self.subTest(path=bad), self.assertRaises(ControlError):
                control.unit_content(Path(bad))
            with self.subTest(record=bad), self.assertRaises(ControlError):
                control.unit_content(self.installed, Path(bad))

    def test_enable_writes_unit_reloads_enables_and_restarts_in_order(self):
        fake = FakeSystemctl()
        result = self.run_control(fake, control.activar)
        self.assertEqual(fake.verbs(), ["daemon-reload", "enable", "restart", "show"])
        self.assertEqual(fake.calls[1], [control.SYSTEMCTL, "--user", "enable", "--now", control.UNIT])
        self.assertEqual(self.unit.read_text(), control.unit_content(self.installed.resolve()))
        self.assertEqual(oct(self.unit.stat().st_mode & 0o777), "0o644")
        self.assertEqual(result, {"ok": True, "servicio": "active", "habilitado": "enabled",
                                  "dispositivo": "found",
                                  "orden_permisos": f"bash {self.source}/instalar-permisos.sh"})
        self.assertEqual(sorted(path.name for path in self.unit.parent.iterdir()), [self.unit.name])

    def test_enable_refuses_when_swayshell_no_longer_authorizes_the_module(self):
        # `module install` revokes trust by deleting the record; the old copy must not be re-enabled.
        self.record.unlink()
        fake = FakeSystemctl()
        with self.assertRaises(ControlError) as raised:
            self.run_control(fake, control.activar)
        self.assertEqual(raised.exception.code, "no_autorizado")
        self.assertEqual(fake.calls, [])
        self.assertFalse(self.unit.exists())

    def test_disable_still_works_without_authorization(self):
        self.run_control(FakeSystemctl(), control.activar)
        self.record.unlink()
        fake = FakeSystemctl(show="LoadState=not-found\nActiveState=inactive\nUnitFileState=\n")
        self.run_control(fake, control.desactivar)
        self.assertFalse(self.unit.exists())

    def test_unit_does_not_restart_a_service_that_refused_its_code(self):
        text = control.unit_content(self.installed)
        self.assertIn("Restart=on-failure\n", text)
        self.assertIn(f"RestartPreventExitStatus={launcher.REFUSED}\n", text)
        self.assertNotEqual(launcher.REFUSED, 0)

    def test_the_record_is_read_only_when_it_passes_the_checks_swayshell_makes(self):
        self.assertEqual(launcher.read_trust(), {"sha256": self.sha, "permissions": {}})
        self.assertEqual(launcher.authorized_fingerprint(), self.sha)
        self.assertEqual(launcher.authorized_fingerprint(self.record), self.sha)
        self.assertIsNone(launcher.read_trust("relative/record.json"))
        elsewhere = self.root / "elsewhere.json"
        elsewhere.write_text(json.dumps({"sha256": self.sha}))
        os.chmod(elsewhere, 0o600)
        broken = (
            ("missing", lambda: self.record.unlink()),
            ("group readable", lambda: os.chmod(self.record, 0o640)),
            ("executable", lambda: os.chmod(self.record, 0o700)),
            ("too big", lambda: self.write_record('{"sha256": "' + "a" * launcher.TRUST_MAX_BYTES + '"}')),
            ("not json", lambda: self.write_record("not json")),
            ("not utf-8", lambda: self.write_record(b'{"sha256": "\xff\xfe"}')),
            ("a list", lambda: self.write_record("[1]")),
            ("nested too deep", lambda: self.write_record("[" * 30000 + "]" * 30000)),
            ("a link", lambda: (self.record.unlink(), self.record.symlink_to(elsewhere))),
            ("a folder", lambda: (self.record.unlink(), self.record.mkdir())),
        )
        for name, damage in broken:
            with self.subTest(name):
                self.write_record({"sha256": self.sha})
                damage()
                self.assertIsNone(launcher.read_trust())
                with self.assertRaises(ControlError) as raised:
                    launcher.authorized_fingerprint()
                self.assertEqual(raised.exception.code, "no_autorizado")

    def test_a_record_in_a_linked_folder_or_without_a_digest_is_not_an_authorization(self):
        self.write_record({"permissions": {}})
        self.assertEqual(launcher.read_trust(), {"permissions": {}})
        for content in ({"permissions": {}}, {"sha256": ""}, {"sha256": 7}, {"sha256": None}):
            with self.subTest(content=content):
                self.write_record(content)
                with self.assertRaises(ControlError) as raised:
                    launcher.authorized_fingerprint()
                self.assertEqual(raised.exception.code, "no_autorizado")
        self.write_record({"sha256": self.sha})
        folder = self.record.parent
        real = self.root / "real-trust"
        folder.rename(real)
        folder.symlink_to(real)
        self.assertIsNone(launcher.read_trust())

    def test_enable_refuses_a_record_swayshell_would_not_accept_or_for_other_code(self):
        for name, prepare, code in (
            ("group readable", lambda: os.chmod(self.record, 0o644), "no_autorizado"),
            ("no digest", lambda: self.write_record({"permissions": {}}), "no_autorizado"),
            ("other code", lambda: self.write_record({"sha256": "0" * 64}), "copia_distinta"),
        ):
            with self.subTest(name):
                self.write_record({"sha256": self.sha})
                prepare()
                fake = FakeSystemctl()
                with self.assertRaises(ControlError) as raised:
                    self.run_control(fake, control.activar)
                self.assertEqual(raised.exception.code, code)
                self.assertEqual(fake.calls, [])
                self.assertFalse(self.unit.exists())

    def test_the_service_command_does_no_check_of_its_own_the_launcher_made_it_before_importing_us(self):
        # The refusals of the service (no record, edited copy, other code) are tested with the real
        # launcher in test_launcher.py; this code only runs once the launcher has accepted the copy.
        with patch("cooler_lcd.__main__.main") as service:
            self.assertEqual(control.main(["servicio"]), 0)
        service.assert_called_once_with()
        self.assertNotIn("verify_authorized", inspect.getsource(control.main))
        self.assertNotIn("fingerprint", inspect.getsource(control.main))

    def test_the_permission_command_names_the_authorized_copy_never_the_editable_one(self):
        # Review finding 2: that script runs sudo. The user is told to run the copy swayshell
        # authorized (the one this code runs from), not the one in the configuration folder, which
        # anyone with write access to it could have edited.
        authorized = "bash " + shlex.quote(f"{self.source}/instalar-permisos.sh")
        edited = self.installed / "instalar-permisos.sh"
        edited.write_text("# edited after the authorization\n")
        self.assertEqual(control.permissions_command(), authorized)
        self.assertEqual(self.run_control(FakeSystemctl(), control.estado)["orden_permisos"], authorized)
        self.assertNotIn(str(self.installed), authorized)
        # Whatever XDG_CONFIG_HOME says, and wherever the editable copy is, the command does not follow it.
        configured = self.root / "my config" / "x"
        with patch.dict(os.environ, {"XDG_CONFIG_HOME": str(configured)}):
            self.assertEqual(control.permissions_command(), authorized)
            self.assertEqual(self.run_control(FakeSystemctl(), control.estado)["orden_permisos"], authorized)
        self.assertNotIn(str(configured), authorized)

    def test_the_permission_command_quotes_the_path_and_refuses_control_characters(self):
        spaced = self.root / "my copy"
        with patch.object(control, "module_dir", return_value=spaced):
            shown = control.permissions_command()
        self.assertEqual(shown, "bash " + shlex.quote(f"{spaced}/instalar-permisos.sh"))
        self.assertIn("'", shown)  # The space is quoted, so pasting it in a terminal cannot split the path.
        for bad in ("\n", "\r", "\x1b", "\x7f", "\t"):
            with self.subTest(character=repr(bad)), \
                    patch.object(control, "module_dir", return_value=Path(str(self.root) + "/a" + bad + "b")):
                self.assertIsNone(control.permissions_command())

    def test_worst_case_systemctl_calls_match_the_documented_maximum(self):
        activate = FakeSystemctl()
        self.run_control(activate, control.activar)
        self.assertEqual(len(activate.calls), control.MAX_CALLS["activar"])
        deactivate = FakeSystemctl(show="LoadState=not-found\nActiveState=inactive\nUnitFileState=\n")
        self.run_control(deactivate, control.desactivar)
        self.assertEqual(len(deactivate.calls), control.MAX_CALLS["desactivar"])
        status = FakeSystemctl()
        self.run_control(status, control.estado)
        self.assertEqual(len(status.calls), control.MAX_CALLS["estado"])

    def test_every_systemd_state_passes_through_and_anything_else_is_unknown(self):
        for state in control.SERVICE_STATES + ("maintenance", "weird", ""):
            expected = state if state in control.SERVICE_STATES else "unknown"
            with self.subTest(state=state):
                result = self.run_control(
                    FakeSystemctl(show=f"LoadState=loaded\nActiveState={state}\nUnitFileState=enabled\n"),
                    control.estado)
                self.assertEqual(result["servicio"], expected)

    def test_enable_again_with_same_unit_does_not_reload_or_restart(self):
        self.run_control(FakeSystemctl(), control.activar)
        fake = FakeSystemctl()
        self.run_control(fake, control.activar)
        self.assertEqual(fake.verbs(), ["enable", "show"])

    def test_enable_refuses_root_and_does_nothing(self):
        fake = FakeSystemctl()
        with patch("cooler_lcd.control.os.geteuid", return_value=0), self.assertRaises(ControlError) as raised:
            self.run_control(fake, control.activar)
        self.assertEqual(raised.exception.code, "root")
        self.assertEqual(fake.calls, [])
        self.assertFalse(self.unit.exists())

    def test_enable_refuses_missing_modified_or_linked_installation(self):
        for name, prepare, code in (
            ("missing", lambda: shutil.rmtree(self.installed), "no_instalado"),
            ("modified", lambda: (self.installed / "cooler_lcd/__main__.py").write_text("# changed\n"),
             "copia_distinta"),
            ("extra file", lambda: (self.installed / "extra.py").write_text("x\n"), "copia_distinta"),
        ):
            with self.subTest(name):
                shutil.rmtree(self.installed, ignore_errors=True)
                shutil.copytree(self.source, self.installed)
                prepare()
                fake = FakeSystemctl()
                with self.assertRaises(ControlError) as raised:
                    self.run_control(fake, control.activar)
                self.assertEqual(raised.exception.code, code)
                self.assertEqual(fake.calls, [])
                self.assertFalse(self.unit.exists())

    def test_enable_refuses_a_symlinked_installation_or_unit(self):
        shutil.rmtree(self.installed)
        self.installed.symlink_to(self.source)
        with self.assertRaises(ControlError) as raised:
            self.run_control(FakeSystemctl(), control.activar)
        self.assertEqual(raised.exception.code, "no_instalado")
        self.installed.unlink()
        shutil.copytree(self.source, self.installed)
        self.unit.parent.mkdir(parents=True)
        target = self.root / "elsewhere"
        target.write_text("keep")
        self.unit.symlink_to(target)
        with self.assertRaises(ControlError) as raised:
            self.run_control(FakeSystemctl(), control.activar)
        self.assertEqual(raised.exception.code, "unidad_enlace")
        self.assertEqual(target.read_text(), "keep")

    @contextlib.contextmanager
    def failing_write_step(self, step, failure):
        """Makes one step of write_unit fail with `failure`; yields the descriptors and streams it opened.

        write_unit is called directly by the tests: patching os functions is process wide, so going
        through activar would make the check of the installed copy (read_trust) hit the patch too.
        The write itself ("stream.write") fails on a real stream, wrapped so that only the code
        under test can close it.
        """
        real_open, real_fdopen = os.open, os.fdopen
        descriptors, streams = [], []

        def recording_open(*arguments, **keywords):
            descriptors.append(real_open(*arguments, **keywords))
            return descriptors[-1]

        def failing_fdopen(*arguments, **keywords):
            streams.append(FailingStream(real_fdopen(*arguments, **keywords), failure))
            return streams[-1]

        with contextlib.ExitStack() as patches:
            patches.enter_context(patch("cooler_lcd.control.os.open", side_effect=recording_open))
            if step == "stream.write":
                patches.enter_context(patch("cooler_lcd.control.os.fdopen", side_effect=failing_fdopen))
            else:
                patches.enter_context(patch(f"cooler_lcd.control.{step}", side_effect=failure))
            yield descriptors, streams

    def assertClosed(self, descriptor):
        with self.assertRaises(OSError) as raised:
            os.fstat(descriptor)
        self.assertEqual(raised.exception.errno, errno.EBADF)

    def test_a_failed_unit_write_leaves_no_temporary_file_and_no_open_descriptor(self):
        # Whichever step of the atomic write fails, with an OSError or with anything else, the hidden
        # temporary must not stay in the user's folder and the descriptor must be closed.
        temporary = self.unit.with_name("." + self.unit.name + ".tmp")
        steps = ("os.fchmod", "os.fdopen", "stream.write", "os.fsync", "os.replace")
        for step in steps:
            for failure, expected in ((OSError(errno.ENOSPC, "No space left on device"), ControlError),
                                      (RuntimeError("boom"), RuntimeError)):
                with self.subTest(step=step, failure=type(failure).__name__):
                    with self.failing_write_step(step, failure) as (descriptors, streams), \
                            self.assertRaises(expected) as raised:
                        control.write_unit(self.unit, "[Unit]\nDescription=pantalla\n")
                    if expected is ControlError:
                        self.assertEqual(raised.exception.code, "entrada")
                    self.assertEqual(len(descriptors), 1)
                    self.assertClosed(descriptors[0])
                    for stream in streams:
                        self.assertTrue(stream.stream.closed)
                    self.assertEqual(len(streams), 1 if step == "stream.write" else 0)
                    self.assertFalse(temporary.exists())
                    self.assertFalse(self.unit.exists())

    def test_a_failed_unit_write_keeps_the_unit_that_was_already_there(self):
        self.unit.parent.mkdir(parents=True)
        self.unit.write_text("[Unit]\nDescription=old\n", encoding="utf-8")
        with self.failing_write_step("stream.write", OSError(errno.ENOSPC, "No space left on device")), \
                self.assertRaises(ControlError):
            control.write_unit(self.unit, "[Unit]\nDescription=new\n")
        self.assertEqual(self.unit.read_text(encoding="utf-8"), "[Unit]\nDescription=old\n")
        self.assertFalse(self.unit.with_name("." + self.unit.name + ".tmp").exists())

    def test_the_unit_is_written_as_utf8_whatever_the_environment_encoding(self):
        # The environment encoding is forced to ASCII, which cannot write the content: only a write
        # in bytes (UTF-8 chosen by the code) works; a text stream in the environment encoding fails.
        real_fdopen = os.fdopen

        def ascii_environment_fdopen(descriptor, mode="r", *arguments, **keywords):
            if "b" not in mode:
                keywords.setdefault("encoding", "ascii")
            return real_fdopen(descriptor, mode, *arguments, **keywords)

        content = "[Unit]\nDescription=pantalla \u2603\n"
        path = self.unit
        temporary = path.with_name("." + path.name + ".tmp")
        with patch("cooler_lcd.control.os.fdopen", side_effect=ascii_environment_fdopen):
            self.assertTrue(control.write_unit(path, content))
            self.assertEqual(path.read_bytes(), content.encode("utf-8"))
            self.assertFalse(control.write_unit(path, content))
            with self.assertRaises(ControlError) as raised:
                control.write_unit(path, "[Unit]\nDescription=\udcff\n")
        self.assertEqual(raised.exception.code, "entrada")
        self.assertFalse(temporary.exists())
        self.assertEqual(path.read_bytes(), content.encode("utf-8"))

    def test_an_existing_unit_that_is_not_utf8_is_replaced_not_a_traceback(self):
        self.unit.parent.mkdir(parents=True)
        self.unit.write_bytes(b"[Unit]\nDescription=\xff\xfe\n")
        self.run_control(FakeSystemctl(), control.activar)
        self.assertEqual(self.unit.read_text(encoding="utf-8"), control.unit_content(self.installed.resolve()))
        self.assertFalse(self.unit.with_name("." + self.unit.name + ".tmp").exists())

    def test_paths_that_are_not_valid_utf8_are_refused_for_the_unit(self):
        # A XDG_CONFIG_HOME / XDG_STATE_HOME with bytes that are not UTF-8 arrives as surrogates.
        for path in ("/home/\udcffuser/x", Path("/srv/\udcff")):
            with self.subTest(path=path), self.assertRaises(ControlError) as raised:
                control.literal_path(path)
            self.assertEqual(raised.exception.code, "no_instalado")

    def test_running_the_installed_copy_itself_checks_it_only_once_against_the_record(self):
        # The check against the record reads the tree (read_tree); a second measurement of the
        # same tree (fingerprint) would only be needed when the running copy is another one.
        with patch.object(control, "module_dir", return_value=self.installed.resolve()), \
                patch.object(launcher, "read_tree", wraps=launcher.read_tree) as read, \
                patch.object(launcher, "fingerprint", wraps=launcher.fingerprint) as measured:
            self.run_control(FakeSystemctl(), control.activar)
        self.assertTrue(self.unit.exists())
        read.assert_called_once_with(self.installed)
        measured.assert_not_called()

    def test_xdg_config_home_is_honoured_only_when_absolute(self):
        self.assertEqual(control.config_home({"XDG_CONFIG_HOME": "/x/y"}), Path("/x/y"))
        self.assertEqual(control.config_home({"XDG_CONFIG_HOME": "rel"}), self.home / ".config")
        self.assertEqual(control.config_home({}), self.home / ".config")

    def test_systemctl_failures_become_codes(self):
        with self.assertRaises(ControlError) as raised:
            self.run_control(FakeSystemctl(failing="enable"), control.activar)
        self.assertEqual(raised.exception.code, "systemctl_fallo")
        for error, code in ((subprocess.TimeoutExpired("systemctl", control.TIMEOUT), "tiempo_agotado"),
                            (OSError("missing"), "systemctl_fallo")):
            with self.subTest(code=code), patch("cooler_lcd.control.subprocess.run", side_effect=error), \
                    self.assertRaises(ControlError) as raised:
                control.estado()
            self.assertEqual(raised.exception.code, code)

    def test_disable_stops_removes_the_unit_and_reloads(self):
        self.run_control(FakeSystemctl(), control.activar)
        fake = FakeSystemctl(show="LoadState=not-found\nActiveState=inactive\nUnitFileState=\n")
        result = self.run_control(fake, control.desactivar)
        self.assertEqual(fake.verbs(), ["disable", "daemon-reload", "show"])
        self.assertEqual(fake.calls[0], [control.SYSTEMCTL, "--user", "disable", "--now", control.UNIT])
        self.assertFalse(self.unit.exists())
        self.assertEqual(result["servicio"], "not-installed")

    def test_disable_without_a_unit_only_reports(self):
        fake = FakeSystemctl(show="LoadState=not-found\nActiveState=inactive\n")
        self.run_control(fake, control.desactivar)
        self.assertEqual(fake.verbs(), ["show"])

    def test_disable_refuses_root_and_a_linked_unit(self):
        with patch("cooler_lcd.control.os.geteuid", return_value=0), self.assertRaises(ControlError):
            control.desactivar()
        self.unit.parent.mkdir(parents=True)
        self.unit.symlink_to(self.root / "elsewhere")
        with self.assertRaises(ControlError) as raised:
            self.run_control(FakeSystemctl(), control.desactivar)
        self.assertEqual(raised.exception.code, "unidad_enlace")

    def test_status_reports_states_and_probes_the_device_without_writing(self):
        cases = (("LoadState=loaded\nActiveState=failed\nUnitFileState=enabled\n", "failed"),
                 ("LoadState=loaded\nActiveState=inactive\nUnitFileState=disabled\n", "inactive"),
                 ("LoadState=not-found\nActiveState=inactive\nUnitFileState=\n", "not-installed"),
                 ("", "unknown"))
        for show, expected in cases:
            with self.subTest(expected=expected), patch("cooler_lcd.control.send", return_value="no_permission") as probe:
                result = self.run_control(FakeSystemctl(show=show), control.estado)
            self.assertEqual((result["servicio"], result["dispositivo"]), (expected, "no_permission"))
            probe.assert_called_once_with(None)

    def test_status_makes_one_read_only_systemctl_call(self):
        fake = FakeSystemctl()
        self.run_control(fake, control.estado)
        self.assertEqual(fake.calls, [[control.SYSTEMCTL, "--user", "show", control.UNIT,
                                       "--property=LoadState,ActiveState,UnitFileState"]])

    def test_fingerprint_matches_the_installer_algorithm_and_ignores_its_metadata(self):
        tree = self.root / "tree"
        (tree / "sub").mkdir(parents=True)
        (tree / "b.txt").write_bytes(b"two")
        (tree / "sub/a.txt").write_bytes(b"one")
        (tree / ".source.json").write_text("{}")
        (tree / ".git").mkdir()
        (tree / ".git/config").write_text("x")
        digest = hashlib.sha256()
        for name, content in ((b"b.txt", b"two"), (b"sub/a.txt", b"one")):
            digest.update(len(name).to_bytes(4, "big") + name + len(content).to_bytes(8, "big") + content)
        self.assertEqual(launcher.fingerprint(tree), digest.hexdigest())

    def test_fingerprint_rejects_links_and_oversized_trees(self):
        tree = self.root / "tree"
        tree.mkdir()
        (tree / "real").write_text("x")
        (tree / "link").symlink_to(tree / "real")
        with self.assertRaises(ControlError):
            launcher.fingerprint(tree)
        (tree / "link").unlink()
        with patch.object(launcher, "MAX_BYTES", 0), self.assertRaises(ControlError):
            launcher.fingerprint(tree)

    def test_main_prints_one_json_line_and_exit_status(self):
        with patch("cooler_lcd.control.subprocess.run", FakeSystemctl()), \
                patch("sys.stdout", new_callable=io.StringIO) as out:
            self.assertEqual(control.main(["estado"]), 0)
        self.assertEqual(json.loads(out.getvalue())["servicio"], "active")
        with patch("cooler_lcd.control.subprocess.run", FakeSystemctl(failing="show")), \
                patch("sys.stdout", new_callable=io.StringIO) as out, patch("sys.stderr", new_callable=io.StringIO):
            self.assertEqual(control.main(["estado"]), 1)
        self.assertEqual(json.loads(out.getvalue()), {"ok": False, "error": "systemctl_fallo"})

    def test_main_rejects_unknown_or_extra_arguments(self):
        for arguments in ([], ["otra"], ["estado", "extra"]):
            with self.subTest(arguments=arguments), patch("sys.stderr", new_callable=io.StringIO) as err:
                self.assertEqual(control.main(arguments), 2)
            self.assertIn("driver_lcd.py", err.getvalue())

    def test_the_old_check_command_is_gone(self):
        # Review finding 5: it imported the package unchecked and nothing used it.
        with patch("cooler_lcd.control.subprocess.run", side_effect=AssertionError("no process")), \
                patch("sys.stderr", new_callable=io.StringIO) as err:
            self.assertEqual(control.main(["comprobar"]), 2)
        self.assertIn("driver_lcd.py", err.getvalue())
        self.assertNotIn("comprobar", inspect.getsource(control.main))


class IsolatedImportTests(unittest.TestCase):
    # The isolated-mode run of the service (hostile working directory and PYTHONPATH, no bytecode,
    # the copy left as it was) is in test_launcher.py, where the real launcher runs on a stub service.
    def test_module_without_the_launcher_path_fix_would_not_import(self):
        # Documents why the launcher inserts its own directory: -m with -I does not find the package.
        reply = subprocess.run([sys.executable, "-I", "-B", "-m", "cooler_lcd", "--help"], cwd=MODULE,  # noqa: S603 - fixed interpreter, fixed arguments, no shell
                               capture_output=True, text=True, timeout=30)
        self.assertNotEqual(reply.returncode, 0)

    def test_launcher_refuses_unknown_commands(self):
        reply = subprocess.run([sys.executable, "-I", "-B", str(MODULE / "driver_lcd.py"), "borrar"],  # noqa: S603 - fixed interpreter, fixed arguments, no shell
                               capture_output=True, text=True, timeout=30)
        self.assertEqual(reply.returncode, 2)


if __name__ == "__main__":
    unittest.main()
