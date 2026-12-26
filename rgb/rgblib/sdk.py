# SPDX-License-Identifier: GPL-3.0-or-later
"""Cliente mínimo y estricto del SDK de OpenRGB (solo 127.0.0.1).

Decodifica los controladores con límites de tamaño y rechaza cualquier dato
sobrante o mal formado. No incluye la orden de guardar en el dispositivo.
"""

import socket
import struct
import time

from .common import HOST, PORT, RgbError, display_text

MAGIC = b"ORGB"
MAX_PAYLOAD = 1024 * 1024
MAX_PROTOCOL = 6

CMD_REQUEST_COUNT = 0
CMD_REQUEST_DATA = 1
CMD_ACK = 10
CMD_PROTOCOL = 40
CMD_INFO = 51
CMD_LIST_CHANGED = 100
CMD_UPDATE_LEDS = 1050
CMD_SIGNAL_UPDATE = 1150
CMD_UPDATE_MODE = 1101

FLAG_SPEED = 1
FLAG_BRIGHTNESS = 16
FLAG_PER_LED = 32
FLAG_MODE_COLOR = 64
FLAG_RANDOM = 128


def protocol_error():
    return RgbError("protocol")


class Reader:
    """Lectura con límites; cualquier exceso invalida todo el mensaje."""

    def __init__(self, data):
        self.data = bytes(data)
        self.offset = 0

    def skip(self, count):
        if count < 0 or count > len(self.data) - self.offset:
            raise protocol_error()
        self.offset += count
        return self.offset - count

    def u16(self):
        start = self.skip(2)
        return struct.unpack_from("<H", self.data, start)[0]

    def u32(self):
        start = self.skip(4)
        return struct.unpack_from("<I", self.data, start)[0]

    def string(self, wide=False):
        length = self.u32() if wide else self.u16()
        if length == 0 or length > 4096:
            raise protocol_error()
        start = self.skip(length)
        raw = self.data[start : start + length]
        if raw[-1] != 0 or raw.find(b"\0") != length - 1:
            raise protocol_error()
        try:
            return raw[:-1].decode("utf-8")
        except UnicodeDecodeError:
            raise protocol_error()

    def done(self):
        return self.offset == len(self.data)


def word(value):
    return struct.pack("<I", value)


def half(value):
    return struct.pack("<H", value)


def text(value):
    raw = value.encode("utf-8") + b"\0"
    return half(len(raw)) + raw


def matrix(reader):
    size = reader.u16()
    if not size:
        return
    height, width = reader.u32(), reader.u32()
    if height * width > 4096 or size != 8 + height * width * 4:
        raise protocol_error()
    reader.skip(height * width * 4)


class Mode:
    def __init__(self):
        self.name = ""
        self.value = 0
        self.flags = 0
        self.speed_min = self.speed_max = 0
        self.brightness_min = self.brightness_max = 0
        self.colors_min = self.colors_max = 0
        self.speed = 0
        self.brightness = 0
        self.direction = 0
        self.color_mode = 0
        self.colors = []
        self._label = ""

    def copy(self):
        other = Mode()
        other.__dict__.update(self.__dict__)
        other.colors = list(self.colors)
        return other

    @property
    def base(self):
        """Nombre saneado (texto de terceros) antes de hacerlo único; "?" si queda vacío."""
        return display_text(self.name) or "?"

    @property
    def genuine(self):
        """True si el saneado no cambió el nombre (salvo espacios en los extremos)."""
        return self.name.strip() == self.base

    @property
    def label(self):
        """Nombre que se muestra y con el que se elige el modo.

        Es único dentro de su controlador (`assign_labels`): dos nombres que el
        saneado vuelve iguales no se confunden al elegir ni al mostrar.
        """
        return self._label or self.base

    @property
    def is_direct(self):
        """El modo "Direct" (o uno cuyo nombre saneado lo parece): no se ofrece."""
        return self.base == "Direct"

    @property
    def single_color(self):
        return bool(self.flags & (FLAG_PER_LED | FLAG_MODE_COLOR))

    @classmethod
    def decode(cls, reader, version):
        mode = cls()
        mode.name = reader.string()
        if version < 6:
            mode.value = reader.u32()
        mode.flags = reader.u32()
        mode.speed_min, mode.speed_max = reader.u32(), reader.u32()
        if version >= 3:
            mode.brightness_min, mode.brightness_max = reader.u32(), reader.u32()
        mode.colors_min, mode.colors_max = reader.u32(), reader.u32()
        mode.speed = reader.u32()
        if version >= 3:
            mode.brightness = reader.u32()
        mode.direction = reader.u32()
        mode.color_mode = reader.u32()
        count = reader.u16()
        if (
            count > 4096
            or mode.colors_min > mode.colors_max
            or mode.colors_max > 4096
            or mode.color_mode > 3
        ):
            raise protocol_error()
        mode.colors = [reader.u32() for _ in range(count)]
        return mode

    def encode(self, version):
        out = text(self.name)
        if version < 6:
            out += word(self.value)
        out += word(self.flags) + word(self.speed_min) + word(self.speed_max)
        if version >= 3:
            out += word(self.brightness_min) + word(self.brightness_max)
        out += word(self.colors_min) + word(self.colors_max) + word(self.speed)
        if version >= 3:
            out += word(self.brightness)
        out += word(self.direction) + word(self.color_mode)
        out += half(len(self.colors))
        for color in self.colors:
            out += word(color)
        return out

    def describe(self):
        return {
            "name": self.label,
            "speed": bool(self.flags & FLAG_SPEED),
            "brightness": bool(self.flags & FLAG_BRIGHTNESS),
            "color": "single" if self.single_color else "none",
            "random": bool(self.flags & FLAG_RANDOM),
        }


