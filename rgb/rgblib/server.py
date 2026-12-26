# SPDX-License-Identifier: GPL-3.0-or-later
"""Supervisor del servidor OpenRGB dentro de un entorno aislado (bubblewrap).

El panel lanza `serve` al abrirse; el supervisor arranca OpenRGB en un espacio
de red propio de la caja (su 127.0.0.1 no lo alcanza ningún otro usuario del
equipo) y solo lo expone por un socket Unix privado del usuario. Atiende las
órdenes `touch`/`stop` por otro socket de control privado y se detiene solo
tras un periodo sin actividad o al cerrarse el panel.
"""

import ctypes
import fcntl
import json
import os
import selectors
import signal
import socket
import struct
import subprocess
import sys
import time

from . import relay, usb
from .common import (
    HOST,
    PORT,
    SOCKET_NAME,
    RgbError,
    enabled_identities,
    runtime_dir,
    sdk_dir,
    sdk_socket,
    secure_directory,
    state_dir,
)

BWRAP = "/usr/bin/bwrap"
OPENRGB = "/usr/bin/openrgb"
PYTHON = "/usr/bin/python3"
RELAY = os.path.join(os.path.dirname(os.path.abspath(__file__)), "relay.py")
# Punto de montaje del tmpfs de la caja (no es una carpeta temporal del equipo).
SANDBOX_TMP = "/tmp"  # noqa: S108 - ruta dentro de la caja de arena
IDLE_SECONDS = 120
START_SECONDS = 15
STOP_SECONDS = 3
# Plazos del bucle del supervisor que pueden retrasar una parada ya pedida:
# esperar a que el hijo termine tras cerrarse su stderr, y atender una
# conexión de control lenta (`recv` con plazo).
CHILD_EXIT_SECONDS = 1.0
ANSWER_SECONDS = 1.0
# Peor caso de una parada: lo anterior más SIGTERM, plazo y SIGKILL al
# guardián (`_terminate`). Un `serve` lanzado justo después de pedir la parada,
# al reabrir el panel, espera por el cerrojo más que eso (siempre con holgura).
WORST_STOP_SECONDS = CHILD_EXIT_SECONDS + ANSWER_SECONDS + STOP_SECONDS + relay.GUARD_MARGIN
LOCK_WAIT_SECONDS = WORST_STOP_SECONDS + 2.0
MAX_CONTROL_BYTES = 256

_PR_SET_NO_NEW_PRIVS = 38
try:
    _PRCTL = ctypes.CDLL(None, use_errno=True).prctl
except (OSError, AttributeError):
    _PRCTL = None


def sandbox_command(
    nodes,
    config,
    sockets,
    port=PORT,
    bwrap=BWRAP,
    openrgb=OPENRGB,
    python=PYTHON,
    relay=RELAY,
):
    """Orden completa: solo los nodos hidraw permitidos entran en el entorno.

    La caja tiene su propio espacio de red (sin `--share-net`): OpenRGB escucha
    en el 127.0.0.1 de la caja, inalcanzable desde el equipo, y el relé
    (`relay.py`) lo publica solo por un socket Unix dentro de `sockets`, una
    carpeta 0700 del usuario.
    """
    args = [bwrap, "--unshare-all", "--die-with-parent", "--new-session"]
    for path in ("/usr", "/etc", "/sys", "/run/udev"):
        args += ["--ro-bind", path, path]
    for name in ("lib", "lib64", "bin", "sbin"):
        args += ["--symlink", "usr/" + name, "/" + name]
    args += ["--proc", "/proc", "--dev", "/dev"]
    for node in nodes:
        args += ["--dev-bind", node, node]
    args += [
        "--tmpfs",
        SANDBOX_TMP,
        "--ro-bind",
        relay,
        relay,
        "--bind",
        config,
        config,
        "--bind",
        sockets,
        sockets,
        "--setenv",
        "QT_QPA_PLATFORM",
        "offscreen",
        "--setenv",
        "HOME",
        config,
        python,
        "-I",
        "-B",
        relay,
        os.path.join(sockets, SOCKET_NAME),
        str(port),
        "--",
        openrgb,
        "--server",
        "--server-host",
        HOST,
        "--server-port",
        str(port),
        "--noautoconnect",
        "--config",
        config,
        "--loglevel",
        "warning",
    ]
    return args


