# SPDX-License-Identifier: GPL-3.0-or-later
"""Utilidades de prueba: entorno aislado, sysfs falso y servidor SDK simulado."""

import contextlib
import os
import shutil
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest

MODULE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if MODULE_DIR not in sys.path:
    sys.path.insert(0, MODULE_DIR)

from rgblib import relay, sdk  # noqa: E402
from rgblib.sdk import Controller, Mode, Reader, half, text, word  # noqa: E402

RULES = (
    "# Teclado de prueba\n"
    'SUBSYSTEMS=="usb", ATTRS{idVendor}=="1234", ATTRS{idProduct}=="abcd", TAG+="uaccess"\n'
    "# Pantalla\n"
    'SUBSYSTEMS=="usb", ATTRS{idVendor}=="0416", ATTRS{idProduct}=="5302", TAG+="uaccess"\n'
    "# Corsair\n"
    'SUBSYSTEMS=="usb", ATTRS{idVendor}=="1b1c", ATTRS{idProduct}=="2b0d", TAG+="uaccess"\n'
    "# Raton\n"
    'SUBSYSTEMS=="usb", ATTRS{idVendor}=="1234", ATTRS{idProduct}=="beef", TAG+="uaccess"\n'
)

ENV_KEYS = ("HOME", "XDG_CONFIG_HOME", "XDG_STATE_HOME", "XDG_RUNTIME_DIR")

# Los procesos auxiliares de las pruebas (hijos simulados de OpenRGB) se
# limitan para no quedar vivos indefinidamente: este preámbulo define
# `alive()`, que deja de ser cierto cuando muere el proceso que los lanzó (el
# padre cambia) o pasados HELPER_LIFETIME segundos, y los bucles de los
# auxiliares lo consultan al sondear (no es un tope duro: depende de que el
# auxiliar siga ejecutándose). Las pruebas que comprueban que el código de
# producción mata a sus hijos usan solo `within_deadline()` (tope de vida sin
# vigilar al padre) para no enmascararlo.
HELPER_LIFETIME = 60
HELPER_GUARD = (
    "import os, sys, time\n"
    "_parent = os.getppid()\n"
    "_deadline = time.monotonic() + %d\n"
    "def within_deadline():\n"
    "    return time.monotonic() < _deadline\n"
    "def alive():\n"
    "    return os.getppid() == _parent and within_deadline()\n"
) % HELPER_LIFETIME
# Escribe de forma atómica «pid hora-de-arranque» propios (campo 22 de
# /proc/self/stat) en el archivo que se pasa por argumento: con la hora de
# arranque, `watch_pid` sabe que ese pid sigue siendo de este auxiliar.
HELPER_REPORT_PID = (
    "def report_pid(path):\n"
    "    with open('/proc/self/stat', 'rb') as stat:\n"
    "        started = stat.read().rsplit(b')', 1)[1].split()[19].decode()\n"
    "    with open(path + '.tmp', 'w') as handle:\n"
    "        handle.write('%d %s' % (os.getpid(), started))\n"
    "    os.replace(path + '.tmp', path)\n"
)


# Hijo simulado que informa de su pid y vive hasta su tope de vida.
HELPER_SLEEPER = (
    HELPER_GUARD
    + HELPER_REPORT_PID
    + "report_pid(sys.argv[1])\n"
    + "while within_deadline():\n"
    + "    time.sleep(0.05)\n"
)
# Hijo que lanza un nieto (HELPER_SLEEPER) y luego espera, ignora SIGTERM o termina.
# argv: archivo de pid propio, guion del nieto, archivo de pid del nieto, modo.
HELPER_TREE = (
    HELPER_GUARD
    + HELPER_REPORT_PID
    + "import signal, subprocess\n"
    + "if sys.argv[4] == 'ignore':\n"
    + "    signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
    + "subprocess.Popen([sys.executable, '-I', '-B', '-c', sys.argv[2], sys.argv[3]])\n"
    + "report_pid(sys.argv[1])\n"
    + "if sys.argv[4] == 'exit':\n"
    + "    sys.exit(0)\n"
    + "while within_deadline():\n"
    + "    time.sleep(0.05)\n"
)


