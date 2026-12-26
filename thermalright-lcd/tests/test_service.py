import os
import subprocess
import unittest
from unittest import mock

from tlcd import SERVICE, paths, service

from .support import TempHome


def completed(code=0, out="", err=""):
    return subprocess.CompletedProcess([], code, out, err)


class ServiceTest(TempHome):
    def make_engine(self):
        paths.cache_dir().mkdir(parents=True)
        paths.engine_path().write_text("binario", encoding="utf-8")
        os.chmod(paths.engine_path(), 0o700)

    def test_unit_text_has_expected_hardening(self):
        text = service.unit_text(paths.engine_path())
        self.assertIn('ExecStart="%s"' % paths.engine_path(), text)
        self.assertIn("WantedBy=default.target", text)
        self.assertIn("NoNewPrivileges=true", text)
        self.assertIn("UMask=0077", text)
        self.assertIn("QT_QPA_PLATFORM=offscreen", text)
        self.assertIn("Restart=on-failure", text)
        self.assertNotIn("User=", text)
        self.assertNotIn("sudo", text)

    def test_unit_confines_the_engine_to_its_state_and_runtime_folders(self):
        text = service.unit_text(paths.engine_path())
        for line in ("PrivateTmp=true", "ProtectSystem=strict", "ProtectHome=read-only",
                     "LockPersonality=true", 'ReadWritePaths=%%t "%s"' % paths.state_dir()):
            self.assertIn(line + "\n", text)
        families = [l for l in text.splitlines() if l.startswith("RestrictAddressFamilies=")]
        self.assertEqual(families, ["RestrictAddressFamilies=AF_UNIX AF_NETLINK"])
        # La única línea con %t es la de escritura; el resto de especificadores no se usan.
        self.assertEqual([l for l in text.splitlines() if "%" in l], ['ReadWritePaths=%%t "%s"' % paths.state_dir()])

    def test_enable_creates_the_private_state_folder_the_unit_may_write(self):
        self.make_engine()
        self.assertFalse(paths.state_dir().exists())
        with mock.patch("tlcd.service.subprocess.run", return_value=completed()):
            service.enable()
        self.assertTrue(paths.state_dir().is_dir())
        self.assertEqual(oct(paths.state_dir().stat().st_mode & 0o777), "0o700")

    def test_disable_keeps_the_unit_when_systemctl_fails(self):
        self.make_engine()
        with mock.patch("tlcd.service.subprocess.run", return_value=completed()):
            service.enable()
        with mock.patch("tlcd.service.subprocess.run", return_value=completed(1, "", "sin bus")) as run:
            result = service.disable()
        self.assertFalse(result["ok"])
        self.assertIn("sin bus", result["message"])
        self.assertTrue(paths.unit_path().is_file())
        self.assertEqual(run.call_count, 1)

    def test_disable_without_a_unit_calls_nothing(self):
        with mock.patch("tlcd.service.subprocess.run") as run:
            result = service.disable()
        self.assertTrue(result["ok"])
        run.assert_not_called()

    def test_disable_reloads_systemd_after_removing_the_unit(self):
        self.make_engine()
        with mock.patch("tlcd.service.subprocess.run", return_value=completed()):
            service.enable()
        with mock.patch("tlcd.service.subprocess.run", return_value=completed()) as run:
            service.disable()
        self.assertEqual([call.args[0][2:] for call in run.call_args_list],
                         [["disable", "--now", SERVICE + ".service"], ["daemon-reload"]])

    def test_unit_rejects_unsafe_paths(self):
        for bad in ("relativo", "/opt/a\nExecStart=/bin/sh", "/opt/a%h", '/opt/a"b', "/opt/a$b"):
            with self.assertRaises(ValueError):
                service.unit_text(bad)

    def test_import_and_state_do_not_start_anything(self):
        with mock.patch("tlcd.service.subprocess.run") as run:
            state = service.state()
        run.assert_not_called()
        self.assertEqual(state, {"ok": True, "installed": False, "enabled": False, "active": False})

    def test_enable_needs_a_built_engine(self):
        with mock.patch("tlcd.service.subprocess.run") as run:
            result = service.enable()
        self.assertFalse(result["ok"])
        self.assertIn("Compila el motor", result["message"])
        run.assert_not_called()
        self.assertFalse(paths.unit_path().exists())

    def test_enable_writes_unit_in_user_config_and_calls_systemctl_user(self):
        self.make_engine()
        with mock.patch("tlcd.service.subprocess.run", return_value=completed()) as run:
            result = service.enable()
        self.assertTrue(result["ok"], result)
        unit = paths.unit_path()
        self.assertEqual(unit, self.home / ".config" / "systemd" / "user" / (SERVICE + ".service"))
        self.assertEqual(oct(unit.stat().st_mode & 0o777), "0o600")
        calls = [call.args[0] for call in run.call_args_list]
        self.assertEqual(calls, [["/usr/bin/systemctl", "--user", "daemon-reload"],
                                 ["/usr/bin/systemctl", "--user", "enable", "--now", SERVICE + ".service"]])
        self.assertEqual([p.name for p in unit.parent.iterdir()], [SERVICE + ".service"])

    def test_enable_reports_systemctl_failure(self):
        self.make_engine()
        with mock.patch("tlcd.service.subprocess.run", return_value=completed(1, "", "sin bus")):
            result = service.enable()
        self.assertFalse(result["ok"])
        self.assertIn("sin bus", result["message"])

    def test_disable_removes_unit(self):
        self.make_engine()
        with mock.patch("tlcd.service.subprocess.run", return_value=completed()):
            service.enable()
            result = service.disable()
        self.assertTrue(result["ok"], result)
        self.assertFalse(paths.unit_path().exists())

    def test_control_accepts_only_known_actions(self):
        with mock.patch("tlcd.service.subprocess.run") as run:
            self.assertFalse(service.control("mask")["ok"])
            self.assertFalse(service.control("enable --now x")["ok"])
        run.assert_not_called()
        with mock.patch("tlcd.service.subprocess.run", return_value=completed()) as run:
            self.assertTrue(service.control("restart")["ok"])
        self.assertEqual(run.call_args.args[0], ["/usr/bin/systemctl", "--user", "restart", SERVICE + ".service"])

    def test_missing_systemctl_is_reported(self):
        with mock.patch("tlcd.service.subprocess.run", side_effect=FileNotFoundError("/usr/bin/systemctl")) as run:
            result = service.control("start")
        self.assertFalse(result["ok"])
        self.assertEqual(run.call_args.args[0][0], "/usr/bin/systemctl")

    def test_systemctl_is_an_absolute_path_never_looked_up_in_path(self):
        self.assertEqual(service.SYSTEMCTL, "/usr/bin/systemctl")
        self.assertFalse(hasattr(service, "shutil"))

    def test_state_reads_systemctl_only_when_installed(self):
        self.make_engine()
        with mock.patch("tlcd.service.subprocess.run", return_value=completed()):
            service.enable()
        with mock.patch("tlcd.service.subprocess.run", return_value=completed(0, "enabled")):
            state = service.state()
        self.assertEqual(state, {"ok": True, "installed": True, "enabled": True, "active": True})


if __name__ == "__main__":
    unittest.main()