def allowed_nodes(devices, enabled):
    """Nodos hidraw de los aparatos habilitados y localizados sin ambigüedad."""
    nodes = []
    for device in devices:
        if device["identity"] in enabled and device["unique"]:
            nodes.extend(device["nodes"])
    return sorted(set(nodes))


def prepare_command(port=PORT, sys_root="/sys", dev_root="/dev"):
    for program in (BWRAP, OPENRGB, relay.SETPRIV):
        if not os.access(program, os.X_OK):
            raise RgbError("missing_requirements")
    enabled = enabled_identities()
    nodes = allowed_nodes(usb.scan(sys_root, dev_root), enabled)
    if not nodes:
        raise RgbError("no_devices")
    config = secure_directory(os.path.join(state_dir(), "openrgb"))
    sockets = secure_directory(sdk_dir())
    return sandbox_command(nodes, config, sockets, port)


def _harden():
    """Pide `no_new_privs` (sin privilegios nuevos) para este proceso y sus descendientes.

    Es un intento: si no hay `prctl` en la biblioteca de C no hace nada, y el
    resultado de la llamada no se comprueba.

    La muerte del padre no se trata aquí: el panel lanza el supervisor con
    `setpriv --pdeathsig TERM`, que activa PDEATHSIG antes del exec del
    intérprete y se conserva en él. Ver el alcance en el README.
    """
    if _PRCTL is not None:
        _PRCTL(_PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0)


def endpoint_open(path, timeout=0.3):
    """Algo acepta conexiones en el socket Unix del servidor del SDK."""
    probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        probe.settimeout(timeout)
        probe.connect(path)
        return True
    except OSError:
        return False
    finally:
        probe.close()


def socket_identity(path):
    """(dispositivo, inodo) del socket Unix en `path`, o None si no hay uno ahí."""
    return relay.socket_identity(path)


def control_path():
    return os.path.join(runtime_dir(), "control.sock")


def _woken(wake_read):
    """Ha llegado una señal (hay bytes en la tubería de `set_wakeup_fd`)."""
    try:
        return bool(os.read(wake_read, 4096))
    except BlockingIOError:
        return False


def _lock(directory, wake_read=None, wait=0.0):
    """Cerrojo exclusivo del supervisor; `busy` si no se consigue en `wait` segundos.

    Un supervisor que está parando conserva el cerrojo hasta que acaba de parar
    a su hijo (hasta `LOCK_WAIT_SECONDS`): quien se lance justo después, por
    ejemplo al reabrir el panel, espera ese tiempo en lugar de fallar. Si llega
    una señal mientras espera, devuelve None.
    """
    fd = os.open(
        os.path.join(directory, "lock"),
        os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC,
        0o600,
    )
    deadline = time.monotonic() + wait
    while True:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return fd
        except OSError:
            pass
        if time.monotonic() >= deadline:
            os.close(fd)
            raise RgbError("busy")
        if wake_read is not None and _woken(wake_read):
            os.close(fd)
            return None
        time.sleep(0.05)


def _terminate(child, guarded=False):
    """Para al hijo: SIGTERM a su grupo y, pasado el plazo, SIGKILL a ese grupo.

    Solo alcanza al grupo de `child`; el alcance completo (qué ocurre con los
    descendientes que salgan de ese grupo) está en `relay.spawn_guarded`. Las
    señales se envían antes de recoger al hijo (ver `relay.signal_group`).

    Con `guarded`, el hijo es el guardián de `relay.spawn_guarded`, que para a
    su propio hijo (en otro grupo) y necesita más margen antes del SIGKILL. Si
    el guardián no termina en ese margen, el SIGKILL final lo mata sin que
    pueda limpiar: a su hijo lo mata entonces `setpriv --pdeathsig KILL`, pero
    no a los descendientes de este.
    """
    relay.stop_group(child, STOP_SECONDS + (relay.GUARD_MARGIN if guarded else 0))


def _ignore_signal(*_):
    """Manejador vacío: la señal solo despierta al selector por la tubería."""


