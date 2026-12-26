import re
import unittest

from .support import ROOT

ALLOWED_IMPORTS = {"QtQuick", "QtQuick.Controls.Basic", "QtQuick.Dialogs", "QtQuick.Layouts", "Quickshell.Io", "qs.core"}
FORBIDDEN_FORMATS = ("RichText", "StyledText", "AutoText", "MarkdownText")
TEXT_OPEN = re.compile(r"(?<![A-Za-z0-9_.])(Text|TextEdit)\s*\{")


def qml_files():
    return sorted(ROOT.glob("*.qml"))


def block_after(text, start):
    depth = 0
    for index in range(start, len(text)):
        if text[index] == "{":
            depth += 1
        elif text[index] == "}":
            depth -= 1
            if depth == 0:
                return text[start:index + 1]
    raise AssertionError("llaves sin cerrar")


class QmlSecurityTest(unittest.TestCase):
    """Reglas de seguridad que se aplican al texto del QML: formatos de texto e importaciones.
    Lo que el módulo HACE se demuestra en el motor QML real con
    tests/qml/TstPanelLifecycle.qml, que ejecuta test_qml_runtime.py: que el widget y las
    demás piezas no arrancan nada al cargarse (ni procesos, ni lecturas, ni temporizadores),
    el sondeo solo con el panel abierto, un envío de brillo por gesto, la paleta en
    hexadecimal, los diálogos de archivos, las órdenes siempre por Python aislado y la
    orden udev mostrada tal cual."""

    def test_files_exist(self):
        names = {path.name for path in qml_files()}
        self.assertLessEqual({"Widget.qml", "Panel.qml"}, names)

    def test_every_text_is_plain(self):
        for path in qml_files():
            text = path.read_text(encoding="utf-8")
            for match in TEXT_OPEN.finditer(text):
                body = block_after(text, match.end() - 1)
                self.assertRegex(body, r"textFormat:\s*(Text|TextEdit)\.PlainText", "%s: %s sin PlainText" % (path.name, match[1]))

    def test_no_rich_formats_or_links(self):
        for path in qml_files():
            text = path.read_text(encoding="utf-8")
            for word in FORBIDDEN_FORMATS:
                self.assertNotIn(word, text, path.name)
            self.assertNotRegex(text, r"https?://", path.name)
            self.assertNotIn("Qt.openUrlExternally", text, path.name)
            self.assertNotIn("onLinkActivated", text, path.name)

    def test_imports_are_limited(self):
        for path in qml_files():
            for name in re.findall(r"^import\s+([A-Za-z0-9_.]+)", path.read_text(encoding="utf-8"), re.M):
                self.assertIn(name, ALLOWED_IMPORTS, "%s importa %s" % (path.name, name))

    def test_panel_does_not_shadow_item_state(self):
        for path in qml_files():
            text = path.read_text(encoding="utf-8")
            self.assertNotRegex(text, r"property\s+\w+\s+state\s*:", path.name)
            self.assertNotRegex(text, r"\bpanel\.state\b", path.name)

    def test_no_dependency_on_shell_internals(self):
        for path in qml_files():
            self.assertNotIn("qs.ui", path.read_text(encoding="utf-8"), path.name)


if __name__ == "__main__":
    unittest.main()