def assign_labels(modes, limit=80):
    """Da a cada modo una etiqueta única sin tocar su nombre bruto.

    Un nombre sin alterar por el saneado conserva su texto; los demás toman el
    nombre saneado si está libre y, si no, ese nombre con " (n)" (n desde 2),
    acortado para no pasar de `limit` caracteres.
    """
    taken = set()
    for mode in modes:
        mode._label = ""
        if mode.genuine and mode.base not in taken:
            mode._label = mode.base
            taken.add(mode.base)
    for mode in modes:
        if mode._label:
            continue
        label = mode.base
        number = 1
        while label in taken:
            number += 1
            suffix = " (%d)" % number
            label = mode.base[: limit - len(suffix)].rstrip() + suffix
        mode._label = label
        taken.add(label)


def _zone(reader, version):
    reader.string()
    for _ in range(3):
        reader.u32()
    if reader.u32() > 4096:
        raise protocol_error()
    matrix(reader)
    segments = reader.u16() if version >= 4 else 0
    if segments > 4096:
        raise protocol_error()
    for _ in range(segments):
        reader.string()
        reader.skip(12)
        if version >= 6:
            matrix(reader)
            reader.u32()
    if version >= 5:
        reader.u32()
    if version >= 6:
        active = reader.u32()
        count = reader.u16()
        if count > 256 or (count and active >= count):
            raise protocol_error()
        for _ in range(count):
            Mode.decode(reader, version)
        reader.string()


class Controller:
    def __init__(self):
        self.index = 0
        self.protocol = 0
        self.name = ""
        self.vendor = ""
        self.description = ""
        self.serial = ""
        self.location = ""
        self.active = 0
        self.modes = []
        self.colors = []

    @classmethod
    def decode(cls, payload, version):
        if version > MAX_PROTOCOL or len(payload) > MAX_PAYLOAD:
            raise protocol_error()
        reader = Reader(payload)
        if reader.u32() != len(payload):
            raise protocol_error()
        out = cls()
        out.protocol = version
        reader.u32()
        out.name = reader.string()
        out.vendor = reader.string() if version >= 1 else ""
        out.description = reader.string()
        reader.string()
        out.serial = reader.string()
        out.location = reader.string()
        modes = reader.u16()
        out.active = reader.u32()
        if modes > 256 or (modes and out.active >= modes):
            raise protocol_error()
        out.modes = [Mode.decode(reader, version) for _ in range(modes)]
        assign_labels(out.modes)
        zones = reader.u16()
        if zones > 256:
            raise protocol_error()
        for _ in range(zones):
            _zone(reader, version)
        leds = reader.u16()
        if leds > 4096:
            raise protocol_error()
        for _ in range(leds):
            reader.string()
            if version < 6:
                reader.u32()
        if reader.u16() != leds:
            raise protocol_error()
        out.colors = [reader.u32() for _ in range(leds)]
        if version >= 5:
            names = reader.u16()
            if names > leds:
                raise protocol_error()
            for _ in range(names):
                reader.string()
            reader.u32()
        if version >= 6:
            reader.string()
            reader.string(wide=True)
        if not reader.done():
            raise protocol_error()
        return out

    def metadata(self):
        return [self.name, self.vendor, self.description, self.serial, self.location]

    def static_mode(self):
        """Índice del modo «Static» auténtico y usable, o -1.

        Solo vale un nombre que el saneado no alteró: un «Sta<invisible>tic» no
        es «Static», vaya antes o después del auténtico, y sin el auténtico el
        aparato no se escribe.
        """
        for index, mode in enumerate(self.modes):
            if (
                not mode.genuine
                or mode.base != "Static"
                or not mode.flags & (FLAG_PER_LED | FLAG_MODE_COLOR)
            ):
                continue
            if mode.flags & FLAG_PER_LED:
                if self.colors:
                    return index
            elif mode.colors_max >= max(1, mode.colors_min):
                return index
        return -1


