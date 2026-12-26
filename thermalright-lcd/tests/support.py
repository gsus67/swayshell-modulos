"""Apoyo común de las pruebas: HOME temporal y rutas del módulo."""

import contextlib
import itertools
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.dont_write_bytecode = True

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

TEXT_SUFFIXES = {".py", ".qml", ".json", ".md", ".sh", ".cpp", ".hpp", ".txt"}


# Variables del usuario que hacen falta para encontrar Qt, libusb y el compilador, y
# para ejecutar el binario recién compilado (pkg-config, rutas de cabeceras y de
# bibliotecas, complementos de Qt). Lo demás del entorno no se hereda.
TOOLCHAIN_VARIABLES = (
    "PATH", "PKG_CONFIG_PATH", "PKG_CONFIG_LIBDIR", "PKG_CONFIG_SYSROOT_DIR",
    "CPATH", "CPLUS_INCLUDE_PATH", "LIBRARY_PATH", "LD_LIBRARY_PATH",
    "QT_PLUGIN_PATH", "QML_IMPORT_PATH", "QML2_IMPORT_PATH",
)


def toolchain_environment(source):
    """Entorno mínimo para comprobar la herramienta, compilar y ejecutar el motor:
    solo las variables de TOOLCHAIN_VARIABLES que `source` tenga definidas. La
    comprobación previa y la compilación usan exactamente este entorno, así que no
    puede ocurrir que una vea Qt y la otra no."""
    return {name: source[name] for name in TOOLCHAIN_VARIABLES if source.get(name)}


def module_files():
    """Todo lo que hay en el módulo (las cachés de Python no se esconden: no debe haberlas)."""
    yield from sorted(ROOT.rglob("*"))


def text_files():
    """Archivos de texto del módulo: por sufijo y todos los que no tienen ninguno
    (`LICENSE`, los `qmldir`). Un archivo nuevo sin sufijo queda así vigilado por
    las pruebas de higiene sin tener que darlo de alta."""
    for path in module_files():
        if path.is_file() and (path.suffix in TEXT_SUFFIXES or path.suffix == ""):
            yield path


class EngineProcess:
    """Un motor lanzado con su salida (stdout y stderr juntos) en un archivo: nadie tiene
    que leer una tubería para que el motor no se bloquee, y la salida completa está
    disponible cuando algo falla."""

    def __init__(self, command, environment, log_path):
        self.log_path = Path(log_path)
        with open(self.log_path, "wb") as log:
            self.process = subprocess.Popen(command, env=environment, stdin=subprocess.DEVNULL,  # noqa: S603  # argv fijo sin shell: el binario recién compilado en el HOME temporal
                                            stdout=log, stderr=subprocess.STDOUT)

    def output(self):
        try:
            return self.log_path.read_text(encoding="utf-8", errors="replace")
        except OSError as error:
            return f"(no se pudo leer la salida del motor: {error})"

    def report(self):
        return f"--- salida del motor ({self.log_path.name}) ---\n{self.output().rstrip()}\n--- fin de la salida del motor ---"

    def wait_ready(self, ready, attempts=100, pause=0.1):
        """Espera a que `ready()` sea verdadero; si el motor termina o no llega a estar
        listo, falla con su salida."""
        for _ in range(attempts):
            if ready():
                return
            code = self.process.poll()
            if code is not None:
                raise AssertionError(f"el motor terminó (código {code}) antes de estar listo.\n{self.report()}")
            time.sleep(pause)
        raise AssertionError(f"el motor no estuvo listo a tiempo.\n{self.report()}")

    def stop(self):
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(5)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(5)


class EngineOutputOnFailure(unittest.TestCase):
    """Pruebas que lanzan motores: si la prueba falla, el informe de fallo lleva la
    salida de cada motor lanzado con `start_engine`, sin importar dónde falló."""

    _engine_numbers = itertools.count(1)
    engine_logs = None  # carpeta donde se guardan las salidas (la fija la clase o la prueba)

    def start_engine(self, command, environment):
        engine = EngineProcess(command, environment, Path(self.engine_logs) / f"engine-{next(self._engine_numbers)}.log")
        self.addCleanup(engine.stop)
        self.__dict__.setdefault("_engines", []).append(engine)
        return engine

    def run(self, result=None):
        self._engines = []
        first_failure = len(result.failures) if result is not None else 0
        first_error = len(result.errors) if result is not None else 0
        outcome = super().run(result)
        final = result if result is not None else outcome
        if final is not None:
            for name, first in (("failures", first_failure), ("errors", first_error)):
                entries = getattr(final, name)
                for index in range(first, len(entries)):
                    test, text = entries[index]
                    if getattr(test, "test_case", test) is not self:
                        continue
                    # La salida se añade una sola vez: ya puede ir en el propio mensaje del fallo.
                    missing = [engine.report() for engine in self._engines if engine.report() not in text]
                    if missing:
                        missing_text = "\n".join(missing)
                        entries[index] = (test, f"{text}\n{missing_text}\n")
        return outcome


class TempHome(unittest.TestCase):
    """Cada prueba corre con HOME y XDG_* en una carpeta temporal."""

    def setUp(self):
        self._stack = contextlib.ExitStack()
        self.addCleanup(self._stack.close)
        self.home = Path(self._stack.enter_context(tempfile.TemporaryDirectory(prefix="tlcd-")))
        saved = {key: os.environ.get(key) for key in (
            "HOME", "XDG_CACHE_HOME", "XDG_CONFIG_HOME", "XDG_STATE_HOME", "XDG_RUNTIME_DIR",
            "LC_ALL", "LC_MESSAGES", "LANG")}
        self.addCleanup(self._restore, saved)
        os.environ["HOME"] = str(self.home)
        for key in ("XDG_CACHE_HOME", "XDG_CONFIG_HOME", "XDG_STATE_HOME"):
            os.environ.pop(key, None)
        os.environ["XDG_RUNTIME_DIR"] = str(self.home / "run")
        (self.home / "run").mkdir()
        os.environ["LC_ALL"] = "es_ES.UTF-8"

    @staticmethod
    def _restore(saved):
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
