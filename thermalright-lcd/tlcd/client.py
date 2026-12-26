# SPDX-License-Identifier: GPL-3.0-or-later
"""Cliente del socket local del motor (una línea JSON por petición)."""

import json
import socket

from . import paths
from .i18n import language, tr

TIMEOUT = 20.0
LIMIT = 1_000_000


def failure(message):
    return {"ok": False, "message": message}


def request(command, args=(), *, path=None, timeout=TIMEOUT):
    """Envía una orden al motor y devuelve su respuesta como diccionario.

    Nunca lanza: los errores vuelven como {"ok": False, "message": ...}.
    """
    target = str(path or paths.socket_path())
    # El motor corre en un servicio aparte con su propio entorno: se le dice el idioma de
    # esta petición (el de swayshell, que TrRunner pasa en LC_ALL) para que responda en él.
    payload = json.dumps({"command": str(command), "args": [str(a) for a in args], "lang": language()},
                         ensure_ascii=False)
    connection = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        connection.settimeout(timeout)
        try:
            connection.connect(target)
        except OSError:
            return failure(tr("El motor está detenido. Pulsa «Activar servicio» en el panel o ejecuta: "
                              "systemctl --user start swayshell-thermalright-lcd"))
        try:
            connection.sendall(payload.encode("utf-8") + b"\n")
            received = bytearray()
            while b"\n" not in received:
                chunk = connection.recv(65536)
                if not chunk:
                    break
                received += chunk
                if len(received) > LIMIT:
                    return failure(tr("Respuesta demasiado grande."))
        except socket.timeout:
            return failure(tr("El motor no respondió"))
        except OSError:
            return failure(tr("El motor cerró la conexión sin responder."))
    finally:
        connection.close()
    line = bytes(received).split(b"\n", 1)[0]
    if not line:
        return failure(tr("El motor cerró la conexión sin responder."))
    try:
        data = json.loads(line.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return failure(tr("JSON no válido"))
    return data if isinstance(data, dict) else failure(tr("JSON no válido"))
