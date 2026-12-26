# SPDX-License-Identifier: GPL-3.0-or-later
"""Utilidades comunes del módulo rgb de swayshell.

Solo biblioteca estándar. Todo se ejecuta como usuario; nada de lo que hay
aquí arranca procesos ni toca el hardware.
"""

import fcntl
import hashlib
import hmac
import json
import os
import re
import secrets
import stat
import tempfile
import time
import unicodedata

NAME = "swayshell-rgb"
PORT = 6742
HOST = "127.0.0.1"
SOCKET_NAME = "sdk.sock"

# Identidad estable de un aparato USB: usb:<vid>:<pid>:<huella de la serie>.
# La huella es el HMAC-SHA-256 (64 cifras hexadecimales) del número de serie
# con una clave aleatoria propia de cada usuario (identity.key, 0600), o nada
# si el aparato no tiene serie; el número de serie nunca se guarda en claro y
# no se puede recuperar probando series sin esa clave.
IDENTITY_RE = re.compile(r"usb:[0-9a-f]{4}:[0-9a-f]{4}:(?:[0-9a-f]{64})?")
KEY_NAME = "identity.key"
KEY_LOCK_NAME = KEY_NAME + ".lock"
KEY_BYTES = 32
LOCK_SECONDS = 5.0
MAX_JSON_BYTES = 256 * 1024
MAX_ENTRIES = 1024
FORMAT = 1  # versión de devices.json


class RgbError(Exception):
    """Error con código estable; la interfaz lo traduce a es/en."""

    def __init__(self, code, detail=""):
        super().__init__(code)
        self.code = code
        self.detail = detail


def home():
    value = os.environ.get("HOME", "")
    if not value or not os.path.isabs(value):
        raise RgbError("no_home")
    return value


def _xdg(variable, fallback):
    value = os.environ.get(variable, "")
    if value and os.path.isabs(value):
        return value
    return os.path.join(home(), fallback)


def config_dir():
    return os.path.join(_xdg("XDG_CONFIG_HOME", ".config"), NAME)


def state_dir():
    return os.path.join(_xdg("XDG_STATE_HOME", ".local/state"), NAME)


def openrgb_config_dir():
    return os.path.join(state_dir(), "openrgb")


def runtime_dir():
    value = os.environ.get("XDG_RUNTIME_DIR", "")
    if not value or not os.path.isabs(value):
        raise RgbError("no_runtime")
    return os.path.join(value, NAME)


def sdk_dir():
    """Carpeta privada del socket del servidor del SDK (se comparte con la caja)."""
    return os.path.join(runtime_dir(), "sdk")


def sdk_socket():
    return os.path.join(sdk_dir(), SOCKET_NAME)


def device_id(identity):
    """Identificador corto y opaco: no deja ver el número de serie."""
    return hashlib.sha256(identity.encode("utf-8")).hexdigest()[:16]


# O_NONBLOCK: abrir una FIFO para leer sin escritor no debe bloquear nunca; el
# tipo se comprueba después sobre el descriptor ya abierto.
_READ_FLAGS = (
    os.O_RDONLY
    | getattr(os, "O_NOFOLLOW", 0)
    | getattr(os, "O_CLOEXEC", 0)
    | getattr(os, "O_NONBLOCK", 0)
)


def _open_regular(path):
    """Abre un archivo regular para leer sin seguir enlaces ni bloquearse.

    Devuelve (descriptor, fstat) o None si no existe. Cualquier otro tipo de
    archivo (FIFO, carpeta, dispositivo...) o un enlace simbólico es
    `unsafe_file`.
    """
    try:
        fd = os.open(path, _READ_FLAGS)
    except FileNotFoundError:
        return None
    except OSError as error:
        raise RgbError("unsafe_file", str(error.errno))
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise RgbError("unsafe_file")
    except BaseException:
        os.close(fd)
        raise
    return fd, info


def _read_key(path):
    """Clave de identidad guardada; None si falta o no tiene el tamaño debido."""
    opened = _open_regular(path)
    if opened is None:
        return None
    fd, info = opened
    with os.fdopen(fd, "rb") as handle:
        if info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise RgbError("unsafe_file")
        if info.st_size != KEY_BYTES:
            return None
        key = handle.read(KEY_BYTES + 1)
    return key if len(key) == KEY_BYTES else None


def _key_lock(directory):
    """Cerrojo exclusivo (flock) que serializa la creación de la clave.

    Devuelve el descriptor; cerrarlo libera el cerrojo. Si otro proceso lo
    retiene más de LOCK_SECONDS es `key_busy`.
    """
    path = os.path.join(directory, KEY_LOCK_NAME)
    try:
        fd = os.open(path, _READ_FLAGS | os.O_RDWR | os.O_CREAT, 0o600)
    except OSError as error:
        raise RgbError("unsafe_file", str(error.errno))
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid():
            raise RgbError("unsafe_file")
        deadline = time.monotonic() + LOCK_SECONDS
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return fd
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise RgbError("key_busy")
                time.sleep(0.02)
    except BaseException:
        os.close(fd)
        raise


def _store_key(directory, path, key):
    """Escribe la clave de forma atómica (archivo temporal + rename)."""
    fd, temporary = tempfile.mkstemp(prefix=".tmp-", dir=directory)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(key)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temporary, 0o600)
        os.replace(temporary, path)
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


