import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from . import support
from .support import ROOT, module_files, text_files

# Las palabras se construyen por partes para que este archivo no las contenga enteras.
FORBIDDEN = ("omar" + "chy", "hypr" + "land", "tt" + "fx", "transcode-" + "ascii", "nv" + "ml")
MAX_FILES, MAX_DIRS, MAX_DEPTH, MAX_BYTES = 500, 500, 8, 5 * 1024 * 1024
# Datos personales y secretos, solo con patrones genéricos (nada concreto de nadie).
PERSONAL_PATTERNS = (
    ("dirección de correo", re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")),
    ("ruta de usuario", re.compile(r"/(?:home|Users)/[^/\s\"']+")),
    ("credencial o clave privada", re.compile(
        r"\bgh[pousr]_[A-Za-z0-9]{20,}|\bAKIA[0-9A-Z]{16}\b|-----BEGIN [A-Z ]*PRIVATE KEY-----")),
)


class HygieneTest(unittest.TestCase):
    def test_no_foreign_names(self):
        for path in text_files():
            text = path.read_text(encoding="utf-8").lower()
            for word in FORBIDDEN:
                self.assertNotIn(word, text, "%s contiene «%s»" % (path.relative_to(ROOT), word))

    def test_no_symlinks(self):
        for path in module_files():
            self.assertFalse(path.is_symlink(), str(path))

    def test_installer_limits(self):
        files = [p for p in module_files() if p.is_file()]
        dirs = [p for p in module_files() if p.is_dir()]
        self.assertLessEqual(len(files), MAX_FILES)
        self.assertLessEqual(len(dirs), MAX_DIRS)
        self.assertLessEqual(sum(p.stat().st_size for p in files), MAX_BYTES)
        for path in files + dirs:
            self.assertLessEqual(len(path.relative_to(ROOT).parts), MAX_DEPTH)

    def test_license_and_notice_kept(self):
        self.assertIn("GNU GENERAL PUBLIC LICENSE", (ROOT / "LICENSE").read_text(encoding="utf-8"))
        self.assertTrue((ROOT / "NOTICE.md").is_file())
        self.assertTrue((ROOT / "README.md").is_file())

    def test_readme_is_spanish(self):
        text = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn("Instalación", text)
        self.assertIn("Métricas", text)

    def test_no_personal_data(self):
        # Patrones genéricos: ninguna dirección de correo, ruta de usuario ni credencial.
        for path in text_files():
            text = path.read_text(encoding="utf-8")
            name = str(path.relative_to(ROOT))
            for label, pattern in PERSONAL_PATTERNS:
                found = pattern.search(text)
                self.assertIsNone(found, "%s: %s" % (name, label))

    def test_personal_patterns_detect_what_they_should(self):
        # Valores inventados, construidos por partes para que este archivo no los contenga.
        samples = {
            "correo": "alguien" + "@" + "ejemplo.org",
            "ruta de usuario": "/ho" + "me/alguien/x",
            "ruta de macOS": "/Us" + "ers/alguien",
            "credencial": "gh" + "p_" + "a" * 36,
            "clave privada": "-----BEGIN " + "PRIVATE KEY-----",
        }
        for label, sample in samples.items():
            hits = [name for name, pattern in PERSONAL_PATTERNS if pattern.search(sample)]
            self.assertTrue(hits, label)
        for harmless in ("python3 -I -B bin/x.py", "~/.cache/swayshell/x", "0416:5302", "usuario@"):
            self.assertFalse([n for n, pattern in PERSONAL_PATTERNS if pattern.search(harmless)], harmless)

    def run_python(self, arguments, home):
        """Python sin -B ni variables que lo condicionen (`-I` ignora PYTHON*): lo único
        que puede evitar el bytecode es el código del módulo o, al cargarlo como
        biblioteca, lo que fije antes quien lo importa."""
        return subprocess.run([sys.executable, "-I", *arguments], env={"PATH": "/usr/bin", "HOME": str(home)},  # noqa: S603  # argv fijo sin shell: el intérprete de la prueba con código del propio módulo
                              capture_output=True, text=True, timeout=60, check=False, stdin=subprocess.DEVNULL)

    def test_python_never_writes_bytecode(self):
        with tempfile.TemporaryDirectory(prefix="tlcd-pyc-") as name:
            temp = Path(name)
            # Control: sin esa protección Python sí deja bytecode en esta misma comprobación;
            # si no lo dejara, un módulo sin protección también pasaría la prueba.
            control = temp / "control"
            control.mkdir()
            (control / "sinproteccion.py").write_text("VALOR = 1\n", encoding="utf-8")
            done = self.run_python(["-c", "import sys; sys.path.insert(0, %r); import sinproteccion" % str(control)], temp)
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            self.assertTrue(list(control.rglob("*.pyc")), "el control no genera bytecode: la prueba no vigilaría nada")
            # La orden del módulo, sin `-B`, sobre una copia limpia: `bin/thermalright_lcd.py`
            # fija `dont_write_bytecode` antes de importar `tlcd`.
            entry_copy = self.fresh_copy(temp / "orden")
            entry = self.run_python([str(entry_copy / "bin" / "thermalright_lcd.py"), "udev-ids"], temp)
            self.assertEqual(entry.returncode, 0, entry.stdout + entry.stderr)
            self.assertRegex(entry.stdout, r"^[0-9a-f]{4} [0-9a-f]{4}\n")
            self.assertEqual(self.bytecode(entry_copy), [])
            # Cargadas como las carga el descubrimiento de `unittest` (el paquete `tests`
            # primero, luego cada módulo de prueba, que importa `tlcd`), también sin `-B`.
            # Ningún archivo cuyo propio paquete ya estuviera compilado puede evitar su
            # bytecode: el único permitido es el `__init__` de `tests`, que es lo primero
            # que Python importa y por eso se lanza la suite con `-B`.
            library_copy = self.fresh_copy(temp / "biblioteca")
            imported = self.run_python(["-c", self.LIBRARY_LOADER, str(library_copy)], temp)
            self.assertEqual(imported.returncode, 0, imported.stdout + imported.stderr)
            self.assertEqual(imported.stdout.split(), ["cargadas", *self._test_module_names()])
            self.assertEqual(self.bytecode(library_copy), ["tests/__pycache__/__init__.%s.pyc" % sys.implementation.cache_tag])
            # Con `-B`, tal como se lanzan las pruebas, no queda nada.
            guarded_copy = self.fresh_copy(temp / "con-B")
            guarded = self.run_python(["-B", "-c", self.LIBRARY_LOADER, str(guarded_copy)], temp)
            self.assertEqual(guarded.returncode, 0, guarded.stdout + guarded.stderr)
            self.assertEqual(guarded.stdout.split(), ["cargadas", *self._test_module_names()])
            self.assertEqual(self.bytecode(guarded_copy), [])

    def test_the_test_launcher_leaves_no_bytecode(self):
        # `scripts/run-tests.py` no depende de acordarse de `-B`: se relanza con `-I -B` y
        # fija `dont_write_bytecode`. Se prueba sobre una copia limpia, con una sola
        # prueba (`test_manifest.py`) para no ejecutar la suite dentro de la suite. La
        # copia conserva el nombre de la carpeta del módulo, que el manifiesto exige.
        with tempfile.TemporaryDirectory(prefix="tlcd-launcher-") as name:
            temp = Path(name)
            copy = self.fresh_copy(temp / "launcher" / ROOT.name)
            launcher = copy / "scripts" / "run-tests.py"
            # Con `-I` (el relanzamiento no hace falta)...
            done = self.run_python([str(launcher), "-p", "test_manifest.py"], temp)
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            self.assertRegex(done.stderr, r"Ran [1-9]\d* tests? in")
            self.assertEqual(self.bytecode(copy), [])
            # ...y sin `-I` ni `-B`, tal como lo escribiría quien lo lance a mano.
            plain = subprocess.run([sys.executable, str(launcher), "-p", "test_manifest.py"],  # noqa: S603  # argv fijo sin shell: el intérprete de la prueba con el guion de la copia
                                   env={"PATH": "/usr/bin", "HOME": str(temp)}, capture_output=True, text=True,
                                   timeout=60, check=False, stdin=subprocess.DEVNULL)
            self.assertEqual(plain.returncode, 0, plain.stdout + plain.stderr)
            self.assertRegex(plain.stderr, r"Ran [1-9]\d* tests? in")
            self.assertEqual(self.bytecode(copy), [])

    def test_the_test_launcher_fails_when_a_test_fails(self):
        # Un lanzador que siempre saliera con 0 no vigilaría nada.
        with tempfile.TemporaryDirectory(prefix="tlcd-launcher-") as name:
            temp = Path(name)
            copy = self.fresh_copy(temp / "launcher" / ROOT.name)
            (copy / "tests" / "test_zz_fails.py").write_text(
                "import unittest\n\n\nclass Fails(unittest.TestCase):\n    def test_fails(self):\n        self.fail('a propósito')\n",
                encoding="utf-8")
            done = self.run_python([str(copy / "scripts" / "run-tests.py"), "-p", "test_zz_fails.py"], temp)
            self.assertNotEqual(done.returncode, 0, done.stdout + done.stderr)
            self.assertIn("FAILED", done.stderr)
            self.assertEqual(self.bytecode(copy), [])

    def test_every_file_without_suffix_is_checked_by_the_text_tests(self):
        # Los `qmldir` y `LICENSE` no tienen sufijo: `text_files()` no debe dejarlos fuera
        # de las comprobaciones de nombres ajenos y de datos personales.
        checked = {path.relative_to(ROOT).as_posix() for path in text_files()}
        self.assertIn("LICENSE", checked)
        qmldirs = sorted(path.relative_to(ROOT).as_posix() for path in module_files() if path.name == "qmldir")
        self.assertTrue(qmldirs, "no hay ningún qmldir: la prueba no vigilaría nada")
        for qmldir in qmldirs:
            self.assertIn(qmldir, checked)
        for path in module_files():
            if path.is_file():
                self.assertIn(path.relative_to(ROOT).as_posix(), checked,
                              "%s no lo revisan las pruebas de higiene: dale un sufijo de TEXT_SUFFIXES" % path.relative_to(ROOT))

    def test_the_text_tests_notice_a_forbidden_word_in_a_file_without_suffix(self):
        # Control: la vigilancia de nombres ajenos llega a un archivo sin sufijo.
        with tempfile.TemporaryDirectory(prefix="tlcd-text-") as name:
            copy = self.fresh_copy(Path(name) / ROOT.name)
            (copy / "tests" / "qml" / "stubs" / "qs" / "core" / "qmldir").write_text(
                "module qs.core\n# " + FORBIDDEN[0] + "\n", encoding="utf-8")
            with mock.patch.object(support, "ROOT", copy):
                hits = [path for path in support.text_files()
                        if FORBIDDEN[0] in path.read_text(encoding="utf-8").lower()]
            self.assertEqual([path.name for path in hits], ["qmldir"])

    @staticmethod
    def fresh_copy(destination):
        """Copia del módulo con las pruebas, sin cachés ni la referencia externa."""
        shutil.copytree(ROOT, destination, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "_ref"))
        return destination

    # Carga de verdad los módulos de prueba de la copia (`argv[1]`) con el descubrimiento
    # de `unittest`, que importa cada uno sin ejecutar ninguna prueba (no hay recursión) y
    # sin que ninguno sondee nada al importarse (las comprobaciones de herramientas van en
    # `setUpClass`, no a nivel de módulo).
    # Falla si alguno no se puede importar (`_FailedTest`) o si no encuentra ninguna y
    # escribe los módulos cargados, para que la prueba compare con los archivos.
    LIBRARY_LOADER = (
        "import sys, unittest\n"
        "module = sys.argv[1]\n"
        "sys.path.insert(0, module)\n"
        "found = []\n"
        "def flatten(suite):\n"
        "    for item in suite:\n"
        "        flatten(item) if isinstance(item, unittest.TestSuite) else found.append(item)\n"
        "flatten(unittest.defaultTestLoader.discover(module + '/tests', top_level_dir=module))\n"
        "broken = [item.id() for item in found if type(item).__name__ == '_FailedTest']\n"
        "if broken or not found:\n"
        "    raise SystemExit('no se pudieron cargar las pruebas: %r' % broken)\n"
        "print('cargadas', *sorted({type(item).__module__.removeprefix('tests.') for item in found}))\n"
    )

    @staticmethod
    def _test_module_names():
        """Ayudante, no prueba: su nombre no empieza por `test_` para que `unittest` no lo recoja."""
        return sorted(path.stem for path in (ROOT / "tests").glob("test_*.py"))

    @staticmethod
    def bytecode(module):
        """Archivos .pyc de la copia (rutas relativas, ordenadas)."""
        return sorted(str(path.relative_to(module)) for path in module.rglob("*.pyc"))

    def test_suite_runs_without_bytecode(self):
        # README.md manda lanzar `python3 scripts/run-tests.py` (o `python3 -B -m unittest`):
        # sin `-B` el `__init__.py` de `tests` deja su caché, y se quedaría en el módulo
        # que luego se instala. Se mira el valor que ve el intérprete ahora (el lanzador lo
        # fija sin `-B` en la orden, igual que `tests/__init__.py`), no solo la opción.
        self.assertTrue(sys.dont_write_bytecode, "lanza las pruebas con `python3 scripts/run-tests.py`")
        self.assertEqual(sorted(str(path.relative_to(ROOT)) for path in ROOT.rglob("__pycache__")), [])
        self.assertEqual(sorted(str(path.relative_to(ROOT)) for path in ROOT.rglob("*.pyc")), [])


if __name__ == "__main__":
    unittest.main()