def call_with_deadline(case, function, timeout=5.0, fifo=None):
    """Ejecuta `function()` en un hilo con plazo: una llamada que se bloquea no cuelga la suite.

    Devuelve (terminó, valor, excepción). Si `fifo` es una ruta, al acabar la
    prueba se abre para escribir sin bloquear, lo que libera a un lector que se
    hubiera quedado esperando en un `open()` de esa FIFO.
    """
    outcome = {}

    def target():
        try:
            outcome["value"] = function()
        except BaseException as error:  # noqa: BLE001 - se devuelve a la prueba
            outcome["error"] = error

    if fifo is not None:
        case.addCleanup(_release_fifo, fifo)
    thread = threading.Thread(target=target, daemon=True)
    thread.start()
    thread.join(timeout)
    return not thread.is_alive(), outcome.get("value"), outcome.get("error")


def _release_fifo(path):
    try:
        os.close(os.open(path, os.O_WRONLY | os.O_NONBLOCK))
    except OSError:
        pass


# Hora de arranque que cada auxiliar dijo tener, por pid (ver `watch_pid`).
_STARTED = {}


def wait_for_pid(path, timeout=10.0):
    """Pid escrito por un auxiliar con `report_pid`; falla si no aparece.

    El archivo trae siempre «pid hora-de-arranque»; la hora se recuerda para
    que `watch_pid` compruebe que el pid sigue siendo del auxiliar.
    """
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with open(path, encoding="utf-8") as handle:
                pid, started = handle.read().split()
            pid = int(pid)
        except (OSError, ValueError):
            time.sleep(0.02)
            continue
        _STARTED[pid] = started
        return pid
    raise AssertionError("el proceso auxiliar no ha informado de su pid: %s" % path)


def _stat_fields(pid):
    """Campos de /proc/<pid>/stat desde el tercero (estado), o None si no existe."""
    try:
        with open("/proc/%d/stat" % pid, "rb") as handle:
            data = handle.read()
    except OSError:
        return None
    return data.rsplit(b")", 1)[1].split()


def process_alive(pid):
    """El proceso existe y no es un zombi pendiente de recoger."""
    fields = _stat_fields(pid)
    return fields is not None and fields[0] != b"Z"


def wait_until_gone(pid, timeout=10.0):
    deadline = time.monotonic() + timeout
    while process_alive(pid) and time.monotonic() < deadline:
        time.sleep(0.02)
    return not process_alive(pid)


def kill_group(process):
    """Limpieza de pruebas: SIGKILL al grupo de un `Popen` lanzado con setsid.

    La señal sale antes de recoger al líder y solo si nadie lo ha recogido
    (`relay.signal_group`): mientras no se recoge, su número de grupo sigue
    reservado aunque ya haya terminado, y los nietos que queden en el grupo
    reciben la señal; una vez recogido, ese número puede ser el de un grupo
    ajeno. No llama a `poll()`: recoger es cosa del `wait` que cada prueba
    registra ANTES (la limpieza se ejecuta en orden inverso, así que corre
    DESPUÉS).
    """
    relay.signal_group(process, signal.SIGKILL)


def spawn_tree(case, directory, mode):
    """Hijo propio de la prueba, en su grupo de procesos, con un nieto.

    `mode`: «wait» (espera), «ignore» (ignora SIGTERM) o «exit» (termina
    dejando vivo al nieto). Devuelve (Popen, (pid del hijo, pid del nieto)) y
    deja registrada la limpieza en `case`.
    """
    child_file = os.path.join(directory, "child.pid")
    grand_file = os.path.join(directory, "grand.pid")
    child = subprocess.Popen(  # noqa: S603 - argv fijo con el intérprete de la prueba, sin shell
        [sys.executable, "-I", "-B", "-c", HELPER_TREE, child_file, HELPER_SLEEPER, grand_file, mode],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    case.addCleanup(child.wait)
    case.addCleanup(kill_group, child)
    pids = (wait_for_pid(child_file), wait_for_pid(grand_file))
    for pid in pids:
        watch_pid(case, pid)
    return child, pids


def watch_pid(case, pid):
    """Registra en `case` la limpieza que mata a un auxiliar que NO es hijo nuestro.

    Se abre un pidfd nada más leer el pid del archivo que escribió el propio
    auxiliar: el pidfd sigue señalando a ese proceso aunque su número se
    reutilice después, así que la limpieza nunca alcanza a un proceso ajeno
    del usuario (un `os.kill(pid)` suelto sí podría). Entre leer el archivo y
    abrir el pidfd el número podría haberse reutilizado, así que después se
    comprueba que el proceso vivo con ese pid tiene la hora de arranque que
    el auxiliar escribió (`wait_for_pid`); si no coincide, no se registra
    nada. Sin pidfd no se mata nada por número: el auxiliar acaba solo al
    pasar HELPER_LIFETIME.
    """
    try:
        fd = os.pidfd_open(pid)
    except (AttributeError, OSError):
        return
    fields = _stat_fields(pid)
    if fields is None or fields[19].decode() != _STARTED[pid]:
        os.close(fd)
        return
    case.addCleanup(_kill_pidfd, fd)


def _kill_pidfd(fd):
    try:
        signal.pidfd_send_signal(fd, signal.SIGKILL)
    except (AttributeError, OSError):
        pass  # ya terminó (ESRCH) o no hay pidfd_send_signal
    finally:
        os.close(fd)


class IsolatedCase(unittest.TestCase):
    """HOME y directorios XDG en una carpeta temporal corta (sockets AF_UNIX)."""

    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="rgbt")
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        saved = {key: os.environ.get(key) for key in ENV_KEYS}
        self.addCleanup(self._restore, saved)
        self.home = os.path.join(self.root, "h")
        os.mkdir(self.home, 0o700)
        os.environ["HOME"] = self.home
        os.environ["XDG_CONFIG_HOME"] = os.path.join(self.home, "c")
        os.environ["XDG_STATE_HOME"] = os.path.join(self.home, "s")
        self.runtime = os.path.join(self.root, "r")
        os.mkdir(self.runtime, 0o700)
        os.environ["XDG_RUNTIME_DIR"] = self.runtime

    @staticmethod
    def _restore(saved):
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