def identity_key():
    """Clave secreta del usuario para las huellas de número de serie.

    Se crea la primera vez que hace falta (aleatoria, 0600, en la carpeta de
    configuración 0700). Si el archivo se pierde o está corrupto se genera otra
    y los aparatos habilitados dejan de reconocerse: falla cerrado.

    La creación (y la sustitución de una clave corrupta) se hace con un
    cerrojo flock y releyendo la clave una vez dentro: dos procesos a la vez
    nunca generan claves distintas ni uno sustituye la que acaba de guardar el
    otro. No usa enlaces duros, así que funciona en cualquier sistema de
    archivos.
    """
    directory = secure_directory(config_dir())
    path = os.path.join(directory, KEY_NAME)
    key = _read_key(path)
    if key is not None:
        return key
    lock = _key_lock(directory)
    try:
        key = _read_key(path)  # otro proceso pudo crearla mientras esperábamos
        if key is None:
            _store_key(directory, path, secrets.token_bytes(KEY_BYTES))
            key = _read_key(path)
    finally:
        os.close(lock)
    if key is None:
        raise RgbError("unsafe_file")
    return key


def usb_identity(vendor, product, serial, key=None):
    """Identidad estable de un aparato USB sin dejar el número de serie en claro.

    Sin serie no hace falta clave; con serie se usa `key` o, si falta, la del
    usuario (`identity_key()`).
    """
    digest = ""
    if serial:
        key = identity_key() if key is None else key
        digest = hmac.new(key, serial.encode("utf-8"), hashlib.sha256).hexdigest()
    return "usb:%s:%s:%s" % (vendor, product, digest)


def secure_directory(path):
    """Crea (si hace falta) un directorio 0700 propio, sin enlaces simbólicos."""
    parent = os.path.dirname(path)
    if parent and not os.path.isdir(parent):
        os.makedirs(parent, mode=0o700, exist_ok=True)
    try:
        os.mkdir(path, 0o700)
    except FileExistsError:
        pass
    info = os.lstat(path)
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid():
        raise RgbError("unsafe_directory")
    if info.st_mode & 0o077:
        os.chmod(path, 0o700)
    return path


def _reject_duplicates(pairs):
    seen = {}
    for key, value in pairs:
        if key in seen:
            raise ValueError("duplicate key")
        seen[key] = value
    return seen


def read_json(path):
    """Lee un JSON pequeño, sin seguir enlaces ni aceptar claves duplicadas.

    Devuelve None si el archivo no existe.
    """
    opened = _open_regular(path)
    if opened is None:
        return None
    fd, info = opened
    with os.fdopen(fd, "rb") as handle:
        if info.st_size > MAX_JSON_BYTES:
            raise RgbError("unsafe_file")
        raw = handle.read(MAX_JSON_BYTES + 1)
    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=_reject_duplicates)
    except (ValueError, UnicodeDecodeError):
        raise RgbError("invalid_file")


def atomic_write_json(path, value):
    directory = secure_directory(os.path.dirname(path))
    data = json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf-8")
    if len(data) > MAX_JSON_BYTES:
        raise RgbError("too_large")
    fd, temporary = tempfile.mkstemp(prefix=".tmp-", dir=directory)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temporary, 0o600)
        os.replace(temporary, path)
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


def devices_file():
    return os.path.join(config_dir(), "devices.json")


def _load_table():
    """Tabla {identidad: habilitado} de devices.json, o None si no existe."""
    data = read_json(devices_file())
    if data is None:
        return None
    if (
        not isinstance(data, dict)
        or set(data) != {"v", "enabled"}
        or type(data["v"]) is not int
        or data["v"] != FORMAT
        or not isinstance(data["enabled"], dict)
        or len(data["enabled"]) > MAX_ENTRIES
    ):
        raise RgbError("invalid_file")
    table = {}
    for identity, flag in data["enabled"].items():
        if not isinstance(flag, bool) or not IDENTITY_RE.fullmatch(identity):
            raise RgbError("invalid_file")
        table[identity] = flag
    return table


def enabled_identities():
    """Identidades habilitadas por el usuario (opt-in por aparato)."""
    table = _load_table()
    if table is None:
        return set()
    return {identity for identity, flag in table.items() if flag}


def save_enabled(identities, known):
    """Guarda el conjunto habilitado conservando los aparatos conocidos.

    Un archivo con formato no válido se descarta para que el usuario pueda
    volver a elegir sus aparatos.
    """
    try:
        table = _load_table() or {}
    except RgbError as error:
        if error.code != "invalid_file":
            raise
        table = {}
    for identity in known:
        table[identity] = identity in identities
    if len(table) > MAX_ENTRIES:
        raise RgbError("too_large")
    atomic_write_json(devices_file(), {"v": FORMAT, "enabled": table})


def clean_name(text, limit=80):
    """Nombre apto para mostrar: sin caracteres de control ni exóticos."""
    text = re.sub(r"[^A-Za-z0-9_ .()+\-/]", "", text or "")
    return text.strip()[:limit]


# Categorías Unicode que nunca se muestran: control (incluye saltos de línea),
# formato (marcas bidireccionales, de ancho cero), sustitutos, uso privado,
# sin asignar y separadores de línea o de párrafo.
_HIDDEN_CATEGORIES = frozenset({"Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp"})


def display_text(text, limit=80):
    """Texto de un aparato (SDK de OpenRGB) apto para mostrar, sin perder letras.

    El SDK no es de fiar: se quitan los caracteres invisibles o de control (que
    permitirían falsear lo que se ve) y se acota la longitud. No se tocan `<`,
    `>` ni `&`: la interfaz pinta todo texto de terceros como texto plano
    (`textFormat: Text.PlainText`) y una prueba lo exige.
    """
    kept = "".join(ch for ch in str(text or "") if unicodedata.category(ch) not in _HIDDEN_CATEGORIES)
    return kept.strip()[:limit].strip()
