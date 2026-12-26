# SPDX-License-Identifier: GPL-3.0-or-later
"""Compilación del motor, solo por acción explícita del usuario.

El binario se deja en la carpeta de caché del usuario, fuera de la copia
instalada del módulo. No se instala ningún paquete: si falta una herramienta,
se explica qué paquete de Fedora la aporta.
"""

import fcntl
import hashlib
import json
import os
import shlex
import shutil
import subprocess
import tempfile
from pathlib import Path

from . import VERSION, paths
from .i18n import tr

SOURCES = ("engine.cpp", "themes.cpp")
HEADERS = ("devices.hpp", "scenes.hpp", "themes.hpp", "i18n.hpp")
QT_MODULES = ("Qt6Core", "Qt6Gui", "Qt6Network", "libusb-1.0")
FLAGS = ("-std=c++17", "-O2", "-fPIC", "-Wall", "-Wextra", "-Wpedantic")
TIMEOUT = 180
SELF_TEST_OUTPUT_LIMIT = 65536  # la autocomprobación escribe pocas líneas; el tope solo evita un mensaje desmedido
RCC_FALLBACKS = ("/usr/lib64/qt6/libexec/rcc", "/usr/lib/qt6/libexec/rcc", "/usr/lib/qt6/rcc")


class BuildError(Exception):
    pass


class CommandTimeout(BuildError):
    """La orden no terminó en TIMEOUT s. Conserva lo que alcanzó a escribir."""

    def __init__(self, message, stdout="", stderr=""):
        super().__init__(message)
        self.stdout = stdout
        self.stderr = stderr


def _as_text(value):
    """Salida de una orden como texto: subprocess la entrega como bytes o como None
    cuando la orden se corta por tiempo."""
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return value


def _words(command):
    return " ".join(shlex.quote(str(a)) for a in command)


def fingerprint(root):
    """Huella de las fuentes y del catálogo de textos, para saber si el motor está al día."""
    digest = hashlib.sha256(VERSION.encode("utf-8"))
    names = [Path("src") / name for name in SOURCES + HEADERS] + [Path("i18n") / "messages.json"]
    for relative in sorted(names):
        digest.update(str(relative).encode("utf-8"))
        digest.update((Path(root) / relative).read_bytes())
    return digest.hexdigest()


def stamp_path():
    return paths.cache_dir() / "engine.json"


def status(root):
    binary = paths.engine_path()
    try:
        recorded = json.loads(stamp_path().read_text(encoding="utf-8")).get("fingerprint", "")
    except (OSError, ValueError, AttributeError):
        recorded = ""
    present = binary.is_file() and os.access(binary, os.X_OK)
    return {"ok": True, "built": present, "current": present and recorded == fingerprint(root),
            "path": str(binary)}


def _execute(command, **options):
    """Ejecuta la orden y devuelve el resultado completo, falle o no."""
    try:
        return subprocess.run(command, capture_output=True, text=True, timeout=TIMEOUT, check=False,  # noqa: S603  # argv fijo sin shell: herramientas de shutil.which o el binario recién compilado
                              stdin=subprocess.DEVNULL, **options)
    except subprocess.TimeoutExpired as error:
        raise CommandTimeout(tr("Se agotó el tiempo (%1 s) de la orden: %2", TIMEOUT, _words(command)),
                             _as_text(error.stdout), _as_text(error.stderr)) from error
    except OSError as error:
        raise BuildError(tr("Falló la orden: %1", str(error))) from error


def run(command, **options):
    try:
        result = _execute(command, **options)
    except CommandTimeout as error:
        detail = (error.stderr or error.stdout).strip()[-600:]
        raise BuildError(str(error) + ("\n" + detail if detail else "")) from error
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip()[-600:]
        text = tr("Falló la orden: %1", _words(command))
        raise BuildError(text + ("\n" + detail if detail else ""))
    return result.stdout


def find_compiler():
    for name in ("g++", "clang++", "c++"):
        found = shutil.which(name)
        if found:
            return found
    raise BuildError(tr("No se encontró un compilador C++ (g++ o clang++)."))


def find_pkg_config():
    found = shutil.which("pkg-config")
    if not found:
        raise BuildError(tr("No se encontró pkg-config."))
    return found


def find_rcc(pkg_config):
    candidates = []
    try:
        libexec = run([pkg_config, "--variable=libexecdir", "Qt6Core"]).strip()
        if libexec:
            candidates.append(os.path.join(libexec, "rcc"))
    except BuildError:
        pass
    candidates.extend(RCC_FALLBACKS)
    for candidate in candidates:
        if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
    found = shutil.which("rcc6") or shutil.which("rcc-qt6")
    if found:
        return found
    raise BuildError(tr("No se encontró el generador de recursos rcc de Qt 6."))