@contextlib.contextmanager
def closed_port():
    """Puerto de 127.0.0.1 en el que seguro nadie escucha, sin carreras.

    El socket queda enlazado pero sin `listen()`: Linux rechaza las conexiones
    (ECONNREFUSED) y, mientras dure el bloque, el puerto no puede reutilizarlo
    ningún otro proceso ni otra prueba.
    """
    holder = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        holder.bind(("127.0.0.1", 0))
        yield holder.getsockname()[1]
    finally:
        holder.close()


def add_usb(sys_root, node, vendor, product, serial=None, bus="1-1", interface="0"):
    """Crea un nodo hidraw falso: class/hidraw/<node>/device -> interfaz USB."""
    usb_dir = os.path.join(sys_root, "devices", "pci0", "usb1", bus)
    os.makedirs(usb_dir, exist_ok=True)
    for name, value in (("idVendor", vendor), ("idProduct", product), ("serial", serial)):
        if value is not None:
            with open(os.path.join(usb_dir, name), "w", encoding="utf-8") as handle:
                handle.write(value + "\n")
    face = os.path.join(usb_dir, "%s:1.%s" % (bus, interface))
    os.makedirs(face, exist_ok=True)
    entry = os.path.join(sys_root, "class", "hidraw", node)
    os.makedirs(entry, exist_ok=True)
    link = os.path.join(entry, "device")
    if not os.path.lexists(link):
        os.symlink(face, link)


def make_mode(name, flags, **values):
    mode = Mode()
    mode.name = name
    mode.flags = flags
    mode.speed_min, mode.speed_max = values.get("speed_range", (0, 0))
    mode.brightness_min, mode.brightness_max = values.get("brightness_range", (0, 0))
    mode.colors_min, mode.colors_max = values.get("colors_range", (0, 0))
    mode.speed = values.get("speed", mode.speed_min)
    mode.brightness = values.get("brightness", mode.brightness_max)
    mode.color_mode = values.get("color_mode", 0)
    mode.colors = list(values.get("colors", []))
    return mode


def make_controller(
    name="Teclado de prueba",
    serial="S-1",
    location="HID: /dev/hidraw3",
    version=3,
    leds=3,
    only_direct=False,
):
    controller = Controller()
    controller.protocol = version
    controller.name = name
    controller.vendor = "Prueba"
    controller.description = "Dispositivo simulado"
    controller.serial = serial
    controller.location = location
    direct = make_mode("Direct", sdk.FLAG_PER_LED, color_mode=1)
    controller.modes = [direct]
    if not only_direct:
        controller.modes += [
            make_mode(
                "Static",
                sdk.FLAG_PER_LED | sdk.FLAG_BRIGHTNESS,
                brightness_range=(0, 100),
                brightness=100,
                color_mode=1,
            ),
            make_mode(
                "Breathing",
                sdk.FLAG_MODE_COLOR | sdk.FLAG_SPEED | sdk.FLAG_RANDOM,
                speed_range=(1, 5),
                speed=3,
                colors_range=(1, 2),
                color_mode=2,
                colors=[0x0000FF],
            ),
            make_mode("Rainbow", sdk.FLAG_SPEED, speed_range=(0, 10), speed=5),
        ]
    controller.active = 0
    controller.colors = [0x000000] * leds
    return controller