def _wait_for_endpoint(endpoint, child, deadline, wake_read):
    """Espera a que el hijo publique el socket; False si llega una señal antes."""
    while not endpoint_open(endpoint):
        if relay.exit_status(child) is not None or time.monotonic() > deadline:
            raise RgbError("server_failed")
        if _woken(wake_read):
            return False
        time.sleep(0.1)
    return True


def _answer(connection, endpoint, uid=None):
    """Atiende una orden del socket de control; devuelve 'stop' o 'touch'.

    Solo se obedece a procesos del mismo uid (SO_PEERCRED); a cualquier otro
    se le cierra la conexión sin responder. `ANSWER_SECONDS` es el plazo total de
    toda la conversación, no de cada `recv`: un cliente que manda un byte cada
    poco no puede alargarla (si se agota, lanza `TimeoutError`, un `OSError`).
    """
    uid = os.getuid() if uid is None else uid
    deadline = time.monotonic() + ANSWER_SECONDS
    credentials = connection.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
    if struct.unpack("3i", credentials)[1] != uid:
        return None
    data = b""
    while b"\n" not in data and len(data) < MAX_CONTROL_BYTES:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("control_timeout")
        connection.settimeout(remaining)
        chunk = connection.recv(MAX_CONTROL_BYTES - len(data))
        if not chunk:
            break
        data += chunk
    try:
        request = json.loads(data.decode("utf-8"))
        operation = request["op"]
    except (ValueError, KeyError, TypeError):
        return None
    if operation not in ("touch", "stop"):
        return None
    connection.settimeout(max(deadline - time.monotonic(), 0.001))
    connection.sendall(json.dumps({"ok": True, "endpoint": endpoint}).encode() + b"\n")
    return operation


def serve(
    port=PORT,
    idle=IDLE_SECONDS,
    command=None,
    out=None,
    harden=True,
    signals=True,
    start_seconds=START_SECONDS,
):
    """Ejecuta el supervisor hasta inactividad, `stop` o señal.

    Razones de parada: `stopped`, `idle`, `signal` y `child_exited`. Las
    señales solo despiertan el bucle: los manejadores se restauran al final,
    tras parar al hijo, así que SIGTERM, SIGINT y SIGHUP no interrumpen esa
    parada (SIGKILL sí). La muerte del proceso que nos lanzó llega como SIGTERM
    (PDEATHSIG, ver `Panel.qml`) salvo en el instante entre el `fork` del panel
    y el `prctl` de `setpriv`; PDEATHSIG se activa con la muerte del hilo que
    lanzó el proceso, no con la del proceso entero.
    """
    out = out or sys.stdout
    wake_read, wake_write = os.pipe()
    os.set_blocking(wake_read, False)
    os.set_blocking(wake_write, False)
    previous = {}
    try:
        if signals:
            signal.set_wakeup_fd(wake_write, warn_on_full_buffer=False)
            for number in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
                previous[number] = signal.signal(number, _ignore_signal)
        if harden:
            _harden()
        reason = _supervise(port, idle, command, out, start_seconds, wake_read)
    finally:
        if signals:
            signal.set_wakeup_fd(-1)
            for number, handler in previous.items():
                signal.signal(number, handler)
        os.close(wake_read)
        os.close(wake_write)
    out.write(json.dumps({"ready": False, "reason": reason}) + "\n")
    out.flush()
    return reason


