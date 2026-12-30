"""Prueba con el motor QML real (qt6-qtdeclarative): crea y destruye Panel.qml.

Falla (no se salta) si falta qmltestrunner. Quickshell.Io y qs.core se sustituyen por los
stubs de tests/qml/stubs, de modo que no se lanza ningún proceso real y no se
toca el perfil del usuario (HOME y XDG_* temporales).
"""

import os
import re
import subprocess
import tempfile
import unittest

from .support import ROOT

RUNNERS = ("/usr/bin/qmltestrunner-qt6", "/usr/lib64/qt6/bin/qmltestrunner", "/usr/bin/qmltestrunner6")
QML_DIR = ROOT / "tests" / "qml"
# Avisos del motor QML que delatan un error real del panel o de un sustituto.
QML_WARNING = re.compile(
    r"Unable to assign|TypeError|ReferenceError|is not defined|Cannot read property|Cannot assign|"
    r"is not a function|Binding loop|unavailable|is not installed|Cannot anchor|Cannot set property")


def runner_path():
    return next((path for path in RUNNERS if os.access(path, os.X_OK)), None)


class PanelLifecycleRuntimeTest(unittest.TestCase):
    def test_qml_files_of_the_test_exist(self):
        for relative in ("TstPanelLifecycle.qml", "stubs/Quickshell/Io/qmldir", "stubs/Quickshell/Io/Process.qml",
                         "stubs/qs/core/qmldir", "stubs/qs/core/Theme.qml", "stubs/qs/core/BarModule.qml",
                         "stubs/qs/core/Icons.qml", "stubs/qs/core/I18n.qml",
                         "stubs/QtQuick/Dialogs/qmldir", "stubs/QtQuick/Dialogs/FileDialog.qml"):
            self.assertTrue((QML_DIR / relative).is_file(), relative)

    def test_theme_stub_defines_every_theme_property_the_module_uses(self):
        # Una propiedad que falta no rompe la carga: da un aviso de enlace y el
        # color queda sin definir, así que se vigila aquí además de en el motor.
        stub = (QML_DIR / "stubs" / "qs" / "core" / "Theme.qml").read_text(encoding="utf-8")
        defined = set(re.findall(r"(?:property\s+\w+|function)\s+(\w+)", stub))
        used = set()
        for path in ROOT.glob("*.qml"):
            used.update(re.findall(r"\bTheme\.(\w+)", path.read_text(encoding="utf-8")))
        self.assertTrue(used)
        self.assertEqual(sorted(used - defined), [])
        self.assertIn("critical", used)
        self.assertIn("statusWarn", used)

    def test_every_module_qml_file_is_loaded_by_the_runtime_test(self):
        # La garantía de que ningún archivo QML puede arrancar un proceso, un temporizador
        # o una lectura sin que lo vea una prueba con el motor real depende de que la
        # prueba cargue TODOS los archivos del módulo: uno nuevo sin cargar la haría
        # fallar aquí. (No busca nada prohibido: comprueba la cobertura del motor real.)
        runtime = (QML_DIR / "TstPanelLifecycle.qml").read_text(encoding="utf-8")
        loaded = set(re.findall(r'"([A-Za-z0-9_]+\.qml)"', runtime))
        loaded.update(re.findall(r'resolvedUrl\("\.\./\.\./([A-Za-z0-9_]+\.qml)"\)', runtime))
        present = {path.name for path in ROOT.glob("*.qml")}
        self.assertEqual(sorted(present - loaded), [], "archivos QML que ninguna prueba con el motor real carga")
        self.assertEqual(sorted(loaded - present), [], "la prueba carga archivos que no existen")

    def test_shell_stubs_define_everything_the_module_uses(self):
        icons = (QML_DIR / "stubs" / "qs" / "core" / "Icons.qml").read_text(encoding="utf-8")
        defined = set(re.findall(r"(?:property\s+\w+|function)\s+(\w+)", icons))
        used = set()
        for path in ROOT.glob("*.qml"):
            used.update(re.findall(r"\bIcons\.(\w+)", path.read_text(encoding="utf-8")))
        self.assertEqual(sorted(used - defined), [])
        # El widget elige entre el glifo Nerd y el respaldo Unicode del shell.
        self.assertIn("useNerd", used)
        self.assertIn("glyph", used)
        qmldir = (QML_DIR / "stubs" / "qs" / "core" / "qmldir").read_text(encoding="utf-8")
        for name in ("Theme", "I18n", "Icons", "BarModule"):
            self.assertRegex(qmldir, rf"\b{name} 1\.0 {name}\.qml")

    def test_runtime_warning_patterns_catch_binding_errors(self):
        for line in ('Panel.qml:195:17: Unable to assign [undefined] to QColor', "TypeError: Cannot read property 'x' of undefined",
                     "ReferenceError: Foo is not defined", "Panel.qml:9: Binding loop detected for property \"width\"",
                     'module "qs.core" is not installed', "Panel.qml:5:1: Type TrButton unavailable"):
            self.assertIsNotNone(QML_WARNING.search(line), line)
        self.assertIsNone(QML_WARNING.search("PASS   : PanelLifecycle::test_open_panel_reads_at_once_and_every_two_seconds()"))

    def test_panel_behaves_in_the_real_qml_engine(self):
        # Sin qmltestrunner la prueba FALLA, no se salta: es la única que demuestra, con el
        # motor QML real, que el panel no sondea al cargarse ni cerrado y que envía lo
        # que debe (brillo, paleta, diálogos); sin ella solo quedarían guardas de texto.
        runner = runner_path()
        self.assertIsNotNone(runner, "falta qmltestrunner (paquete qt6-qtdeclarative-devel de Fedora): sin él no hay "
                                     "forma de demostrar el comportamiento del panel en el motor QML")
        with tempfile.TemporaryDirectory(prefix="tlcd-qml-") as home:
            environment = {
                "HOME": home, "XDG_RUNTIME_DIR": home, "XDG_CACHE_HOME": home + "/cache",
                "XDG_CONFIG_HOME": home + "/config", "XDG_STATE_HOME": home + "/state",
                "QT_QPA_PLATFORM": "offscreen", "LC_ALL": "es_ES.UTF-8",
                "PATH": os.environ.get("PATH", ""),
            }
            done = subprocess.run(  # noqa: S603  # argv fijo sin shell: qmltestrunner de una ruta absoluta de Fedora
                [runner, "-input", str(QML_DIR / "TstPanelLifecycle.qml"), "-import", str(QML_DIR / "stubs")],
                env=environment, capture_output=True, text=True, timeout=180, check=False, stdin=subprocess.DEVNULL)
        output = done.stdout + done.stderr
        self.assertEqual(done.returncode, 0, output)
        self.assertIn("Totals:", output)
        self.assertNotIn("FAIL!", output)
        # Un error de enlace, de tipo o de referencia en el QML no hace fallar la
        # prueba por sí solo: se busca en la salida.
        warnings = [line for line in output.splitlines() if QML_WARNING.search(line)]
        self.assertEqual(warnings, [], "avisos de QML:\n" + "\n".join(warnings))


if __name__ == "__main__":
    unittest.main()
