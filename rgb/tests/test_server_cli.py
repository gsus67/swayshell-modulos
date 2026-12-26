# SPDX-License-Identifier: GPL-3.0-or-later
"""Supervisor del servidor y órdenes de línea de comandos, con procesos simulados."""

import contextlib
import fcntl
import hashlib
import io
import json
import os
import re
import signal
import socket
import struct
import subprocess
import sys
import threading
import time
import unicodedata
import unittest
from unittest import mock

from rgblib import cli, common, server, usb
from rgblib.common import RgbError
from rgblib.sdk import Client

from .support import (
    HELPER_GUARD,
    HELPER_REPORT_PID,
    HELPER_SLEEPER,
    MODULE_DIR,
    RULES,
    FakeOpenRGB,
    IsolatedCase,
    add_usb,
    call_with_deadline,
    make_controller,
    process_alive,
    spawn_tree,
    wait_for_pid,
    wait_until_gone,
    watch_pid,
)


def child_script(condition):
    """Hijo simulado de OpenRGB: publica el socket y vive mientras `condition`.

    argv: socket, [archivo de pid propio, [guion y archivo de pid de un nieto]].

    Con la ruta del socket se porta como el relé real (`relay.claim_socket_path`):
    solo retira un socket Unix huérfano (al que nadie atiende, sin seguir
    enlaces); si hay otra cosa (un archivo, un enlace o un socket vivo) sale
    con error sin tocarla.
    """
    return (
        HELPER_GUARD
        + HELPER_REPORT_PID
        + "import socket, stat, subprocess\n"
        + "try:\n"
        + "    kind = os.lstat(sys.argv[1]).st_mode\n"
        + "except FileNotFoundError:\n"
        + "    kind = None\n"
        + "if kind is not None:\n"
        + "    if not stat.S_ISSOCK(kind):\n"
        + "        sys.exit(1)\n"
        + "    probe = socket.socket(socket.AF_UNIX)\n"
        + "    try:\n"
        + "        probe.connect(sys.argv[1])\n"
        + "    except ConnectionRefusedError:\n"
        + "        os.unlink(sys.argv[1])\n"
        + "    except OSError:\n"
        + "        sys.exit(1)\n"
        + "    else:\n"
        + "        sys.exit(1)\n"
        + "    finally:\n"
        + "        probe.close()\n"
        + "s = socket.socket(socket.AF_UNIX)\n"
        + "s.bind(sys.argv[1])\n"
        + "s.listen(4)\n"
        + "if len(sys.argv) > 4:\n"
        + "    subprocess.Popen([sys.executable, '-I', '-B', '-c', sys.argv[3], sys.argv[4]])\n"
        + "if len(sys.argv) > 2:\n"
        + "    report_pid(sys.argv[2])\n"
        + "while %s:\n" % condition
        + "    time.sleep(0.1)\n"
    )


# Termina si muere el supervisor (o a los 60 s, al sondear): el tope no es duro.
CHILD = child_script("alive()")
# Solo tope de vida: si el supervisor no lo mata, sobrevive (para probar que sí lo mata).
CHILD_UNGUARDED = child_script("within_deadline()")
# Como CHILD_UNGUARDED, pero ignora SIGTERM: solo el SIGKILL final lo para.
CHILD_STUBBORN = "import signal\nsignal.signal(signal.SIGTERM, signal.SIG_IGN)\n" + CHILD_UNGUARDED
# Hijo del relé real: no publica nada (lo hace el relé) y vive mientras viva su padre.
RELAY_CHILD = HELPER_GUARD + "while alive():\n    time.sleep(0.05)\n"

# Dirección «cualquiera» construida por partes: la prueba solo comprueba que
# nunca aparece en la orden de la caja de arena.
ANY_ADDRESS = ".".join(["0"] * 4)


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


class SandboxTest(unittest.TestCase):
    CONFIG = "/home/u/.local/state/swayshell-rgb/openrgb"
    SOCKETS = "/run/user/1000/swayshell-rgb/sdk"

    def build(self):
        return server.sandbox_command(["/dev/hidraw3"], self.CONFIG, self.SOCKETS)

    def test_command_is_confined(self):
        command = self.build()
        self.assertEqual(command[0], "/usr/bin/bwrap")
        for flag in ("--unshare-all", "--die-with-parent", "--new-session"):
            self.assertIn(flag, command)
        self.assertIn("--proc", command)
        self.assertEqual(command[command.index("--server-host") + 1], "127.0.0.1")
        self.assertEqual(command[command.index("--server-port") + 1], "6742")
        self.assertIn("--noautoconnect", command)
        dev = [command[i + 1] for i, item in enumerate(command) if item == "--dev-bind"]
        self.assertEqual(dev, ["/dev/hidraw3"])
        binds = [command[i + 1] for i, item in enumerate(command) if item == "--bind"]
        self.assertEqual(binds, [self.CONFIG, self.SOCKETS])
        self.assertNotIn("/", binds + dev)
        self.assertNotIn(ANY_ADDRESS, command)

    def test_sandbox_has_its_own_network(self):
        # Sin --share-net el 127.0.0.1 de OpenRGB solo existe dentro de la caja:
        # otros usuarios locales no pueden hablar con el servidor sin autenticar.
        command = self.build()
        self.assertNotIn("--share-net", command)
        self.assertNotIn("--unshare-net", command)  # ya incluido en --unshare-all
        self.assertIn("--unshare-all", command)

    def test_server_is_published_only_through_a_unix_socket(self):
        command = self.build()
        # server.RELAY aparece antes como argumento de «--ro-bind»: el que se
        # ejecuta es el que sigue a «python3 -I -B».
        relay = command.index("-B") + 1
        self.assertEqual(command[relay], server.RELAY)
        self.assertEqual(command[relay - 3 : relay], ["/usr/bin/python3", "-I", "-B"])
        self.assertEqual(command[relay + 1], self.SOCKETS + "/sdk.sock")
        self.assertEqual(command[relay + 2], "6742")
        self.assertEqual(command[relay + 3], "--")
        self.assertEqual(command[relay + 4], "/usr/bin/openrgb")
        ro = [command[i + 1] for i, item in enumerate(command) if item == "--ro-bind"]
        self.assertIn(server.RELAY, ro)

    def test_allowed_nodes_need_enabled_and_unique(self):
        devices = [
            {"identity": "a", "unique": True, "nodes": ["/dev/hidraw1"]},
            {"identity": "b", "unique": False, "nodes": ["/dev/hidraw2"]},
            {"identity": "c", "unique": True, "nodes": ["/dev/hidraw3"]},
        ]
        self.assertEqual(server.allowed_nodes(devices, {"a", "b"}), ["/dev/hidraw1"])