class Client:
    """Conexión de una sola petición a la vez; síncrona y con plazo."""

    def __init__(self, endpoint=PORT, host=HOST, timeout=8.0):
        """`endpoint` es la ruta de un socket Unix (producción) o un puerto en 127.0.0.1."""
        if host != "127.0.0.1":
            raise RgbError("bad_request")
        self.timeout = timeout
        self.version = 0
        self.acks = []
        self.list_changed = False
        try:
            if isinstance(endpoint, str):
                self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                try:
                    self.sock.settimeout(timeout)
                    self.sock.connect(endpoint)
                except BaseException:
                    self.sock.close()
                    raise
            else:
                self.sock = socket.create_connection((host, endpoint), timeout=timeout)
        except OSError:
            raise RgbError("server_stopped")
        self.sock.settimeout(timeout)

    def close(self):
        try:
            self.sock.close()
        except OSError:
            pass

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def send(self, device, command, payload=b""):
        if len(payload) > MAX_PAYLOAD:
            raise protocol_error()
        data = MAGIC + struct.pack("<III", device, command, len(payload)) + payload
        try:
            self.sock.sendall(data)
        except OSError:
            raise RgbError("server_stopped")

    def _read(self, count, deadline):
        buffer = bytearray()
        while len(buffer) < count:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise RgbError("timeout")
            self.sock.settimeout(remaining)
            try:
                chunk = self.sock.recv(count - len(buffer))
            except socket.timeout:
                raise RgbError("timeout")
            except OSError:
                raise RgbError("server_stopped")
            if not chunk:
                raise RgbError("server_stopped")
            buffer += chunk
        return bytes(buffer)

    def packet(self, deadline):
        header = self._read(16, deadline)
        if header[:4] != MAGIC:
            raise protocol_error()
        device, command, length = struct.unpack("<III", header[4:])
        if length > MAX_PAYLOAD:
            raise protocol_error()
        return device, command, self._read(length, deadline) if length else b""

    def _absorb(self, device, command, payload):
        """Procesa paquetes no solicitados; devuelve True si lo consumió."""
        if command in (CMD_INFO, CMD_SIGNAL_UPDATE):
            return True
        if command == CMD_ACK:
            if len(payload) == 8:
                acked, status = struct.unpack("<II", payload)
                self.acks.append((device, acked, status))
            return True
        if command == CMD_LIST_CHANGED and device == 0 and not payload:
            self.list_changed = True
            return True
        return False

    def request(self, device, command, payload, expect_device, expect_command):
        deadline = time.monotonic() + self.timeout
        self.send(device, command, payload)
        while True:
            got_device, got_command, body = self.packet(deadline)
            if self._absorb(got_device, got_command, body):
                if self.list_changed:
                    raise RgbError("list_changed")
                continue
            if got_device == expect_device and got_command == expect_command:
                return body
            raise protocol_error()

    def handshake(self):
        body = self.request(0, CMD_PROTOCOL, word(MAX_PROTOCOL), 0, CMD_PROTOCOL)
        if len(body) != 4:
            raise protocol_error()
        self.version = min(MAX_PROTOCOL, struct.unpack("<I", body)[0])
        return self.version

    def controller_ids(self):
        body = self.request(0, CMD_REQUEST_COUNT, b"", 0, CMD_REQUEST_COUNT)
        if len(body) < 4:
            raise protocol_error()
        count = struct.unpack_from("<I", body)[0]
        if count > 128 or len(body) != 4 + (count * 4 if self.version >= 6 else 0):
            raise protocol_error()
        if self.version >= 6:
            ids = list(struct.unpack_from("<%dI" % count, body, 4))
        else:
            ids = list(range(count))
        if len(set(ids)) != len(ids):
            raise protocol_error()
        return ids

    def read_controller(self, index):
        payload = b"" if self.version >= 6 else word(self.version)
        body = self.request(index, CMD_REQUEST_DATA, payload, index, CMD_REQUEST_DATA)
        controller = Controller.decode(body, self.version)
        controller.index = index
        return controller

    def read_all(self):
        return [self.read_controller(index) for index in self.controller_ids()]

    def collect_acks(self, expected):
        """Espera las confirmaciones (solo protocolo 6). Devuelve True si todas ok."""
        if self.version < 6:
            return True
        deadline = time.monotonic() + self.timeout
        pending = list(expected)
        failed = False
        while pending:
            for ack in list(self.acks):
                key = (ack[0], ack[1])
                if key in pending:
                    pending.remove(key)
                    failed = failed or ack[2] != 0
                self.acks.remove(ack)
            if not pending:
                break
            device, command, body = self.packet(deadline)
            if not self._absorb(device, command, body):
                raise protocol_error()
        return not failed
