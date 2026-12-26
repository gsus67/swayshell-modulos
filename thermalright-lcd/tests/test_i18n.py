import ast
import json
import os
import re
import unittest

from tlcd import i18n

from .support import ROOT, TempHome

C_STRING = re.compile(r'"((?:[^"\\\n]|\\.)*)"')
UI_TEXT = re.compile(r'uiText\(\s*"((?:[^"\\\n]|\\.)*)"\s*\)')
# Textos que el motor guarda en español y traduce al construir la respuesta.
DEFERRED_TEXT = re.compile(r'\b(?:fail|setAudioFailure)\(\s*"((?:[^"\\\n]|\\.)*)"')
QML_TR = re.compile(r'\btr\(\s*"((?:[^"\\\n]|\\.)*)"')
PLACEHOLDER = re.compile(r"%\d")


def load_catalog():
    return json.loads((ROOT / "i18n" / "messages.json").read_text(encoding="utf-8"))["en"]


def unescape(text):
    return json.loads('"%s"' % text)


def python_sources():
    for path in sorted((ROOT / "tlcd").glob("*.py")):
        yield path
    yield ROOT / "bin" / "thermalright_lcd.py"


def python_translated():
    found = set()
    for path in python_sources():
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "tr"
                    and node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str)):
                found.add(node.args[0].value)
    return found


def cpp_translated():
    found = set()
    for path in (ROOT / "src").glob("*.[ch]pp"):
        source = path.read_text(encoding="utf-8")
        found.update(unescape(m) for m in UI_TEXT.findall(source))
        found.update(unescape(m) for m in DEFERRED_TEXT.findall(source))
    return found


def qml_translated():
    found = set()
    for path in ROOT.glob("*.qml"):
        found.update(unescape(m) for m in QML_TR.findall(path.read_text(encoding="utf-8")))
    return found


def every_literal():
    """Todos los textos literales de las fuentes, para detectar claves huérfanas."""
    literals = set()
    for path in python_sources():
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                literals.add(node.value)
    for path in list((ROOT / "src").glob("*.[ch]pp")) + list(ROOT.glob("*.qml")):
        for match in C_STRING.findall(path.read_text(encoding="utf-8")):
            try:
                literals.add(unescape(match))
            except ValueError:
                literals.add(match)
    return literals


class CatalogTest(unittest.TestCase):
    def setUp(self):
        self.catalog = load_catalog()

    def test_every_translated_text_has_english(self):
        for source, name in ((python_translated(), "Python"), (cpp_translated(), "C++"), (qml_translated(), "QML")):
            self.assertTrue(source, name)
            missing = sorted(text for text in source if text not in self.catalog)
            self.assertEqual(missing, [], "%s sin traducir" % name)

    def test_dynamic_texts_have_english(self):
        # Textos que llegan por listas o por el motor y no aparecen dentro de tr("...").
        for text in ("Aire", "Bomba", "Bomba RGB", "Ventiladores", "Ventiladores RGB", "Tiras RGB", "Módulos de RAM",
                     "movimiento alto", "movimiento medio", "movimiento bajo", "imagen quieta", "CPU ocupada"):
            self.assertIn(text, self.catalog)

    def test_no_orphan_keys(self):
        literals = every_literal()
        orphans = sorted(key for key in self.catalog if key not in literals)
        self.assertEqual(orphans, [])

    def test_values_are_text_with_same_placeholders(self):
        for source, english in self.catalog.items():
            self.assertIsInstance(english, str)
            self.assertTrue(english.strip(), source)
            self.assertEqual(sorted(PLACEHOLDER.findall(source)), sorted(PLACEHOLDER.findall(english)), source)

    def test_catalog_is_free_of_duplicates(self):
        duplicates = []

        def no_duplicates(pairs):
            keys = [key for key, _ in pairs]
            duplicates.extend(sorted({key for key in keys if keys.count(key) > 1}))
            return dict(pairs)

        raw = (ROOT / "i18n" / "messages.json").read_text(encoding="utf-8")
        catalog = json.loads(raw, object_pairs_hook=no_duplicates)
        self.assertEqual(sorted(catalog), ["en"])
        self.assertEqual(duplicates, [])


class LanguageTest(TempHome):
    def test_spanish_returns_source(self):
        os.environ["LC_ALL"] = "es_ES.UTF-8"
        self.assertEqual(i18n.tr("Brillo"), "Brillo")

    def test_english_uses_catalog_and_placeholders(self):
        os.environ["LC_ALL"] = "en_US.UTF-8"
        self.assertEqual(i18n.tr("Brillo"), "Brightness")
        self.assertEqual(i18n.tr("Falló la orden: %1", "x"), "Command failed: x")

    def test_language_falls_back_to_lang(self):
        os.environ.pop("LC_ALL")
        os.environ.pop("LC_MESSAGES", None)
        os.environ["LANG"] = "es_ES.UTF-8"
        self.assertEqual(i18n.language(), "es")
        os.environ["LANG"] = "de_DE.UTF-8"
        self.assertEqual(i18n.language(), "en")

    def test_unknown_text_is_returned_unchanged(self):
        os.environ["LC_ALL"] = "en_US.UTF-8"
        self.assertEqual(i18n.tr("no existe"), "no existe")


if __name__ == "__main__":
    unittest.main()