class PrepareTest(IsolatedCase):
    def setUp(self):
        super().setUp()
        self.sys_root = os.path.join(self.root, "sys")
        add_usb(self.sys_root, "hidraw3", "1234", "abcd", "K1")
        patch = mock.patch.multiple(server, BWRAP=sys.executable, OPENRGB=sys.executable)
        patch.start()
        self.addCleanup(patch.stop)
        scan = mock.patch.object(usb, "scan", lambda *a, **k: _real_scan(self.sys_root))
        scan.start()
        self.addCleanup(scan.stop)

    def test_nothing_enabled_means_no_devices(self):
        with self.assertRaises(RgbError) as raised:
            server.prepare_command()
        self.assertEqual(raised.exception.code, "no_devices")

    def test_enabled_device_builds_command(self):
        found = _real_scan(self.sys_root)
        common.save_enabled({found[0]["identity"]}, [found[0]["identity"]])
        command = server.prepare_command(port=6800)
        self.assertIn("/dev/hidraw3", command)
        self.assertEqual(command[command.index("--server-port") + 1], "6800")
        state = os.path.join(self.home, "s", "swayshell-rgb", "openrgb")
        self.assertTrue(os.path.isdir(state))
        self.assertEqual(os.stat(state).st_mode & 0o077, 0)
        sockets = common.sdk_dir()
        self.assertTrue(os.path.isdir(sockets))
        self.assertEqual(os.stat(sockets).st_mode & 0o077, 0)
        binds = [command[i + 1] for i, item in enumerate(command) if item == "--bind"]
        self.assertEqual(binds, [state, sockets])
        self.assertIn(common.sdk_socket(), command)

    def test_fifo_instead_of_devices_file_does_not_hang_the_supervisor(self):
        path = common.devices_file()
        common.secure_directory(os.path.dirname(path))
        os.mkfifo(path, 0o600)
        finished, _, error = call_with_deadline(self, server.prepare_command, fifo=path)
        self.assertTrue(finished, "prepare_command se bloqueó con una FIFO")
        self.assertIsInstance(error, RgbError)
        self.assertEqual(error.code, "unsafe_file")

    def test_missing_programs(self):
        with mock.patch.object(server, "BWRAP", "/nonexistent/bwrap"):
            with self.assertRaises(RgbError) as raised:
                server.prepare_command()
        self.assertEqual(raised.exception.code, "missing_requirements")

    def test_missing_setpriv(self):
        with mock.patch.multiple(server, BWRAP=sys.executable, OPENRGB=sys.executable), mock.patch.object(
            server.relay, "SETPRIV", "/nonexistent/setpriv"
        ):
            with self.assertRaises(RgbError) as raised:
                server.prepare_command()
        self.assertEqual(raised.exception.code, "missing_requirements")


_REAL_SCAN = usb.scan


def _real_scan(sys_root):
    return _REAL_SCAN(sys_root, "/dev", usb.parse_rules(RULES))


