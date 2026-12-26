import json
import os
import pty
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import driver_lcd as launcher
from cooler_lcd.sensors import CPU_FAN_HEADERS

MODULE = Path(__file__).resolve().parent.parent
MODULES_CONF = "etc/modules-load.d/driver-lcd-cyberpowerpc-5131.conf"
UDEV_RULE = "etc/udev/rules.d/70-driver-lcd-cyberpowerpc-5131.rules"
SCRIPTS = ("instalar-permisos.sh", "desinstalar-permisos.sh")
INSTALL_STUB = '#!/bin/bash\ncp "${@: -2:1}" "${@: -1}"\n'
SUDO_STUB = '#!/bin/bash\n[[ "$1" == -- ]] && shift\necho "sudo $*" >> "{log}"\nexec "$@"\n'
# The read-only tools the trusted-copy check of the scripts uses: they run for real, and log nothing.
PASSTHROUGH = ("find", "tr", "sort", "sha256sum", "stat", "wc", "cat", "mktemp", "rm")
CHECK_BLOCK = re.compile(r"(?ms)^#>>>.*?^#<<<[^\n]*\n")


class InstallScriptTests(unittest.TestCase):
    """Runs the real scripts with every absolute path redirected into a temporary tree.

    The scripts only run from the copy swayshell authorized, so each test gets one: a rewritten copy of
    the module (paths redirected) placed where swayshell keeps verified copies, with its record.
    """

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.log = self.root / "commands.log"
        self.state = self.root / "home/.local/state"
        (self.root / UDEV_RULE).parent.mkdir(parents=True)
        (self.root / MODULES_CONF).parent.mkdir(parents=True)
        for command in ("udevadm", "modprobe", "python3"):
            self.stub(command)
        self.stub("install", INSTALL_STUB)
        for command in PASSTHROUGH:
            self.stub(command, f'#!/bin/bash\nexec /usr/bin/{command} "$@"\n')
        self.stub("sudo", SUDO_STUB.format(log=self.log))
        self.trusted = self.authorize(self.make_module("module"))

    def stub(self, command, body=None):
        path = self.bin / command
        path.write_text(body or f'#!/bin/bash\necho "{command} $*" >> "{self.log}"\n')
        path.chmod(0o700)

    def redirect(self, text, keep_terminal_check=False):
        """The script text with every absolute system path pointed into the temporary tree.

        The root refusal is always switched off (the tests may run as root); the terminal refusal only
        unless `keep_terminal_check`, which the tests of that very refusal use to run it for real.
        """
        for check in ("(( EUID == 0 ))", "[[ ! -t 0 ]]"):
            if check != "[[ ! -t 0 ]]" or not keep_terminal_check:
                text = text.replace(check, "false")
        return (text.replace("/usr/bin/", f"{self.bin}/").replace("/usr/sbin/", f"{self.bin}/")
                .replace("/etc/", f"{self.root}/etc/").replace("/sys/", f"{self.root}/sys/"))

    def make_module(self, where, keep_terminal_check=False):
        """A copy of the module under the temporary root whose scripts are rewritten by `redirect`."""
        module = self.root / where
        shutil.copytree(MODULE, module, ignore=shutil.ignore_patterns("__pycache__", ".ruff_cache", ".git", "tests"))
        for name in SCRIPTS:
            (module / name).write_text(self.redirect((MODULE / name).read_text(), keep_terminal_check))
        return module

    def authorize(self, module, state=None, folder=None):
        """Places a copy of `module` where swayshell keeps verified copies and writes its record.

        The fingerprint comes from the launcher itself, so the shell check must agree with Python's.
        Returns the verified copy; `folder` is the name to give it instead of the fingerprint.
        """
        state = state or self.state
        digest = launcher.fingerprint(module)
        trusted = state / "swayshell/module-trust/code/driver-lcd-cyberpowerpc" / (folder or digest)
        shutil.rmtree(trusted, ignore_errors=True)
        shutil.copytree(module, trusted, symlinks=True)
        self.write_record(json.dumps({"sha256": digest}), state)
        return trusted

    @staticmethod
    def write_record(text, state, mode=0o600):
        record = state / "swayshell/module-trust/driver-lcd-cyberpowerpc.json"
        record.parent.mkdir(parents=True, exist_ok=True)
        record.unlink(missing_ok=True)
        record.write_text(text)
        record.chmod(mode)
        return record

    def run_script(self, name, language="es_ES.UTF-8", module=None, argument=None, cwd=None, extra=None,
                   stdin=subprocess.DEVNULL):
        """Runs `name` from `module` (default: the authorized copy of this test).

        `argument` is how bash is told the script (default: its absolute path); `cwd` where it runs;
        `extra` more environment variables; `stdin` what it reads (never a terminal unless given one).
        """
        environment = {"HOME": str(self.root / "home"), "PATH": "/usr/bin", "LC_ALL": language, **(extra or {})}
        return subprocess.run(["/usr/bin/bash", argument or str((module or self.trusted) / name)], env=environment,  # noqa: S603 - fixed bash, a script made by this test
                              cwd=cwd, capture_output=True, text=True, stdin=stdin, check=False)

    def run_setup(self, vendor="ASRock", board="B840M-C", **options):
        dmi = self.root / "sys/class/dmi/id"
        dmi.mkdir(parents=True, exist_ok=True)
        for name, value in (("board_vendor", vendor), ("board_name", board)):
            if value is not None:
                (dmi / name).write_text(value + "\n")
        return self.run_script("instalar-permisos.sh", **options)

    def commands(self):
        return self.log.read_text() if self.log.exists() else ""

    def test_setup_installs_the_exact_rule_for_this_device_only(self):
        result = self.run_setup()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.root / UDEV_RULE).read_text(),
                         'SUBSYSTEM=="hidraw", ATTRS{idVendor}=="5131", ATTRS{idProduct}=="2007", TAG+="uaccess"\n')
        self.assertIn("udevadm control --reload-rules", self.commands())
        self.assertIn("udevadm trigger --subsystem-match=hidraw", self.commands())

    def test_setup_loads_driver_only_on_the_verified_asrock_board(self):
        result = self.run_setup()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.root / MODULES_CONF).read_text(), "nct6775\n")
        self.assertRegex(self.commands(), r"modprobe nct6775\n")

    def test_setup_leaves_other_boards_without_driver(self):
        for vendor, board in (("MSI", "B840M-C"), ("ASRock", "B840M-C2"), ("ASRock", "b840m-c"),
                              ("asrock", "B840M-C"), ("ASRock", ""), ("", "B840M-C"), (None, None)):
            with self.subTest(vendor=vendor, board=board):
                (self.root / UDEV_RULE).unlink(missing_ok=True)
                self.log.unlink(missing_ok=True)
                for name in ("board_vendor", "board_name"):
                    (self.root / "sys/class/dmi/id" / name).unlink(missing_ok=True)
                result = self.run_setup(vendor, board)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertFalse((self.root / MODULES_CONF).exists())
                self.assertNotIn("modprobe", self.commands())
                self.assertTrue((self.root / UDEV_RULE).exists())

    def test_setup_survives_driver_load_failure_and_says_so(self):
        self.stub("modprobe", "#!/bin/bash\nexit 1\n")
        result = self.run_setup()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((self.root / MODULES_CONF).exists())
        self.assertTrue((self.root / UDEV_RULE).exists())
        self.assertIn("nct6775", result.stderr)

    def test_setup_lists_every_measured_board(self):
        text = (MODULE / "instalar-permisos.sh").read_text()
        for vendor, board, _ in CPU_FAN_HEADERS:
            # The script checks vendor and board, exactly like sensors.py does.
            self.assertIn(f"\"$vendor\" == '{vendor}' && \"$board\" == '{board}'", text)
        self.assertEqual(len(CPU_FAN_HEADERS), 1)

    def test_setup_messages_follow_the_language(self):
        self.assertIn("Permiso de la pantalla configurado", self.run_setup(language="es_ES.UTF-8").stdout)
        self.assertIn("Display access configured", self.run_setup(language="en_US.UTF-8").stdout)

    def test_scripts_refuse_root_and_missing_terminal(self):
        for name in ("instalar-permisos.sh", "desinstalar-permisos.sh"):
            text = (MODULE / name).read_text()
            self.assertIn("(( EUID == 0 ))", text)
        for name in SCRIPTS:
            self.assertIn("[[ ! -t 0 ]]", (MODULE / name).read_text())
        # The refusal itself, with the real EUID check kept: it must fail before touching anything.
        for name in ("instalar-permisos.sh", "desinstalar-permisos.sh"):
            script = self.root / name
            script.write_text((MODULE / name).read_text().replace("(( EUID == 0 ))", "true"))
            result = subprocess.run(["/usr/bin/bash", str(script)], capture_output=True, text=True,  # noqa: S603 - fixed bash, a script written by this test
                                    env={"PATH": "/usr/bin", "LC_ALL": "en_US.UTF-8"}, check=False)
            self.assertEqual(result.returncode, 1)
            self.assertIn("not as root", result.stderr)

    # The terminal refusal runs for real in these tests: the scripts keep their `[[ ! -t 0 ]]` and bash
    # is given a standard input that is not a terminal (/dev/null), so nothing is replaced by `false`.

    def untouched_terminal_copy(self):
        return self.authorize(self.make_module("terminal-check", keep_terminal_check=True))

    def test_setup_refuses_without_a_terminal_before_running_anything(self):
        trusted = self.untouched_terminal_copy()
        for language, text in (("en_US.UTF-8", "A terminal is needed to type the sudo password."),
                               ("es_ES.UTF-8", "Hace falta una terminal para escribir la contraseña de sudo.")):
            with self.subTest(language=language):
                self.log.unlink(missing_ok=True)
                result = self.run_script("instalar-permisos.sh", language=language, module=trusted)
                self.assert_refused_untouched(result, text, "instalar-permisos.sh")
                self.assertNotIn("sudo", self.commands())
                self.assertFalse((self.root / UDEV_RULE).exists())
                self.assertFalse((self.root / MODULES_CONF).exists())

    def test_uninstall_refuses_without_a_terminal_when_there_is_something_to_remove(self):
        trusted = self.untouched_terminal_copy()
        for files in ((UDEV_RULE,), (MODULES_CONF,), (UDEV_RULE, MODULES_CONF)):
            for language, text in (("en_US.UTF-8", "A terminal is needed to type the sudo password."),
                                   ("es_ES.UTF-8", "Hace falta una terminal para escribir la contraseña de sudo.")):
                with self.subTest(files=files, language=language):
                    self.log.unlink(missing_ok=True)
                    for name in (UDEV_RULE, MODULES_CONF):
                        (self.root / name).unlink(missing_ok=True)
                    for name in files:
                        (self.root / name).write_text("kept\n")
                    result = self.run_script("desinstalar-permisos.sh", language=language, module=trusted)
                    self.assertEqual(result.returncode, 1, result.stderr)
                    self.assertIn(text, result.stderr)
                    # The user service is still taken down (no sudo needed), but nothing asked for sudo
                    # and nothing of the system was removed or reloaded.
                    self.assertNotIn("sudo", self.commands())
                    self.assertNotIn("udevadm", self.commands())
                    for name in files:
                        self.assertEqual((self.root / name).read_text(), "kept\n")

    def test_uninstall_needs_no_terminal_when_there_is_nothing_to_remove(self):
        result = self.run_script("desinstalar-permisos.sh", module=self.untouched_terminal_copy())
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("sudo", self.commands())

    def test_scripts_go_on_when_standard_input_is_a_real_terminal(self):
        # The control of the refusals above: the very same copy runs when stdin is a terminal.
        trusted = self.untouched_terminal_copy()
        try:
            master, slave = pty.openpty()
        except OSError as error:
            self.skipTest(f"no pseudo-terminal available: {error}")
        self.addCleanup(os.close, master)
        self.addCleanup(os.close, slave)
        self.assertTrue(os.isatty(slave))
        dmi = self.root / "sys/class/dmi/id"
        dmi.mkdir(parents=True)
        (dmi / "board_vendor").write_text("MSI\n")
        (dmi / "board_name").write_text("X\n")
        result = self.run_script("instalar-permisos.sh", module=trusted, stdin=slave)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((self.root / UDEV_RULE).exists())
        (self.root / UDEV_RULE).write_text("rule\n")
        result = self.run_script("desinstalar-permisos.sh", module=trusted, stdin=slave)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse((self.root / UDEV_RULE).exists())

    def test_sudo_is_absolute_and_limited_to_the_system_steps(self):
        allowed = {"/usr/bin/install", "/usr/bin/udevadm", "/usr/sbin/modprobe", "/usr/bin/rm"}
        for name in ("instalar-permisos.sh", "desinstalar-permisos.sh"):
            for number, line in enumerate((MODULE / name).read_text().splitlines(), 1):
                if line.lstrip().startswith("#") or "sudo" not in line:
                    continue
                with self.subTest(script=name, line=number):
                    match = re.search(r"/usr/bin/sudo -- (/usr/s?bin/[a-z]+)\b", line)
                    if match:
                        self.assertIn(match.group(1), allowed)
                    else:
                        # Only text (messages and comments) may mention sudo without running it.
                        self.assertNotRegex(line, r"(^|[;&|(]\s*|\bif\s+!?\s*)sudo\b")
            self.assertNotRegex((MODULE / name).read_text(), r"(?m)^\s*(if\s+!?\s*)?sudo\b")

    def test_scripts_touch_neither_selinux_nor_firewall_nor_polkit_nor_packages(self):
        for name in ("instalar-permisos.sh", "desinstalar-permisos.sh"):
            text = "\n".join(line for line in (MODULE / name).read_text().splitlines()
                             if not line.lstrip().startswith("#"))
            for forbidden in ("setenforce", "semanage", "restorecon", "chcon", "setsebool", "firewall",
                              "polkit", "pkexec", "dnf", "rpm", "pip", "curl", "wget"):
                with self.subTest(script=name, word=forbidden):
                    self.assertNotRegex(text, rf"\b{forbidden}\b")

    def test_uninstall_removes_rule_and_driver_config_and_reloads_udev(self):
        (self.root / UDEV_RULE).write_text("rule\n")
        (self.root / MODULES_CONF).write_text("nct6775\n")
        result = self.run_script("desinstalar-permisos.sh")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse((self.root / UDEV_RULE).exists())
        self.assertFalse((self.root / MODULES_CONF).exists())
        self.assertIn("udevadm control --reload-rules", self.commands())
        self.assertIn("udevadm trigger --subsystem-match=hidraw", self.commands())

    def test_uninstall_also_removes_the_user_service_without_bytecode(self):
        self.run_script("desinstalar-permisos.sh")
        self.assertRegex(self.commands(), r"python3 -I -B \S+/driver_lcd\.py desactivar\n")

    def test_uninstall_works_however_bash_is_told_the_script_name(self):
        # "bash desinstalar-permisos.sh" from its own folder has no slash in BASH_SOURCE[0].
        name = "desinstalar-permisos.sh"
        here = self.trusted.resolve()
        cases = ((name, self.trusted), ("./" + name, self.trusted), (f"{self.trusted.name}/{name}", self.trusted.parent),
                 (str(self.trusted / name), self.root))
        for argument, cwd in cases:
            with self.subTest(argument=argument):
                self.log.unlink(missing_ok=True)
                result = self.run_script(name, argument=argument, cwd=cwd)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(self.commands(), f"python3 -I -B {here}/driver_lcd.py desactivar\n")

    def test_uninstall_says_the_granted_access_may_outlast_the_rule(self):
        (self.root / UDEV_RULE).write_text("rule\n")
        self.assertIn("desconectes el USB", self.run_script("desinstalar-permisos.sh").stdout)
        (self.root / UDEV_RULE).write_text("rule\n")
        english = self.run_script("desinstalar-permisos.sh", language="en_US.UTF-8").stdout
        self.assertIn("unplug the USB cable or reboot", english)

    @unittest.skipIf(os.geteuid() == 0, "the helper refuses to run as root")
    def test_uninstall_really_removes_the_user_unit_with_the_real_helper(self):
        module = self.make_module("real-helper")
        # Point the helper's only absolute system paths into the temporary tree: no real systemctl, no real /sys.
        systemctl = self.bin / "systemctl"
        systemctl.write_text(f'#!/bin/bash\necho "systemctl $*" >> "{self.log}"\n'
                             '[[ "$2" == show ]] && printf "LoadState=not-found\\nActiveState=inactive\\n"\nexit 0\n')
        systemctl.chmod(0o700)
        interpreter = self.bin / "python3"
        interpreter.write_text(f'#!/bin/bash\nexec "{sys.executable}" "$@"\n')
        interpreter.chmod(0o700)
        control_file = module / "cooler_lcd/control.py"
        control_file.write_text(control_file.read_text().replace('SYSTEMCTL = "/usr/bin/systemctl"',
                                                                  f'SYSTEMCTL = "{systemctl}"'))
        device_file = module / "cooler_lcd/device.py"
        device_file.write_text(device_file.read_text().replace(
            'sys_root=Path("/sys"), dev_root=Path("/dev")',
            f'sys_root=Path("{self.root}/sys"), dev_root=Path("{self.root}/dev")'))
        unit = self.root / "home/.config/systemd/user/driver-lcd-cyberpowerpc.service"
        unit.parent.mkdir(parents=True)
        unit.write_text("[Unit]\n")
        # The edits above are part of the copy swayshell authorized, so the script's own check accepts it.
        trusted = self.authorize(module)
        result = self.run_script("desinstalar-permisos.sh", module=trusted, argument="desinstalar-permisos.sh",
                                 cwd=trusted)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(unit.exists())
        self.assertEqual([line for line in self.commands().splitlines() if line.startswith("systemctl")],
                         ["systemctl --user disable --now driver-lcd-cyberpowerpc.service",
                          "systemctl --user daemon-reload",
                          "systemctl --user show driver-lcd-cyberpowerpc.service --property=LoadState,ActiveState,UnitFileState"])
        self.assertNotIn("sudo", self.commands())
        self.assertEqual(list(trusted.rglob("__pycache__")), [])

    def test_uninstall_without_system_files_never_calls_sudo(self):
        result = self.run_script("desinstalar-permisos.sh")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("sudo", self.commands())

    def test_uninstall_still_removes_system_files_when_the_service_cannot_be_removed(self):
        self.stub("python3", "#!/bin/bash\nexit 1\n")
        (self.root / UDEV_RULE).write_text("rule\n")
        result = self.run_script("desinstalar-permisos.sh", language="en_US.UTF-8")
        self.assertEqual(result.returncode, 1)
        self.assertIn("user service could not be removed", result.stderr)
        self.assertFalse((self.root / UDEV_RULE).exists())

    def test_uninstall_does_not_claim_success_when_the_service_cannot_be_removed(self):
        for language, incomplete, success, notes in (
                ("en_US.UTF-8", "Uninstall incomplete", "Permissions removed",
                 ("may last until you unplug the USB cable or reboot",
                  "the display keeps the last values sent",
                  "nct6775 stays loaded until reboot")),
                ("es_ES.UTF-8", "Desinstalación incompleta", "Permisos retirados",
                 ("puede seguir hasta que desconectes el USB o reinicies",
                  "la pantalla conserva los últimos valores enviados",
                  "nct6775 sigue cargado hasta reiniciar"))):
            with self.subTest(language=language):
                self.stub("python3", "#!/bin/bash\nexit 1\n")
                (self.root / UDEV_RULE).write_text("rule\n")
                result = self.run_script("desinstalar-permisos.sh", language=language)
                self.assertEqual(result.returncode, 1)
                self.assertIn(incomplete, result.stderr)
                for note in notes:
                    self.assertIn(note, result.stderr)
                self.assertNotIn(success, result.stdout + result.stderr)
        # When everything works the success message is still shown, with exit status 0.
        self.stub("python3")
        result = self.run_script("desinstalar-permisos.sh", language="en_US.UTF-8")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Permissions removed", result.stdout)
        self.assertNotIn("incomplete", result.stdout + result.stderr)

    # The scripts ask for administrator rights and `desactivar` runs unchecked code, so each one must
    # check by itself that it is the copy swayshell authorized, unedited, before any python or sudo.

    def assert_refused_untouched(self, result, text, name=""):
        """The script refused with `text` in its message and ran no command at all (no sudo, no python)."""
        # Every command of the scripts that matters (sudo, python3, install, udevadm...) is logged by a
        # stub, so an empty log means nothing ran before the refusal.
        self.assertEqual(result.returncode, 1, f"{name}: {result.stderr}")
        self.assertIn(text, result.stderr, name)
        self.assertEqual(self.commands(), "", name)

    def test_the_scripts_refuse_to_run_from_the_editable_copy(self):
        # The same bytes as the authorized copy, but in the folder swayshell lets the user edit.
        editable = self.make_module("home/.config/swayshell/modules/driver-lcd-cyberpowerpc")
        for name in SCRIPTS:
            for language, text in (("en_US.UTF-8", "not running from the trusted copy"),
                                   ("es_ES.UTF-8", "no se ejecuta desde la copia autorizada")):
                with self.subTest(script=name, language=language):
                    result = self.run_script(name, language=language, module=editable)
                    self.assert_refused_untouched(result, text, name)
                    # It says which script to run instead: the one of the authorized copy.
                    self.assertIn(f"bash {self.trusted.resolve()}/{name}", result.stderr)

    def test_the_scripts_refuse_a_trusted_copy_that_was_edited(self):
        def append_to(relative):
            def edit(trusted):
                with (trusted / relative).open("a") as stream:
                    stream.write("\n# edited\n")
            return edit

        def replace_by_link(relative):
            def edit(trusted):
                (trusted / relative).unlink()
                (trusted / relative).symlink_to(trusted / "module.json")
            return edit

        edits = {
            "the script itself": None,
            "a package file": append_to("cooler_lcd/control.py"),
            "a shared file": append_to("driver_lcd.py"),
            "a new file": lambda trusted: (trusted / "extra.py").write_text("print()\n"),
            "a new file in a new folder": lambda trusted: ((trusted / "more").mkdir(),
                                                           (trusted / "more/x.py").write_text("x\n")),
            "a removed file": lambda trusted: (trusted / "Widget.qml").unlink(),
            "a file replaced by a link": replace_by_link("Textos.js"),
            "a link to a folder": lambda trusted: (trusted / "elsewhere").symlink_to(trusted / "cooler_lcd"),
        }
        pristine = self.make_module("pristine")
        for name in SCRIPTS:
            for label, edit in edits.items():
                with self.subTest(script=name, edit=label):
                    self.log.unlink(missing_ok=True)
                    # A fresh authorized copy each time (same record), then the edit inside it.
                    trusted = self.authorize(pristine)
                    self.assertEqual(self.run_script(name, module=trusted).returncode, 0)
                    self.log.unlink(missing_ok=True)
                    (append_to(name) if edit is None else edit)(trusted)
                    result = self.run_script(name, language="en_US.UTF-8", module=trusted)
                    self.assert_refused_untouched(result, "has been modified", f"{name} / {label}")

    def test_the_scripts_refuse_without_a_valid_authorization_record(self):
        record = self.state / "swayshell/module-trust/driver-lcd-cyberpowerpc.json"
        digest = launcher.fingerprint(self.trusted)
        other = "0" * 64
        cases = {
            "missing": lambda: record.unlink(),
            "readable by others (mode 0644)": lambda: record.chmod(0o644),
            "a link": lambda: (record.unlink(), record.symlink_to(self.root / "elsewhere.json")),
            "no digest": lambda: self.write_record("{}", self.state),
            "not a digest": lambda: self.write_record(json.dumps({"sha256": "abc"}), self.state),
            "uppercase digest": lambda: self.write_record(json.dumps({"sha256": digest.upper()}), self.state),
            "two digests": lambda: self.write_record(
                json.dumps({"sha256": digest, "other": {"sha256": digest}}), self.state),
            "another digest": lambda: self.write_record(json.dumps({"sha256": other}), self.state),
            "too big": lambda: self.write_record(json.dumps({"sha256": digest, "x": "y" * 70000}), self.state),
            "a linked folder": lambda: (shutil.move(record.parent, self.root / "moved"),
                                        record.parent.symlink_to(self.root / "moved")),
        }
        for name in SCRIPTS:
            for label, damage in cases.items():
                with self.subTest(script=name, case=label):
                    self.write_record(json.dumps({"sha256": digest}), self.state)
                    damage()
                    result = self.run_script(name, language="en_US.UTF-8")
                    if record.parent.is_symlink():  # put the folder back for the next case
                        record.parent.unlink()
                        shutil.move(self.root / "moved", record.parent)
                    self.assert_refused_untouched(result, "not authorized by swayshell", f"{name} / {label}")

    def test_the_scripts_refuse_a_record_that_authorizes_another_copy(self):
        # swayshell authorized a different (newer) copy: the old verified copy must not run its scripts.
        newer = self.make_module("newer")
        (newer / "NEWS.txt").write_text("changed\n")
        self.authorize(newer)
        for name in SCRIPTS:
            with self.subTest(script=name):
                result = self.run_script(name, language="en_US.UTF-8")
                self.assert_refused_untouched(result, "not running from the trusted copy", name)

    def test_the_scripts_refuse_a_trust_folder_that_is_a_link_at_any_level(self):
        # swayshell refuses links in module-trust/code and in module-trust/code/<id> (and so does the
        # check): a link anywhere on the way to the verified copy is not a verified copy. The script is
        # run through the link, so it would pass every other test of the check; only the link test refuses it.
        trust = self.state / "swayshell/module-trust"
        levels = {
            "module-trust/code": (trust / "code", self.root / "moved-code"),
            "module-trust/code/driver-lcd-cyberpowerpc": (trust / "code/driver-lcd-cyberpowerpc", self.root / "moved-module"),
            "module-trust": (trust, self.root / "moved-trust"),
        }
        for name in SCRIPTS:
            for label, (folder, moved) in levels.items():
                with self.subTest(script=name, linked=label):
                    self.log.unlink(missing_ok=True)
                    self.assertEqual(self.run_script(name).returncode, 0)  # The control: it runs unlinked.
                    self.log.unlink(missing_ok=True)
                    shutil.move(folder, moved)
                    folder.symlink_to(moved)
                    try:
                        result = self.run_script(name, language="en_US.UTF-8")
                    finally:
                        folder.unlink()
                        shutil.move(moved, folder)
                    self.assert_refused_untouched(result, "not authorized by swayshell", f"{name} / {label}")

    def test_the_scripts_follow_xdg_state_home_only_when_it_is_absolute(self):
        state = self.root / "elsewhere-state"
        trusted = self.authorize(self.make_module("xdg"), state=state)
        for name in SCRIPTS:
            with self.subTest(script=name, case="absolute"):
                self.log.unlink(missing_ok=True)
                result = self.run_script(name, module=trusted, extra={"XDG_STATE_HOME": str(state)})
                self.assertEqual(result.returncode, 0, result.stderr)
            with self.subTest(script=name, case="relative is ignored"):
                self.log.unlink(missing_ok=True)
                result = self.run_script(name, language="en_US.UTF-8", module=trusted,
                                         extra={"XDG_STATE_HOME": "relative/state"})
                self.assert_refused_untouched(result, "not running from the trusted copy", name)
            with self.subTest(script=name, case="without record there"):
                self.log.unlink(missing_ok=True)
                empty = self.root / "empty-state"
                empty.mkdir(exist_ok=True)
                result = self.run_script(name, language="en_US.UTF-8", extra={"XDG_STATE_HOME": str(empty)})
                self.assert_refused_untouched(result, "not authorized by swayshell", name)

    def test_the_check_agrees_with_the_launcher_on_awkward_trees(self):
        # Names that sort differently by bytes and by path components, spaces, accents, empty and binary
        # files, a nested folder, a git folder and the installer metadata (the last two are not hashed).
        module = self.make_module("awkward")
        files = {"a/x": b"1", "a.b": b"2", "a-b/c": b"3", "A": b"4", "zz folder/inner file.txt": b"5",
                 "ñandú.txt": b"6", "empty": b"", "binary.bin": bytes(range(256)) * 3, ".hidden": b"7",
                 "deep/er/still/file": b"8", ".git/config": b"not hashed", ".source.json": b"not hashed",
                 "a/.source.json": b"hashed", "a/b.git": b"hashed"}
        for relative, content in files.items():
            path = module / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
        (module / "empty folder").mkdir()
        trusted = self.authorize(module)
        for name in SCRIPTS:
            with self.subTest(script=name):
                self.log.unlink(missing_ok=True)
                result = self.run_script(name, module=trusted)
                self.assertEqual(result.returncode, 0, result.stderr)
        # Metadata and git data are outside the fingerprint, so changing them is not an edit...
        (trusted / ".source.json").write_bytes(b"other metadata")
        (trusted / ".git/config").write_bytes(b"other git data")
        self.assertEqual(self.run_script("desinstalar-permisos.sh", module=trusted).returncode, 0)
        # ...but the same name one level down is part of the code.
        (trusted / "a/.source.json").write_bytes(b"edited")
        result = self.run_script("desinstalar-permisos.sh", language="en_US.UTF-8", module=trusted)
        self.assertEqual(result.returncode, 1)
        self.assertIn("has been modified", result.stderr)

    def test_the_check_is_the_same_block_in_both_scripts_and_runs_before_anything_else(self):
        blocks = []
        for name in SCRIPTS:
            text = (MODULE / name).read_text()
            found = CHECK_BLOCK.findall(text)
            self.assertEqual(len(found), 1, name)
            blocks.append(found[0])
            before, after = text.split(found[0])
            with self.subTest(script=name):
                # Before the check there is only shell syntax and the root refusal: no command is run.
                self.assertIn("(( EUID == 0 ))", before)
                for line in before.splitlines():
                    if not line.lstrip().startswith("#"):
                        self.assertNotRegex(line, r"/usr/s?bin/|python")
                # The work (python, sudo, temporary files) starts only after it.
                self.assertRegex(after, r"/usr/bin/(python3|sudo|mktemp)")
                # And the block runs no python, no sudo and nothing that changes the system.
                for line in found[0].splitlines():
                    if not line.lstrip().startswith("#"):
                        self.assertNotRegex(line, r"python|\bsudo\b|/usr/s?bin/(install|mktemp|rm|udevadm|modprobe)")
        self.assertEqual(blocks[0], blocks[1])


if __name__ == "__main__":
    unittest.main()
