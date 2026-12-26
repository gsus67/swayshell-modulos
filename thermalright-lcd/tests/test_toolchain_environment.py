"""Las variables de herramientas con que se comprueba el compilador son las mismas con
que se compila y se ejecuta el motor real (tests/test_engine_real.py); la compilación
y el motor añaden HOME, XDG_*, TMPDIR, QT_QPA_PLATFORM y LC_ALL temporales. No necesita
compilador ni Qt."""

import os
import unittest
from pathlib import Path
from typing import ClassVar
from unittest import mock

from tlcd import build

from . import test_engine_real
from .support import TOOLCHAIN_VARIABLES, toolchain_environment

USER_ENVIRONMENT = {
    "PATH": "/usr/bin", "PKG_CONFIG_PATH": "/opt/qt/lib/pkgconfig", "LD_LIBRARY_PATH": "/opt/qt/lib",
    "QT_PLUGIN_PATH": "/opt/qt/plugins", "HOME": "/ruta/de/prueba", "SECRETO_DE_PRUEBA": "no-se-hereda",
    "PKG_CONFIG_LIBDIR": "",
}


class ToolchainEnvironmentTest(unittest.TestCase):
    def test_only_the_variables_needed_to_find_and_run_qt_are_kept(self):
        kept = toolchain_environment(USER_ENVIRONMENT)
        self.assertEqual(kept["PKG_CONFIG_PATH"], "/opt/qt/lib/pkgconfig")
        self.assertEqual(kept["LD_LIBRARY_PATH"], "/opt/qt/lib")
        self.assertEqual(kept["QT_PLUGIN_PATH"], "/opt/qt/plugins")
        self.assertEqual(kept["PATH"], "/usr/bin")
        for name in ("HOME", "SECRETO_DE_PRUEBA", "PKG_CONFIG_LIBDIR"):  # ajenas o vacías
            self.assertNotIn(name, kept)
        self.assertTrue(set(kept) <= set(TOOLCHAIN_VARIABLES))

    def check(self, environment, fail_without=None):
        """Ejecuta toolchain_available con `environment` y devuelve (resultado, entornos vistos)."""
        seen = []

        def fake_run(command, **options):
            seen.append(dict(os.environ))
            if fail_without and fail_without not in os.environ:
                raise build.BuildError("no se encuentra Qt")
            return ""

        with mock.patch.dict(os.environ, environment, clear=True), \
                mock.patch.object(build, "find_compiler", return_value="/fake/g++"), \
                mock.patch.object(build, "find_pkg_config", return_value="/fake/pkg-config"), \
                mock.patch.object(build, "find_rcc", return_value="/fake/rcc"), \
                mock.patch.object(build, "run", side_effect=fake_run):
            result = test_engine_real.toolchain_available()
            restored = dict(os.environ)
        self.assertEqual(restored, environment)  # la comprobación no deja el entorno cambiado
        return result, seen

    def test_the_check_sees_qt_found_through_pkg_config_path(self):
        result, seen = self.check(USER_ENVIRONMENT, fail_without="PKG_CONFIG_PATH")
        self.assertTrue(result)
        self.assertTrue(seen)
        for environment in seen:
            self.assertEqual(environment["PKG_CONFIG_PATH"], "/opt/qt/lib/pkgconfig")

    def test_the_check_runs_with_the_same_reduced_environment_as_the_build(self):
        _, seen = self.check(USER_ENVIRONMENT)
        expected = toolchain_environment(USER_ENVIRONMENT)
        for environment in seen:
            self.assertEqual(environment, expected)

    def test_missing_qt_skips_instead_of_failing(self):
        environment = {key: value for key, value in USER_ENVIRONMENT.items() if key != "PKG_CONFIG_PATH"}
        result, _ = self.check(environment, fail_without="PKG_CONFIG_PATH")
        self.assertFalse(result)

    def test_the_real_engine_test_builds_and_runs_with_that_environment(self):
        # Ejecuta de verdad RealEngineTest.setUpClass (en una subclase, para no tocar las
        # limpiezas de la clase real) con build.build simulado, que guarda el entorno con
        # que se compilaría.
        seen = []

        def fake_build(root):
            seen.append(dict(os.environ))
            return {"ok": True, "message": "", "path": "/fake/engine"}

        class Probe(test_engine_real.RealEngineTest):
            _class_cleanups: ClassVar[list] = []

        before = dict(os.environ)
        with mock.patch.dict(os.environ, USER_ENVIRONMENT, clear=True), \
                mock.patch.object(build, "build", side_effect=fake_build):
            try:
                Probe.setUpClass()
                during = dict(os.environ)
                home = Probe.home
                existed = home.is_dir()
            finally:
                Probe.doClassCleanups()
            after_cleanup = dict(os.environ)
        self.assertEqual(os.environ.copy(), before)
        self.assertEqual(after_cleanup, USER_ENVIRONMENT)  # la clase devuelve el entorno que encontró
        self.assertEqual(len(seen), 1)
        compiled = seen[0]
        self.assertEqual(compiled, Probe.environment)  # compila con el mismo entorno con que lanza el motor
        self.assertEqual(during, compiled)  # y sigue así mientras dura la clase
        toolchain = {name: value for name, value in compiled.items() if name in TOOLCHAIN_VARIABLES}
        self.assertEqual(toolchain, toolchain_environment(USER_ENVIRONMENT))
        added = {name: value for name, value in compiled.items() if name not in TOOLCHAIN_VARIABLES}
        self.assertEqual(set(added), {"HOME", "XDG_RUNTIME_DIR", "XDG_STATE_HOME", "XDG_CACHE_HOME",
                                      "XDG_CONFIG_HOME", "TMPDIR", "QT_QPA_PLATFORM", "LC_ALL"})
        self.assertNotEqual(compiled["HOME"], USER_ENVIRONMENT["HOME"])
        self.assertNotIn("SECRETO_DE_PRUEBA", compiled)
        self.assertEqual(compiled["QT_QPA_PLATFORM"], "offscreen")
        self.assertTrue(existed)
        for name in ("HOME", "XDG_RUNTIME_DIR", "XDG_STATE_HOME", "XDG_CACHE_HOME", "XDG_CONFIG_HOME", "TMPDIR"):
            self.assertTrue(Path(compiled[name]).is_relative_to(home), name)
        self.assertFalse(home.exists())  # el HOME temporal se borra con la clase


if __name__ == "__main__":
    unittest.main()