class ServeTest(IsolatedCase):
    def run_serve(self, port, idle, results):
        out = io.StringIO()
        try:
            reason = server.serve(
                port=port,
                idle=idle,
                command=[sys.executable, "-I", "-B", "-c", CHILD, common.sdk_socket()],
                out=out,
                harden=False,
                signals=False,
                start_seconds=10,
            )
            results.append((reason, out.getvalue()))
        except RgbError as error:
            results.append(("error:" + error.code, out.getvalue()))

    def start(self, idle):
        port = free_port()
        results = []
        thread = threading.Thread(target=self.run_serve, args=(port, idle, results), daemon=True)
        thread.start()
        self.addCleanup(self.shutdown, thread)
        deadline = time.monotonic() + 10
        while not os.path.exists(server.control_path()) and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertTrue(os.path.exists(server.control_path()))
        return port, thread, results

    def shutdown(self, thread):
        """Limpieza: si la prueba falló a medias, el supervisor y su hijo se paran."""
        if thread.is_alive():
            try:
                server.control("stop")
            except RgbError:
                pass
        thread.join(10)

    def test_stop_command_ends_server_and_child(self):
        _, thread, results = self.start(idle=60)
        endpoint = common.sdk_socket()
        self.assertTrue(server.endpoint_open(endpoint))
        self.assertEqual(server.control("touch"), endpoint)
        server.control("stop")
        thread.join(10)
        self.assertFalse(thread.is_alive())
        self.assertEqual(results[0][0], "stopped")
        lines = [json.loads(line) for line in results[0][1].splitlines()]
        self.assertEqual(lines[0], {"ready": True})
        self.assertEqual(lines[-1], {"ready": False, "reason": "stopped"})
        self.assertFalse(os.path.exists(server.control_path()))
        self.assertFalse(os.path.exists(endpoint))
        self.assertFalse(server.endpoint_open(endpoint))

    def test_idle_stop_and_touch_extends(self):
        port, thread, results = self.start(idle=1.5)
        started = time.monotonic()
        for _ in range(3):
            time.sleep(0.6)
            server.control("touch")
        self.assertTrue(thread.is_alive())
        thread.join(10)
        self.assertEqual(results[0][0], "idle")
        self.assertGreater(time.monotonic() - started, 2.5)

    def test_second_supervisor_is_busy(self):
        _, thread, results = self.start(idle=60)
        started = time.monotonic()
        with mock.patch.object(server, "LOCK_WAIT_SECONDS", 0.3):
            with self.assertRaises(RgbError) as raised:
                server.serve(command=["true"], out=io.StringIO(), harden=False, signals=False)
        self.assertEqual(raised.exception.code, "busy")
        # Espera el plazo del cerrojo antes de rendirse.
        self.assertGreaterEqual(time.monotonic() - started, 0.3)
        server.control("stop")
        thread.join(10)
        self.assertEqual(results[0][0], "stopped")

    def test_the_real_lock_wait_outlasts_the_worst_stop(self):
        # Los tres plazos se leen de lo que el código realmente usa (no de las
        # constantes), y LOCK_WAIT_SECONDS real (sin sustituir) los supera.
        # 1) Conexión de control lenta: el plazo de `_answer`.
        class Connection:
            def __init__(self):
                self.timeouts = []

            def settimeout(self, seconds):
                self.timeouts.append(seconds)

            def getsockopt(self, *_):
                return struct.pack("3i", 1, os.getuid(), 1)

            def recv(self, _):
                return b'{"op": "stop"}\n'

            def sendall(self, _):
                pass

        connection = Connection()
        self.assertEqual(server._answer(connection, "x"), "stop")
        answer = max(connection.timeouts)
        # 2) Hijo que termina: la espera tras cerrarse su stderr.
        script = "_t0 = __import__('time').monotonic()\n" + child_script("time.monotonic() < _t0 + 3.0")
        out = io.StringIO()
        with mock.patch.object(server.relay, "wait_exit", wraps=server.relay.wait_exit) as waited:
            reason = server.serve(
                port=free_port(),
                idle=60,
                command=[sys.executable, "-I", "-B", "-c", script, common.sdk_socket()],
                out=out,
                harden=False,
                signals=False,
                start_seconds=10,
            )
        self.assertEqual(reason, "child_exited")
        exit_wait = waited.call_args_list[0].args[1]  # la del bucle del supervisor
        # 3) La parada: SIGTERM, plazo y SIGKILL al guardián.
        with mock.patch.object(server.relay, "stop_group") as stopped:
            server._terminate("hijo", guarded=True)
        grace = stopped.call_args.args[1]
        self.assertGreater(grace, 0)
        self.assertGreater(server.LOCK_WAIT_SECONDS, answer + exit_wait + grace)

    def test_answer_deadline_covers_the_whole_conversation(self):
        # Un cliente que manda un byte cada 0.2 s (cada recv a tiempo, nunca un
        # «\n») no puede alargar la atención más del plazo total.
        ours, theirs = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
        self.addCleanup(ours.close)
        self.addCleanup(theirs.close)
        done = threading.Event()

        def drip():
            while not done.is_set():
                try:
                    theirs.send(b" ")
                except OSError:
                    return
                done.wait(0.2)

        thread = threading.Thread(target=drip, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 5)
        self.addCleanup(done.set)
        started = time.monotonic()
        with mock.patch.object(server, "ANSWER_SECONDS", 0.6):
            with self.assertRaises(TimeoutError):
                server._answer(ours, "x")
        elapsed = time.monotonic() - started
        self.assertGreaterEqual(elapsed, 0.6)
        self.assertLess(elapsed, 1.2)

    def hold_lock(self):
        directory = common.secure_directory(common.runtime_dir())
        fd = os.open(os.path.join(directory, "lock"), os.O_RDWR | os.O_CREAT, 0o600)
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return fd

    def test_a_signal_while_waiting_for_the_lock_ends_quietly(self):
        fd = self.hold_lock()
        self.addCleanup(os.close, fd)
        out = io.StringIO()
        with mock.patch.object(server, "LOCK_WAIT_SECONDS", 20.0), mock.patch.object(
            server, "_woken", side_effect=[False, True]
        ):
            reason = server.serve(command=["true"], out=out, harden=False, signals=False)
        self.assertEqual(reason, "signal")

    def test_a_supervisor_waits_for_the_lock_released_by_one_that_is_stopping(self):
        fd = self.hold_lock()
        timer = threading.Timer(0.6, os.close, args=(fd,))
        timer.start()
        self.addCleanup(timer.join)
        results = []
        with mock.patch.object(server, "LOCK_WAIT_SECONDS", 20.0):
            thread = threading.Thread(target=self.run_serve, args=(free_port(), 60, results), daemon=True)
            thread.start()
            self.addCleanup(self.shutdown, thread)
            deadline = time.monotonic() + 15
            while not os.path.exists(server.control_path()) and time.monotonic() < deadline:
                time.sleep(0.05)
            self.assertTrue(os.path.exists(server.control_path()))
            server.control("stop")
            thread.join(10)
        self.assertEqual(results[0][0], "stopped")

    def test_reopening_right_after_a_stop_does_not_fail_with_busy(self):
        # Reproduce la reapertura del panel: el supervisor viejo tiene un hijo que
        # ignora SIGTERM y conserva el cerrojo hasta matarlo; el nuevo, lanzado
        # de inmediato, espera en lugar de fallar con «busy».
        first_results, second_results = [], []

        def serve(script, results):
            out = io.StringIO()
            try:
                reason = server.serve(
                    port=free_port(),
                    idle=60,
                    command=[sys.executable, "-I", "-B", "-c", script, common.sdk_socket()],
                    out=out,
                    harden=False,
                    signals=False,
                    start_seconds=15,
                )
                results.append((reason, out.getvalue()))
            except RgbError as error:
                results.append(("error:" + error.code, out.getvalue()))

        with mock.patch.object(server, "LOCK_WAIT_SECONDS", 30.0):
            first = threading.Thread(target=serve, args=(CHILD_STUBBORN, first_results), daemon=True)
            first.start()
            self.addCleanup(self.shutdown, first)
            deadline = time.monotonic() + 15
            while not os.path.exists(server.control_path()) and time.monotonic() < deadline:
                time.sleep(0.05)
            self.assertTrue(os.path.exists(server.control_path()))
            server.control("stop")
            second = threading.Thread(target=serve, args=(CHILD, second_results), daemon=True)
            second.start()
            self.addCleanup(self.shutdown, second)
            first.join(30)
            self.assertFalse(first.is_alive())
            self.assertEqual(first_results[0][0], "stopped")
            # Con el cerrojo recién liberado, el nuevo supervisor arranca.
            answered = None
            deadline = time.monotonic() + 20
            while answered is None and time.monotonic() < deadline:
                try:
                    answered = server.control("touch")
                except RgbError:
                    time.sleep(0.1)
            self.assertEqual(answered, common.sdk_socket())
            server.control("stop")
            second.join(15)
        self.assertEqual(second_results[0][0], "stopped")

    def test_busy_socket_is_rejected(self):
        common.secure_directory(common.sdk_dir())
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as occupied:
            occupied.bind(common.sdk_socket())
            occupied.listen(1)
            foreign = server.socket_identity(common.sdk_socket())
            self.assertIsNotNone(foreign)
            with self.assertRaises(RgbError) as raised:
                server.serve(command=["true"], out=io.StringIO(), harden=False, signals=False)
            # El socket ajeno sigue ahí, es el mismo y sigue aceptando conexiones.
            self.assertEqual(server.socket_identity(common.sdk_socket()), foreign)
            self.assertTrue(server.endpoint_open(common.sdk_socket()))
        self.assertEqual(raised.exception.code, "port_busy")
        # El cerrojo se libera: se puede volver a intentar.
        directory = common.secure_directory(common.runtime_dir())
        fd = os.open(os.path.join(directory, "lock"), os.O_RDWR | os.O_CREAT, 0o600)
        self.addCleanup(os.close, fd)
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def leave_foreign_socket_file(self):
        """Deja en la ruta del servidor un socket ajeno que nadie atiende."""
        common.secure_directory(common.sdk_dir())
        endpoint = common.sdk_socket()
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as stale:
            stale.bind(endpoint)  # al cerrar queda el archivo, sin nadie escuchando
        identity = server.socket_identity(endpoint)
        self.assertIsNotNone(identity)
        self.assertFalse(server.endpoint_open(endpoint))
        return endpoint, identity

    def test_foreign_file_is_kept_when_the_server_fails_to_start(self):
        endpoint, identity = self.leave_foreign_socket_file()
        with self.assertRaises(RgbError) as raised:
            server.serve(
                command=[sys.executable, "-I", "-B", "-c", "raise SystemExit(3)"],
                out=io.StringIO(),
                harden=False,
                signals=False,
                start_seconds=5,
            )
        self.assertEqual(raised.exception.code, "server_failed")
        self.assertEqual(server.socket_identity(endpoint), identity)

    def test_foreign_file_is_kept_when_a_signal_arrives(self):
        endpoint, identity = self.leave_foreign_socket_file()
        sleeper = [sys.executable, "-I", "-B", "-c", "import time; time.sleep(60)"]
        # Señal antes de lanzar al hijo, y señal esperando a que publique el socket.
        for answers in ([True], [False, False, True]):
            out = io.StringIO()
            with mock.patch.object(server, "_woken", side_effect=answers):
                reason = server.serve(
                    command=sleeper, out=out, harden=False, signals=False, start_seconds=10
                )
            self.assertEqual(reason, "signal", answers)
            self.assertEqual(server.socket_identity(endpoint), identity, answers)

    def test_socket_replaced_by_another_process_is_kept(self):
        _, thread, results = self.start(idle=60)
        endpoint = common.sdk_socket()
        # Otro proceso sustituye el socket del servidor mientras el supervisor corre.
        os.unlink(endpoint)
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as foreign:
            foreign.bind(endpoint)
            foreign.listen(1)
            identity = server.socket_identity(endpoint)
            server.control("stop")
            thread.join(10)
            self.assertFalse(thread.is_alive())
            self.assertEqual(results[0][0], "stopped")
            self.assertEqual(server.socket_identity(endpoint), identity)
            self.assertTrue(server.endpoint_open(endpoint))

    # Con el `relay.py` real (no el hijo falso): es él quien decide qué se borra.
    def real_relay_command(self, upstream_port):
        return [
            sys.executable, "-I", "-B", server.RELAY, common.sdk_socket(), str(upstream_port), "--",
            sys.executable, "-I", "-B", "-c", RELAY_CHILD,
        ]  # fmt: skip

    def test_the_real_relay_keeps_a_foreign_file_or_link_on_the_socket_path(self):
        for kind in ("file", "link"):
            with self.subTest(kind=kind):
                base = common.secure_directory(common.sdk_dir())
                endpoint = common.sdk_socket()
                # «file»: un archivo en la ruta; «link»: un enlace hacia uno ajeno.
                target = endpoint if kind == "file" else os.path.join(base, "ajeno")
                with open(target, "w", encoding="utf-8") as handle:
                    handle.write("datos ajenos")
                if kind == "link":
                    os.symlink(target, endpoint)
                with FakeOpenRGB([make_controller()]) as fake:
                    with self.assertRaises(RgbError) as raised:
                        server.serve(
                            command=self.real_relay_command(fake.port),
                            out=io.StringIO(),
                            harden=False,
                            signals=False,
                            start_seconds=10,
                        )
                self.assertEqual(raised.exception.code, "server_failed")
                # Ni el relé ni el supervisor tocan lo que no es un socket huérfano.
                self.assertEqual(os.path.islink(endpoint), kind == "link")
                with open(target, encoding="utf-8") as handle:
                    self.assertEqual(handle.read(), "datos ajenos")
                for leftover in (endpoint, os.path.join(base, "ajeno")):
                    if os.path.lexists(leftover):
                        os.unlink(leftover)

    def test_the_real_relay_replaces_an_orphan_socket_under_the_supervisor(self):
        endpoint, _ = self.leave_foreign_socket_file()
        results = []

        def run(upstream_port):
            out = io.StringIO()
            try:
                reason = server.serve(
                    port=upstream_port,
                    idle=60,
                    command=self.real_relay_command(upstream_port),
                    out=out,
                    harden=False,
                    signals=False,
                    start_seconds=10,
                )
                results.append((reason, out.getvalue()))
            except RgbError as error:
                results.append(("error:" + error.code, out.getvalue()))

        with FakeOpenRGB([make_controller()]) as fake:
            thread = threading.Thread(target=run, args=(fake.port,), daemon=True)
            thread.start()
            self.addCleanup(self.shutdown, thread)
            deadline = time.monotonic() + 15
            while not os.path.exists(server.control_path()) and time.monotonic() < deadline:
                time.sleep(0.05)
            self.assertTrue(os.path.exists(server.control_path()), results)
            # El socket huérfano se sustituyó por el del relé, que sí atiende.
            self.assertTrue(server.endpoint_open(endpoint))
            with Client(endpoint, timeout=5.0) as client:
                self.assertEqual(client.handshake(), 3)
            server.control("stop")
            thread.join(15)
            self.assertFalse(thread.is_alive())
        self.assertEqual(results[0][0], "stopped")
        # Lo que el relé creó se retira; nada más.
        self.assertFalse(os.path.lexists(endpoint))

    def test_socket_identity_ignores_files_and_links(self):
        base = common.secure_directory(common.sdk_dir())
        plain = os.path.join(base, "plain")
        with open(plain, "w", encoding="utf-8") as handle:
            handle.write("x")
        link = os.path.join(base, "link")
        os.symlink(plain, link)
        self.assertIsNone(server.socket_identity(plain))
        self.assertIsNone(server.socket_identity(link))
        self.assertIsNone(server.socket_identity(os.path.join(base, "missing")))

    def test_child_that_dies_is_reported(self):
        port = free_port()
        with self.assertRaises(RgbError) as raised:
            server.serve(
                port=port,
                command=[sys.executable, "-I", "-B", "-c", "raise SystemExit(3)"],
                out=io.StringIO(),
                harden=False,
                signals=False,
                start_seconds=5,
            )
        self.assertEqual(raised.exception.code, "server_failed")

    def test_control_without_supervisor(self):
        with self.assertRaises(RgbError) as raised:
            server.control("touch")
        self.assertEqual(raised.exception.code, "server_stopped")

    def test_unknown_operation_is_ignored(self):
        _, thread, _ = self.start(idle=60)
        client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        client.settimeout(3)
        client.connect(server.control_path())
        client.sendall(b'{"op":"exec"}\n')
        self.assertEqual(client.recv(64), b"")
        client.close()
        server.control("stop")
        thread.join(10)

    def test_commands_from_another_uid_are_not_obeyed(self):
        for operation in ("touch", "stop"):
            server_side, client_side = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
            self.addCleanup(server_side.close)
            self.addCleanup(client_side.close)
            client_side.sendall(json.dumps({"op": operation}).encode() + b"\n")
            # Las credenciales reales del otro extremo son las de este proceso:
            # si el supervisor creyese ser de otro uid, el cliente sería ajeno.
            self.assertIsNone(server._answer(server_side, "/x.sock", uid=os.getuid() + 1))
            client_side.settimeout(0.2)
            with self.assertRaises(socket.timeout):
                client_side.recv(64)  # sin respuesta
            # Con el uid correcto la misma orden sí se atiende.
            self.assertEqual(server._answer(server_side, "/x.sock", uid=os.getuid()), operation)
            self.assertEqual(
                json.loads(client_side.recv(256)), {"ok": True, "endpoint": "/x.sock"}
            )

    def test_foreign_uid_is_dropped_by_the_running_supervisor(self):
        _, thread, results = self.start(idle=60)
        with mock.patch.object(os, "getuid", return_value=os.getuid() + 1):
            client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            self.addCleanup(client.close)
            client.settimeout(3)
            client.connect(server.control_path())
            client.sendall(b'{"op":"stop"}\n')
            try:
                reply = client.recv(64)
            except ConnectionResetError:  # cerrado con datos sin leer: RST
                reply = b""
            self.assertEqual(reply, b"")
        # El supervisor sigue en marcha: la orden ajena no lo detuvo.
        self.assertTrue(thread.is_alive())
        server.control("stop")
        thread.join(10)
        self.assertEqual(results[0][0], "stopped")

    def test_control_socket_is_private(self):
        _, thread, _ = self.start(idle=60)
        self.assertEqual(os.stat(server.control_path()).st_mode & 0o077, 0)
        server.control("stop")
        thread.join(10)

    def launch_supervisor(self, script, *child_args, start_seconds=10):
        """Supervisor real en otro proceso; `script` es el hijo simulado de OpenRGB.

        Devuelve el proceso sin esperar a que esté listo. El socket del hijo es
        siempre el primer argumento; `child_args` son los siguientes.
        """
        # El ejecutor muere (SIGKILL) si muere la suite, por ejemplo por el
        # plazo de quien la lanza: su guardián mata entonces el grupo del hijo
        # (los auxiliares de estas pruebas siguen en él), así que no deberían
        # quedar vivos reteniendo la salida. No enmascara lo
        # que se prueba: las pruebas matan al ejecutor directamente. Sin stdin
        # ni stderr heredados.
        runner = (
            "import ctypes, os, sys\n"
            "sys.dont_write_bytecode = True\n"
            "parent = os.getppid()\n"
            "ctypes.CDLL(None).prctl(1, 9, 0, 0, 0)\n"  # PR_SET_PDEATHSIG, SIGKILL
            "if os.getppid() != parent:\n"
            "    sys.exit(1)\n"
            "sys.path.insert(0, sys.argv[1])\n"
            "from rgblib import server\n"
            "child = [sys.executable, '-I', '-B', '-c'] + sys.argv[3:]\n"
            "server.serve(idle=60, command=child, harden=False, start_seconds=int(sys.argv[2]))\n"
        )
        process = subprocess.Popen(  # noqa: S603 - argv fijo con el intérprete de la prueba, sin shell
            [
                sys.executable, "-I", "-B", "-c", runner, MODULE_DIR, str(start_seconds),
                script, common.sdk_socket(), *child_args,
            ],  # fmt: skip
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            env=dict(os.environ),
        )
        self.addCleanup(process.wait)
        self.addCleanup(process.stdout.close)
        self.addCleanup(process.kill)
        return process

    def spawn_supervisor(self, script, *child_args):
        """Como `launch_supervisor`, pero ya listo («ready»)."""
        process = self.launch_supervisor(script, *child_args)
        self.assertEqual(json.loads(process.stdout.readline()), {"ready": True})
        return process

    def test_sigterm_stops_supervisor_and_child(self):
        endpoint = common.sdk_socket()
        process = self.spawn_supervisor(CHILD)
        process.send_signal(signal.SIGTERM)
        self.assertEqual(process.wait(10), 0)
        self.assertEqual(json.loads(process.stdout.readline()), {"ready": False, "reason": "signal"})
        deadline = time.monotonic() + 5
        while server.endpoint_open(endpoint) and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertFalse(server.endpoint_open(endpoint))

    def test_child_dies_with_the_supervisor_even_if_it_is_killed(self):
        pidfile = os.path.join(self.root, "child.pid")
        process = self.spawn_supervisor(CHILD_UNGUARDED, pidfile)
        pid = wait_for_pid(pidfile)
        watch_pid(self, pid)
        self.assertTrue(process_alive(pid))
        process.kill()  # sin limpieza: no corre ningún finally del supervisor
        process.wait(10)
        self.assertTrue(wait_until_gone(pid), "el hijo quedó huérfano")

    def test_sigterm_leaves_no_child_or_grandchild(self):
        child_file = os.path.join(self.root, "child.pid")
        grand_file = os.path.join(self.root, "grand.pid")
        process = self.spawn_supervisor(CHILD_UNGUARDED, child_file, HELPER_SLEEPER, grand_file)
        pids = (wait_for_pid(child_file), wait_for_pid(grand_file))
        for pid in pids:
            watch_pid(self, pid)
            self.assertTrue(process_alive(pid))
        process.send_signal(signal.SIGTERM)
        self.assertEqual(process.wait(10), 0)
        for pid in pids:
            self.assertTrue(wait_until_gone(pid), "quedó un proceso huérfano")

    def test_grandchild_dies_with_the_supervisor_even_if_it_is_killed(self):
        child_file = os.path.join(self.root, "child.pid")
        grand_file = os.path.join(self.root, "grand.pid")
        process = self.spawn_supervisor(CHILD_UNGUARDED, child_file, HELPER_SLEEPER, grand_file)
        pids = (wait_for_pid(child_file), wait_for_pid(grand_file))
        for pid in pids:
            watch_pid(self, pid)
            self.assertTrue(process_alive(pid))
        process.kill()  # sin limpieza: no corre ningún finally del supervisor
        process.wait(10)
        for pid in pids:
            self.assertTrue(wait_until_gone(pid), "quedó un proceso huérfano")

    def test_more_signals_during_the_stop_do_not_interrupt_it(self):
        child_file = os.path.join(self.root, "child.pid")
        grand_file = os.path.join(self.root, "grand.pid")
        process = self.spawn_supervisor(CHILD_STUBBORN, child_file, HELPER_SLEEPER, grand_file)
        pids = (wait_for_pid(child_file), wait_for_pid(grand_file))
        for pid in pids:
            watch_pid(self, pid)
        process.send_signal(signal.SIGTERM)
        time.sleep(0.8)  # el supervisor ya está parando al hijo que ignora SIGTERM
        self.assertTrue(process_alive(pids[0]))
        for number in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP, signal.SIGTERM):
            process.send_signal(number)
            time.sleep(0.1)
        self.assertEqual(process.wait(15), 0)
        self.assertEqual(json.loads(process.stdout.readline()), {"ready": False, "reason": "signal"})
        for pid in pids:
            self.assertTrue(wait_until_gone(pid), "la segunda señal dejó un proceso huérfano")

    def test_signal_while_the_child_is_starting_stops_cleanly(self):
        # El hijo tarda en publicar su socket; la señal llega en esa espera.
        marker = os.path.join(self.root, "child.pid")
        slow = HELPER_GUARD + HELPER_REPORT_PID + "report_pid(sys.argv[2])\nwhile within_deadline():\n    time.sleep(0.1)\n"
        process = self.launch_supervisor(slow, marker, start_seconds=30)
        pid = wait_for_pid(marker)
        watch_pid(self, pid)
        process.send_signal(signal.SIGTERM)
        self.assertEqual(process.wait(15), 0)
        self.assertEqual(json.loads(process.stdout.readline()), {"ready": False, "reason": "signal"})
        self.assertTrue(wait_until_gone(pid), "el hijo quedó huérfano")

    def test_signal_during_the_usb_scan_starts_nothing(self):
        # La muerte del panel llega como SIGTERM (PDEATHSIG) mientras se escanea
        # el USB: no puede arrancarse OpenRGB, que daría acceso al hardware.
        out = io.StringIO()

        def scan(*_):
            os.kill(os.getpid(), signal.SIGTERM)
            return [sys.executable, "-I", "-B", "-c", "raise SystemExit(1)"]

        before = signal.getsignal(signal.SIGTERM)
        with (
            mock.patch.object(server, "prepare_command", side_effect=scan),
            mock.patch.object(server.relay, "spawn_guarded") as spawn,
        ):
            reason = server.serve(out=out, harden=False, signals=True)
        self.assertEqual(reason, "signal")
        spawn.assert_not_called()
        self.assertEqual(json.loads(out.getvalue()), {"ready": False, "reason": "signal"})
        self.assertFalse(os.path.exists(server.control_path()))
        self.assertIs(signal.getsignal(signal.SIGTERM), before)  # manejador restaurado

    def panel_launcher(self):
        """Prefijo de la orden con que Panel.qml lanza el supervisor, antes del intérprete."""
        with open(os.path.join(MODULE_DIR, "Panel.qml"), encoding="utf-8") as handle:
            match = re.search(r"server\.command\s*=\s*\[(.*?)\];", handle.read(), re.S)
        self.assertIsNotNone(match)
        items = re.findall(r'"([^"]*)"', match.group(1))
        self.assertIn("/usr/bin/python3", items)
        return items[: items.index("/usr/bin/python3")]

    def test_supervisor_dies_with_the_panel_while_python_is_starting(self):
        # Proceso real: el «panel» lanza la orden exacta de Panel.qml (con el
        # intérprete de la prueba y un arranque lento en lugar del supervisor) y
        # muere en cuanto el exec del intérprete ha ocurrido, es decir, antes de
        # que ese intérprete llegue a ejecutar una sola línea suya.
        prefix = self.panel_launcher()
        self.assertEqual(prefix[:3], ["/usr/bin/setpriv", "--pdeathsig", "TERM"])
        pidfile = os.path.join(self.root, "launched.pid")
        panel = (
            "import ctypes, os, subprocess, sys, time\n"
            "ctypes.CDLL(None).prctl(1, 9, 0, 0, 0)\n"  # PR_SET_PDEATHSIG, SIGKILL: si muere la suite, muere el panel
            "child = subprocess.Popen(\n"
            "    sys.argv[2:], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL\n"
            ")\n"
            # «pid hora-de-arranque» (campo 22 de /proc/<pid>/stat), como `report_pid`
            "with open('/proc/%d/stat' % child.pid, 'rb') as stat:\n"
            "    started = stat.read().rsplit(b')', 1)[1].split()[19].decode()\n"
            "with open(sys.argv[1] + '.tmp', 'w') as handle:\n"
            "    handle.write('%d %s' % (child.pid, started))\n"
            "os.replace(sys.argv[1] + '.tmp', sys.argv[1])\n"
            "time.sleep(60)\n"
        )
        starting = [sys.executable, "-I", "-B", "-c", "import time\ntime.sleep(30)"]
        process = subprocess.Popen(  # noqa: S603 - argv fijo con el intérprete de la prueba, sin shell
            [sys.executable, "-I", "-B", "-c", panel, pidfile, *prefix, *starting],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        self.addCleanup(process.wait)
        self.addCleanup(process.kill)
        pid = wait_for_pid(pidfile)
        watch_pid(self, pid)
        interpreter = os.path.realpath(sys.executable)
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            try:
                if os.path.realpath(os.readlink("/proc/%d/exe" % pid)) == interpreter:
                    break
            except OSError:
                pass
            time.sleep(0.01)
        else:
            self.fail("la orden del panel no llegó a ejecutar el intérprete")
        process.kill()  # el panel muere sin limpiar
        process.wait(10)
        self.assertTrue(wait_until_gone(pid), "el supervisor sobrevivió a la muerte del panel")

    def test_harden_sets_no_new_privs(self):
        calls = []
        with mock.patch.object(server, "_PRCTL", lambda *args: calls.append(args)):
            server._harden()
        self.assertEqual(calls, [(server._PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0)])

    def test_terminate_kills_the_whole_process_group(self):
        child, (child_pid, grand_pid) = spawn_tree(self, self.root, "wait")
        server._terminate(child)
        self.assertTrue(wait_until_gone(child_pid))
        self.assertTrue(wait_until_gone(grand_pid))

    def test_terminate_escalates_when_the_child_ignores_sigterm(self):
        child, (child_pid, grand_pid) = spawn_tree(self, self.root, "ignore")
        with mock.patch.object(server, "STOP_SECONDS", 0.3):
            server._terminate(child)
        self.assertTrue(wait_until_gone(child_pid))
        self.assertTrue(wait_until_gone(grand_pid))

    def test_terminate_reaches_a_grandchild_that_outlived_its_parent(self):
        child, (_, grand_pid) = spawn_tree(self, self.root, "exit")
        # El hijo ya terminó pero no se recoge: su grupo sigue reservado y el
        # nieto recibe la señal (recoger antes dejaría el número de grupo libre).
        self.assertTrue(server.relay.wait_exit(child, 10))
        self.assertIsNone(child.returncode)
        self.assertTrue(process_alive(grand_pid))
        server._terminate(child)
        self.assertTrue(wait_until_gone(grand_pid))
        self.assertIsNotNone(child.returncode)


class CliTest(IsolatedCase):
    def setUp(self):
        super().setUp()
        self.sys_root = os.path.join(self.root, "sys")
        add_usb(self.sys_root, "hidraw3", "1234", "abcd", "SERIE-PRIVADA", bus="1-3")
        add_usb(self.sys_root, "hidraw1", "0416", "5302", "LCD", bus="1-1")
        patch = mock.patch.object(usb, "scan", lambda *a, **k: _real_scan(self.sys_root))
        patch.start()
        self.addCleanup(patch.stop)
        corsair = mock.patch.object(usb, "corsair_present", lambda *a, **k: False)
        corsair.start()
        self.addCleanup(corsair.stop)
        rule = mock.patch.object(usb, "corsair_rule_installed", lambda *a, **k: False)
        rule.start()
        self.addCleanup(rule.stop)
        self.found = _real_scan(self.sys_root)
        self.device = self.found[0]

    def call(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = cli.main(list(argv))
        lines = out.getvalue().splitlines()
        return code, json.loads(lines[-1]) if lines else None

    def test_devices_hide_identity(self):
        code, data = self.call("devices")
        self.assertEqual(code, 0)
        self.assertEqual([d["id"] for d in data["devices"]], [self.device["id"]])
        self.assertFalse(data["devices"][0]["enabled"])
        text = json.dumps(data)
        self.assertNotIn("SERIE", text)
        self.assertNotIn("LCD", text)
        self.assertEqual(data["corsair"], {"present": False, "rule": False})

    def test_devices_report_the_required_programs(self):
        with mock.patch.multiple(server, BWRAP=sys.executable, OPENRGB="/nonexistent/openrgb"), mock.patch.object(
            server.relay, "SETPRIV", "/nonexistent/setpriv"
        ):
            code, data = self.call("devices")
        self.assertEqual(code, 0)
        self.assertEqual(data["requirements"], {"bwrap": True, "openrgb": False, "setpriv": False})

    def test_serial_is_never_stored_in_clear(self):
        self.call("enable", self.device["id"])
        with open(common.devices_file(), encoding="utf-8") as handle:
            text = handle.read()
        self.assertNotIn("SERIE-PRIVADA", text)
        self.assertEqual(json.loads(text)["v"], common.FORMAT)
        self.assertNotIn(
            hashlib.sha256(b"SERIE-PRIVADA").hexdigest(), text
        )  # ni siquiera su hash simple: va con HMAC y clave del usuario
        self.assertEqual(common.enabled_identities(), {self.device["identity"]})

    def test_unexpected_failure_is_a_clean_error(self):
        with mock.patch.object(usb, "scan", side_effect=ZeroDivisionError("SERIE-PRIVADA")):
            code, data = self.call("devices")
        self.assertEqual((code, data), (1, {"ok": False, "error": "internal", "detail": ""}))

    def test_enable_and_disable(self):
        code, data = self.call("enable", self.device["id"])
        self.assertEqual(code, 0)
        self.assertTrue(data["devices"][0]["enabled"])
        self.assertEqual(common.enabled_identities(), {self.device["identity"]})
        code, data = self.call("disable", "all")
        self.assertFalse(data["devices"][0]["enabled"])
        self.assertEqual(common.enabled_identities(), set())
        code, data = self.call("enable", "all")
        self.assertTrue(data["devices"][0]["enabled"])

    def test_enable_rejects_bad_targets(self):
        code, data = self.call("enable", "no-es-un-id")
        self.assertEqual((code, data["error"]), (1, "bad_request"))
        code, data = self.call("enable", "0" * 16)
        self.assertEqual((code, data["error"]), (1, "unknown_device"))

    def with_server(self, controllers, version=3):
        stack = contextlib.ExitStack()
        fake = stack.enter_context(FakeOpenRGB(controllers, version))
        stack.enter_context(mock.patch.object(server, "control", lambda op, timeout=2.0: fake.port))
        self.addCleanup(stack.close)
        return fake

    def test_list_applies_gates(self):
        lcd = make_controller(name="USBDISPLAY", serial="LCD", location="HID: /dev/hidraw1")
        unknown = make_controller(name="Otro", serial="X", location="HID: /dev/hidraw9")
        mine = make_controller()
        self.with_server([lcd, unknown, mine])
        code, data = self.call("list")
        self.assertEqual(code, 0)
        by_name = {entry["name"]: entry for entry in data["devices"]}
        self.assertNotIn("USBDISPLAY", by_name)
        self.assertEqual(by_name["Otro"]["reason"], "unknown_usb")
        self.assertFalse(by_name["Otro"]["writable"])
        self.assertEqual(by_name["Teclado de prueba"]["reason"], "not_enabled")
        self.call("enable", "all")
        code, data = self.call("list")
        mine_entry = [e for e in data["devices"] if e["name"] == "Teclado de prueba"][0]
        self.assertTrue(mine_entry["writable"])
        self.assertEqual([m["name"] for m in mine_entry["modes"]], ["Static", "Breathing", "Rainbow"])

    def test_texts_from_the_sdk_are_sanitized_and_modes_still_selectable(self):
        markup = '<img src="http://example.invalid/x"> '
        controller = make_controller(name=markup + "Te\u202eclado\u200b\n" + "x" * 200)
        controller.vendor = "Pru\x07eba"
        # «Static» queda auténtico (sin él no se escribe); el disfraz va en otro modo.
        controller.modes[2].name = "\u200b\n"
        controller.modes[3].name = "Rain\u200bbow"
        self.with_server([controller])
        self.call("enable", "all")
        code, data = self.call("list")
        self.assertEqual(code, 0, data)
        entry = data["devices"][0]
        self.assertEqual(entry["name"], (markup + "Teclado" + "x" * 200)[:80].strip())
        self.assertEqual(entry["vendor"], "Prueba")
        self.assertTrue(entry["writable"])
        self.assertEqual([m["name"] for m in entry["modes"]], ["Static", "?", "Rainbow"])
        shown = [entry["name"], entry["vendor"]] + [m["name"] for m in entry["modes"]]
        for value in shown:
            for char in value:
                self.assertNotIn(unicodedata.category(char), ("Cc", "Cf", "Zl", "Zp"), repr(value))
        # El modo se elige por el nombre mostrado, no por el bruto del SDK.
        code, data = self.call(
            "set", self.device["id"], "--mode=Static", "--color=#336699", "--brightness=80"
        )
        self.assertEqual(code, 0, data)
        self.assertEqual(data["device"]["state"]["mode"], "Static")
        self.assertEqual(data["device"]["name"], entry["name"])
        self.assertEqual(controller.colors, [0x996633] * 3)
        code, data = self.call("set", self.device["id"], "--mode=Rainbow", "--speed=100")
        self.assertEqual(code, 0, data)
        self.assertEqual(data["device"]["state"]["mode"], "Rainbow")
        self.assertEqual(controller.modes[3].speed, 10)
        self.assertEqual(controller.modes[3].name, "Rain\u200bbow")

    def test_set_requires_enabled_device(self):
        self.with_server([make_controller()])
        code, data = self.call("set", self.device["id"], "--color=#ff0000")
        self.assertEqual((code, data["error"], data["detail"]), (1, "blocked", "not_enabled"))

    def test_set_writes_and_verifies(self):
        for version in (3, 6):
            controller = make_controller(version=version)
            self.with_server([controller], version)
            self.call("enable", self.device["id"])
            code, data = self.call(
                "set", self.device["id"], "--mode=Static", "--color=#336699", "--brightness=80"
            )
            self.assertEqual(code, 0, data)
            self.assertEqual(data["device"]["state"]["color"], "#336699")
            self.assertEqual(data["device"]["state"]["brightness"], 80)
            self.assertEqual(controller.colors, [0x996633] * 3)

    def test_set_validation(self):
        self.with_server([make_controller()])
        self.call("enable", self.device["id"])
        code, data = self.call("set", self.device["id"])
        self.assertEqual(data["error"], "bad_request")
        code, data = self.call("set", self.device["id"], "--mode=Direct", "--color=#ffffff")
        self.assertEqual(data["error"], "bad_mode")
        code, data = self.call("set", "xyz", "--color=#ffffff")
        self.assertEqual(data["error"], "bad_request")
        # Un valor fuera de rango tampoco sale por argparse (stderr y código 2):
        # responde en JSON como el resto.
        errors = io.StringIO()
        with contextlib.redirect_stderr(errors):
            code, data = self.call("set", self.device["id"], "--brightness=200")
        self.assertEqual((code, data), (1, {"ok": False, "error": "bad_request"}))
        self.assertEqual(errors.getvalue(), "")

    def test_failed_write_is_an_error(self):
        fake = self.with_server([make_controller()])
        fake.ignore_writes = True
        self.call("enable", self.device["id"])
        code, data = self.call("set", self.device["id"], "--color=#ffffff")
        self.assertEqual((code, data["error"]), (1, "write_failed"))

    def test_stop_without_server_is_ok(self):
        code, data = self.call("stop")
        self.assertEqual((code, data), (0, {"ok": True}))

    def test_serve_arguments_are_validated(self):
        code, data = self.call("serve", "--port=80")
        self.assertEqual((code, data["error"]), (1, "bad_request"))
        code, data = self.call("serve", "--idle=1")
        self.assertEqual((code, data["error"]), (1, "bad_request"))

    def test_serve_without_enabled_devices_exits_with_code_two(self):
        with mock.patch.multiple(server, BWRAP=sys.executable, OPENRGB=sys.executable):
            code, data = self.call("serve", "--port=%d" % free_port())
        self.assertEqual((code, data["error"]), (2, "no_devices"))


class EntryPointTest(IsolatedCase):
    def test_entry_point_runs_isolated_without_bytecode(self):
        def caches():
            found = set()
            for base, dirs, _ in os.walk(MODULE_DIR):
                found.update(os.path.join(base, d) for d in dirs if d == "__pycache__")
            return found

        before = caches()
        result = subprocess.run(  # noqa: S603 - argv fijo con el intérprete de la prueba, sin shell
            [sys.executable, "-I", "-B", os.path.join(MODULE_DIR, "rgb_cli.py"), "stop"],
            capture_output=True,
            text=True,
            timeout=30,
            env=dict(os.environ),
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), {"ok": True})
        self.assertEqual(caches(), before)

    def test_json_only_on_stdout(self):
        result = subprocess.run(  # noqa: S603 - argv fijo con el intérprete de la prueba, sin shell
            [sys.executable, "-I", "-B", os.path.join(MODULE_DIR, "rgb_cli.py"), "enable", "nope"],
            capture_output=True,
            text=True,
            timeout=30,
            env=dict(os.environ),
            check=False,
        )
        self.assertEqual(result.returncode, 1)
        self.assertEqual(json.loads(result.stdout)["error"], "bad_request")

    BAD_ARGUMENTS = (
        [],
        ["nada"],
        ["--help"],
        ["devices", "--help"],
        ["set"],
        ["set", "x", "--brightness=200"],
        ["set", "x", "--brightness=abc"],
        ["set", "x", "--random=7"],
        ["set", "x", "--desconocido"],
        ["enable"],
        ["serve", "--port=abc"],
        ["devices", "sobra"],
    )

    def test_bad_arguments_answer_with_json_and_exit_1(self):
        # argparse por sí solo escribe en stderr y sale con 2 sin JSON, y el panel
        # lo mostraría como «no se pudo lanzar el proceso». Con el proceso real.
        for argv in self.BAD_ARGUMENTS:
            with self.subTest(argv=argv):
                result = subprocess.run(  # noqa: S603 - argv fijo con el intérprete de la prueba, sin shell
                    [sys.executable, "-I", "-B", os.path.join(MODULE_DIR, "rgb_cli.py"), *argv],
                    capture_output=True,
                    text=True,
                    timeout=30,
                    env=dict(os.environ),
                    check=False,
                )
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertEqual(result.stderr, "")
                self.assertEqual(
                    json.loads(result.stdout), {"ok": False, "error": "bad_request"}
                )


if __name__ == "__main__":
    unittest.main()
