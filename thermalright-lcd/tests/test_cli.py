import contextlib
import importlib.util
import io
import json
import os
import pathlib
import shlex
import subprocess
import sys
import unittest
from unittest import mock

from .support import ROOT, TempHome

ENTRY = ROOT / "bin" / "thermalright_lcd.py"


def load_entry():
    spec = importlib.util.spec_from_file_location("thermalright_lcd_entry", ENTRY)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class CliTest(TempHome):
    def call(self, *argv):
        module = load_entry()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = module.main(list(argv))
        return code, out.getvalue()

    def test_no_arguments_is_an_error_in_json(self):
        code, text = self.call()
        self.assertEqual(code, 1)
        self.assertFalse(json.loads(text)["ok"])

    def test_unknown_action_is_refused(self):
        for argv in (("rm",), ("cmd",), ("build", "x"), ("service-mask",), ("service-start", "x")):
            code, text = self.call(*argv)
            self.assertEqual(code, 1, argv)
            self.assertFalse(json.loads(text)["ok"])

    def test_udev_rules_and_ids_come_from_the_table(self):
        code, text = self.call("udev-rules")
        self.assertEqual(code, 0)
        self.assertIn('TAG+="uaccess"', text)
        code, text = self.call("udev-ids")
        self.assertEqual(text.split(), ["0416", "5302"])

    def test_system_reports_state_without_engine_or_service(self):
        with mock.patch("tlcd.service.subprocess.run") as run:
            code, text = self.call("system")
        run.assert_not_called()
        data = json.loads(text)
        self.assertEqual(code, 0)
        self.assertFalse(data["engine"]["built"])
        self.assertFalse(data["service"]["installed"])
        self.assertTrue(data["udevScript"].endswith("scripts/install-udev.sh"))
        self.assertEqual(data["models"], [{"id": "0416:5302", "name": "Trofeo Vision"}])

    def test_cmd_without_engine_explains_service(self):
        code, text = self.call("cmd", "status")
        self.assertEqual(code, 1)
        self.assertIn("swayshell-thermalright-lcd", json.loads(text)["message"])

    def test_isolated_run_writes_no_bytecode_and_no_state(self):
        before = set(ROOT.rglob("*"))
        env = {"HOME": str(self.home), "XDG_RUNTIME_DIR": str(self.home / "run"), "LC_ALL": "en_US.UTF-8", "PATH": os.environ.get("PATH", "")}
        result = subprocess.run([sys.executable, "-I", "-B", str(ENTRY), "cmd", "status"],  # noqa: S603  # argv fijo sin shell: el intérprete de la prueba y el script del propio módulo
                                capture_output=True, text=True, env=env, check=False, timeout=30)
        data = json.loads(result.stdout)
        self.assertEqual(result.returncode, 1)
        self.assertIn("The engine is stopped", data["message"])
        self.assertEqual(before, set(ROOT.rglob("*")))
        self.assertEqual(sorted(p.name for p in self.home.iterdir()), ["run"])

    def test_udev_command_survives_spaces_and_shell_metacharacters(self):
        module = load_entry()
        for folder in ("/opt/mi módulo", "/opt/a b/c", "/opt/a'b", "/opt/$(id)/`x`;y", "/opt/plain"):
            root = pathlib.Path(folder)
            parts = shlex.split(module.udev_command(root))
            self.assertEqual(parts, ["bash", str(root / "scripts" / "install-udev.sh")])

    def test_system_state_offers_the_ready_to_paste_udev_command(self):
        with mock.patch("tlcd.service.subprocess.run"):
            data = json.loads(self.call("system")[1])
        parts = shlex.split(data["udevCommand"])
        self.assertEqual(parts, ["bash", data["udevScript"]])

    def test_loading_every_module_starts_nothing_and_opens_no_socket(self):
        names = ("subprocess.run", "subprocess.Popen", "socket.socket.connect", "os.system", "os.popen")
        patches = [mock.patch(name, side_effect=AssertionError(name)) for name in names]
        with contextlib.ExitStack() as stack:
            for patch in patches:
                stack.enter_context(patch)
            # Importación limpia (sys.modules se restaura al salir): el código de módulo no actúa.
            stack.enter_context(mock.patch.dict(sys.modules))
            for key in [key for key in sys.modules if key == "tlcd" or key.startswith("tlcd.")]:
                del sys.modules[key]
            for name in ("tlcd", "tlcd.paths", "tlcd.i18n", "tlcd.devices", "tlcd.client", "tlcd.build", "tlcd.service"):
                importlib.import_module(name)
            load_entry()

    def test_every_action_is_idle_until_asked(self):
        # Sin acción (o con una desconocida) solo se imprime la ayuda: ni motor ni systemctl.
        with mock.patch("tlcd.service.subprocess.run") as service_run, \
                mock.patch("tlcd.build.subprocess.run") as build_run, \
                mock.patch("tlcd.client.socket.socket") as sock:
            for argv in ((), ("nada",), ("system", "extra"), ("build", "extra")):
                code, text = self.call(*argv)
                self.assertEqual(code, 1)
                self.assertFalse(json.loads(text)["ok"])
        service_run.assert_not_called()
        build_run.assert_not_called()
        sock.assert_not_called()


if __name__ == "__main__":
    unittest.main()
