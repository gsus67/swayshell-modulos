import json
import re
import unittest

from .support import ROOT, module_files

SECTIONS = {"left", "center-left", "center", "center-right", "right"}
PERMISSIONS = {"files", "process", "network", "credentials", "auth", "firewall", "admin"}
KEYS = {"schema", "id", "name", "nameKey", "widget", "panel", "packages", "network",
        "defaultEnabled", "defaultSection", "settings", "permissions"}
QML_NAME = re.compile(r"[A-Z][A-Za-z0-9_]{0,63}\.qml")


class ManifestTest(unittest.TestCase):
    def setUp(self):
        self.data = json.loads((ROOT / "module.json").read_text(encoding="utf-8"))

    def test_schema_one_without_unknown_keys(self):
        self.assertEqual(self.data["schema"], 1)
        self.assertLessEqual(set(self.data), KEYS)

    def test_identity(self):
        self.assertEqual(self.data["id"], ROOT.name)
        self.assertRegex(self.data["id"], r"^[a-z][a-z0-9-]{0,63}$")
        self.assertEqual(self.data["nameKey"], "module.%s.name" % self.data["id"])

    def test_widget_is_mandatory_and_files_exist(self):
        for key in ("widget", "panel"):
            self.assertRegex(self.data[key], QML_NAME)
            self.assertTrue((ROOT / self.data[key]).is_file())

    def test_safe_defaults(self):
        self.assertIs(self.data["network"], False)
        self.assertIs(self.data["defaultEnabled"], False)
        self.assertIn(self.data["defaultSection"], SECTIONS)
        permissions = self.data.get("permissions", [])
        self.assertEqual(len(permissions), len(set(permissions)))
        self.assertLessEqual(set(permissions), PERMISSIONS)
        self.assertNotIn("admin", permissions)

    def test_qml_names_follow_the_installer_rule(self):
        for path in module_files():
            if path.suffix == ".qml":
                self.assertRegex(path.name, QML_NAME)

    def test_package_lists(self):
        for key in ("required", "optional"):
            for name in self.data["packages"].get(key, []):
                self.assertRegex(name, r"^[A-Za-z0-9][A-Za-z0-9+_.-]{0,127}$")

    def test_image_format_packages_are_declared_for_the_formats_offered(self):
        # El panel ofrece WebP y SVG (lo comprueba tests/qml/TstPanelLifecycle.qml con el
        # diálogo real del panel): sus complementos de Qt son paquetes opcionales de Fedora.
        optional = self.data["packages"]["optional"]
        self.assertIn("qt6-qtimageformats", optional)
        self.assertIn("qt6-qtsvg", optional)

    def test_readme_uses_the_real_commands_and_declares_the_packages(self):
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        for command in ("swayshellctl module install ./%s" % self.data["id"],
                        "swayshellctl module trust %s" % self.data["id"],
                        "swayshellctl enable %s" % self.data["id"]):
            self.assertIn(command, readme)
        self.assertIsNone(re.search(r"^swayshell (module|enable)\b", readme, re.M))
        for name in self.data["packages"]["optional"]:
            self.assertIn(name, readme)


if __name__ == "__main__":
    unittest.main()