def encode_controller(controller, version):
    body = word(0) + word(0) + text(controller.name)  # longitud, tipo, nombre
    if version >= 1:
        body += text(controller.vendor)
    body += text(controller.description) + text("1.0") + text(controller.serial)
    body += text(controller.location)
    body += half(len(controller.modes)) + word(controller.active)
    for mode in controller.modes:
        body += mode.encode(version)
    body += half(0)  # zonas
    body += half(len(controller.colors))
    for index in range(len(controller.colors)):
        body += text("LED %d" % index)
        if version < 6:
            body += word(0)
    body += half(len(controller.colors))
    for color in controller.colors:
        body += word(color)
    if version >= 5:
        body += half(0) + word(0)
    if version >= 6:
        raw = b"\0"
        body += text("") + word(len(raw)) + raw
    return word(len(body)) + body[4:]


class FakeOpenRGB:
    """Servidor SDK mínimo en 127.0.0.1 con un puerto efímero."""

    def __init__(self, controllers, version=3):
        self.controllers = controllers
        self.version = version
        self.fail_acks = False
        self.ignore_writes = False
        self.list_changed = False
        self.writes = []
        self.received = bytearray()  # todo lo que han enviado los clientes
        self.listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.listener.bind(("127.0.0.1", 0))
        self.listener.listen(8)
        self.port = self.listener.getsockname()[1]
        self._stop = threading.Event()
        self._connections = []
        self._thread = threading.Thread(target=self._accept, daemon=True)

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, *_):
        self._stop.set()
        # En Linux, close() no despierta un accept() bloqueado y el puerto
        # seguiría aceptando conexiones: shutdown() sí lo cierra de verdad.
        try:
            self.listener.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self.listener.close()
        self._thread.join(2)
        for connection in list(self._connections):
            try:
                connection.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            connection.close()

    def _accept(self):
        while not self._stop.is_set():
            try:
                connection, _ = self.listener.accept()
            except OSError:
                return
            self._connections.append(connection)
            threading.Thread(target=self._serve, args=(connection,), daemon=True).start()

    def _recv(self, connection, count):
        data = b""
        while len(data) < count:
            chunk = connection.recv(count - len(data))
            if not chunk:
                raise EOFError
            self.received += chunk
            data += chunk
        return data

    @staticmethod
    def _reply(connection, device, command, payload=b""):
        connection.sendall(b"ORGB" + struct.pack("<III", device, command, len(payload)) + payload)

    def _serve(self, connection):
        negotiated = 0
        try:
            with connection:
                while True:
                    header = self._recv(connection, 16)
                    device, command, length = struct.unpack("<III", header[4:])
                    payload = self._recv(connection, length) if length else b""
                    if command == sdk.CMD_PROTOCOL:
                        asked = struct.unpack("<I", payload)[0]
                        negotiated = min(self.version, asked)
                        self._reply(connection, 0, command, word(negotiated))
                    elif command == sdk.CMD_REQUEST_COUNT:
                        if self.list_changed:
                            self._reply(connection, 0, sdk.CMD_LIST_CHANGED)
                        body = word(len(self.controllers))
                        if negotiated >= 6:
                            body += b"".join(word(i) for i in range(len(self.controllers)))
                        self._reply(connection, 0, command, body)
                    elif command == sdk.CMD_REQUEST_DATA:
                        data = encode_controller(self.controllers[device], negotiated)
                        self._reply(connection, device, command, data)
                    elif command in (sdk.CMD_UPDATE_MODE, sdk.CMD_UPDATE_LEDS):
                        self.writes.append((device, command, payload))
                        if not self.ignore_writes:
                            self._apply(device, command, payload, negotiated)
                        if negotiated >= 6:
                            status = 1 if self.fail_acks else 0
                            self._reply(connection, device, sdk.CMD_ACK, struct.pack("<II", command, status))
        except (EOFError, OSError):
            return

    def _apply(self, device, command, payload, version):
        controller = self.controllers[device]
        if command == sdk.CMD_UPDATE_MODE:
            index = struct.unpack_from("<I", payload, 4)[0]
            mode = Mode.decode(Reader(payload[8:]), version)
            controller.modes[index] = mode
            controller.active = index
        else:
            reader = Reader(payload)
            reader.u32()
            count = reader.u16()
            controller.colors = [reader.u32() for _ in range(count)]