def _supervise(port, idle, command, out, start_seconds, wake_read):
    """Cuerpo de `serve`: cerrojo, hijo con guardián y bucle de órdenes."""
    directory = secure_directory(runtime_dir())
    lock = _lock(directory, wake_read, LOCK_WAIT_SECONDS)
    if lock is None:
        return "signal"
    listener = child = lifeline = None
    control_id = None
    # Identidad (dispositivo, inodo) del socket del servidor tal como estaba
    # cuando empezó a aceptar conexiones tras el lanzamiento; None si no llegó.
    published = None
    path = os.path.join(directory, "control.sock")
    endpoint = sdk_socket()
    reason = "stopped"
    try:
        secure_directory(sdk_dir())
        if command is None:
            command = prepare_command(port)
        if endpoint_open(endpoint):
            raise RgbError("port_busy")
        if _woken(wake_read):
            return "signal"
        child, lifeline = relay.spawn_guarded(
            command,
            stderr=subprocess.PIPE,
            env={"PATH": "/usr/bin:/usr/sbin", "LANG": "C.UTF-8"},
        )
        deadline = time.monotonic() + start_seconds
        if not _wait_for_endpoint(endpoint, child, deadline, wake_read):
            return "signal"
        published = socket_identity(endpoint)
        # Con el cerrojo en nuestras manos no hay otro supervisor: lo que haya
        # en `control.sock` (carpeta privada 0700) es resto de uno anterior.
        try:
            os.unlink(path)
        except FileNotFoundError:
            pass
        listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        old_mask = os.umask(0o177)
        try:
            listener.bind(path)
        finally:
            os.umask(old_mask)
        control_id = relay.socket_identity(path)
        listener.listen(4)
        listener.setblocking(False)

        selector = selectors.DefaultSelector()
        selector.register(listener, selectors.EVENT_READ, "control")
        selector.register(wake_read, selectors.EVENT_READ, "signal")
        selector.register(child.stderr, selectors.EVENT_READ, "child")
        out.write(json.dumps({"ready": True}) + "\n")
        out.flush()
        expires = time.monotonic() + idle
        try:
            running = True
            while running:
                wait = expires - time.monotonic()
                if wait <= 0:
                    reason = "idle"
                    break
                for key, _ in selector.select(wait):
                    if key.data == "signal":
                        reason = "signal"
                        running = False
                    elif key.data == "child":
                        if not os.read(child.stderr.fileno(), 4096):
                            # Cierre de stderr: normalmente el hijo terminó.
                            selector.unregister(child.stderr)
                            relay.wait_exit(child, CHILD_EXIT_SECONDS)
                        if relay.exit_status(child) is not None:
                            reason = "child_exited"
                            running = False
                    else:
                        try:
                            connection, _ = listener.accept()
                        except OSError:
                            continue
                        with connection:
                            try:
                                operation = _answer(connection, endpoint)
                            except OSError:
                                operation = None
                        if operation == "touch":
                            expires = time.monotonic() + idle
                        elif operation == "stop":
                            reason = "stopped"
                            running = False
                if running and relay.exit_status(child) is not None:
                    reason = "child_exited"
                    running = False
        finally:
            selector.close()
    finally:
        if child is not None:
            try:
                _terminate(child, guarded=True)
            finally:
                os.close(lifeline)
            if child.stderr:
                child.stderr.close()
        if listener is not None:
            listener.close()
            relay.unlink_if_same(path, control_id)
        # Solo se borra el socket que se vio aceptar conexiones tras el
        # lanzamiento (mismo dispositivo e inodo). Un archivo que ya estaba ahí
        # (port_busy, server_failed, señal) o que otro proceso puso después en
        # su lugar no se toca. Alcance: no se puede probar que lo creara el
        # hijo (otro proceso del mismo usuario podría haber publicado ese
        # socket justo entonces) y queda una ventana mínima entre la
        # comprobación y el unlink. El relé, por su parte, nunca borra nada
        # que no sea un socket sin dueño (`relay.claim_socket_path`).
        relay.unlink_if_same(endpoint, published)
        os.close(lock)
    return reason


def control(operation, timeout=2.0):
    """Habla con el supervisor en marcha. Devuelve la ruta del socket del servidor."""
    client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    client.settimeout(timeout)
    try:
        client.connect(control_path())
        client.sendall(json.dumps({"op": operation}).encode() + b"\n")
        data = b""
        while b"\n" not in data and len(data) < MAX_CONTROL_BYTES:
            chunk = client.recv(MAX_CONTROL_BYTES)
            if not chunk:
                break
            data += chunk
        reply = json.loads(data.decode("utf-8"))
    except (OSError, ValueError):
        raise RgbError("server_stopped")
    finally:
        client.close()
    if not isinstance(reply, dict) or reply.get("ok") is not True:
        raise RgbError("server_stopped")
    endpoint = reply.get("endpoint")
    if endpoint != sdk_socket():
        raise RgbError("server_stopped")
    return endpoint