def qrc_text(catalog):
    from xml.sax.saxutils import escape
    return ('<RCC><qresource prefix="/"><file alias="i18n/messages.json">%s</file></qresource></RCC>\n'
            % escape(str(catalog)))


def build(root):
    """Compila el motor. Devuelve {"ok": ..., "message": ..., "path": ...}."""
    root = Path(root)
    try:
        compiler = find_compiler()
        pkg_config = find_pkg_config()
        run([pkg_config, "--exists", *QT_MODULES])
        run([pkg_config, "--atleast-version=6.7", "Qt6Core"])
        rcc = find_rcc(pkg_config)
        flags = shlex.split(run([pkg_config, "--cflags", "--libs", *QT_MODULES]))
    except BuildError as error:
        return {"ok": False, "message": str(error)}
    cache = paths.cache_dir()
    cache.mkdir(mode=0o700, parents=True, exist_ok=True)
    guard = _lock(cache)
    if guard is None:
        return {"ok": False, "message": tr("Ya hay una compilación en curso.")}
    try:
        return _build_locked(root, cache, compiler, rcc, flags)
    finally:
        os.close(guard)


def _lock(cache):
    """Bloqueo exclusivo sobre la propia carpeta de caché: dos compilaciones a la vez
    no se pisan (se libera al cerrar el descriptor o al morir el proceso)."""
    try:
        descriptor = os.open(cache, os.O_RDONLY | os.O_DIRECTORY)
    except OSError:
        return None
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(descriptor)
        return None
    return descriptor


def self_test(binary):
    """Lanza la autocomprobación del motor recién compilado; falla si no da PASS."""
    environment = dict(os.environ, QT_QPA_PLATFORM="offscreen")
    text = tr("La autocomprobación del motor falló.")
    try:
        result = _execute([str(binary), "--self-test"], env=environment, cwd=str(Path(binary).parent))
    except CommandTimeout as error:
        # Colgada: lo que el motor alcanzó a escribir dice dónde se quedó.
        raise BuildError("\n".join([text, str(error)] + _self_test_output(error.stdout, error.stderr))) from error
    if result.returncode != 0 or "PASS" not in (result.stdout or ""):
        # El motor explica en su salida qué comprobación falló (líneas FAIL en stderr):
        # el mensaje lleva esa salida, no solo el final.
        raise BuildError("\n".join([text] + _self_test_output(result.stdout, result.stderr)))


def _self_test_output(stdout, stderr):
    """Lo que escribió la autocomprobación (stderr y después stdout) como lista: con un
    solo texto, o vacía si no escribió nada. Conserva los primeros
    SELF_TEST_OUTPUT_LIMIT caracteres; lo que sobra se corta y se marca con «…»."""
    detail = "\n".join(part.strip() for part in (_as_text(stderr), _as_text(stdout)) if part and part.strip())
    if len(detail) > SELF_TEST_OUTPUT_LIMIT:
        detail = detail[:SELF_TEST_OUTPUT_LIMIT] + "\n…"
    return [detail] if detail else []


def _build_locked(root, cache, compiler, rcc, flags):
    work = Path(tempfile.mkdtemp(prefix="build-", dir=cache))
    try:
        (work / "resources.qrc").write_text(qrc_text(root / "i18n" / "messages.json"), encoding="utf-8")
        run([rcc, "--name", "translations", str(work / "resources.qrc"), "-o", str(work / "translations.cpp")])
        target = work / "engine"
        command = [compiler, *FLAGS, '-DTLCD_VERSION="%s"' % VERSION, "-I", str(root / "src"),
                   *[str(root / "src" / name) for name in SOURCES], str(work / "translations.cpp"),
                   "-o", str(target), *flags]
        run(command)
        os.chmod(target, 0o700)
        # Un motor que no pasa su autocomprobación no se instala: se conserva el anterior.
        self_test(target)
        # El sello se escribe aparte y se mueve con rename atómico, después del binario.
        stamp = work / "engine.json"
        stamp.write_text(json.dumps({"fingerprint": fingerprint(root), "version": VERSION}), encoding="utf-8")
        os.replace(target, paths.engine_path())
        os.replace(stamp, stamp_path())
    except BuildError as error:
        return {"ok": False, "message": str(error)}
    except OSError as error:
        return {"ok": False, "message": tr("Falló la orden: %1", str(error))}
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return {"ok": True, "message": tr("Compilación terminada; archivos temporales eliminados."),
            "path": str(paths.engine_path())}
