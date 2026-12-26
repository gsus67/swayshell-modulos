# SPDX-License-Identifier: GPL-3.0-or-later
"""Relé de la caja de arena: socket Unix privado hacia el puerto local de OpenRGB."""

import contextlib
import io
import os
import shutil
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

from rgblib import relay
from rgblib.sdk import Client

from . import support
from .support import (
    HELPER_GUARD,
    HELPER_SLEEPER,
    HELPER_TREE,
    FakeOpenRGB,
    closed_port,
    kill_group,
    make_controller,
    process_alive,
    spawn_tree,
    wait_for_pid,
    wait_until_gone,
    watch_pid,
)

# Hijo simulado de OpenRGB: vive hasta que aparece el archivo indicado, o hasta
# que desaparece su carpeta, muere quien lo lanzó o vence su tope de vida (lo
# comprueba al sondear cada 0,05 s, así que el tope no es duro).
WAIT_FOR_FILE = (
    HELPER_GUARD
    + "while alive() and os.path.isdir(os.path.dirname(sys.argv[1])) and not os.path.exists(sys.argv[1]):\n"
    + "    time.sleep(0.05)\n"
)
# Hijo simulado que nunca termina por sí solo (con las mismas salvaguardas).
HANG = HELPER_GUARD + "while alive():\n    time.sleep(0.05)\n"


class CleanupRecorder:
    """Hace de `case` para `watch_pid`: guarda las limpiezas y las ejecuta a petición."""

    def __init__(self):
        self.cleanups = []

    def addCleanup(self, function, *args):
        self.cleanups.append((function, args))

    def run(self):
        for function, args in reversed(self.cleanups):
            function(*args)


class RelayTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.mkdtemp(prefix="rgb-relay-")
        self.addCleanup(shutil.rmtree, self.directory, True)
        self.path = os.path.join(self.directory, "sdk.sock")
        self.flag = os.path.join(self.directory, "stop")

    def start(self, port, start_seconds=10.0):
        results = []
        command = [sys.executable, "-I", "-B", "-c", WAIT_FOR_FILE, self.flag]
        thread = threading.Thread(
            target=lambda: results.append(relay.run(self.path, port, command, start_seconds)),
            daemon=True,
        )
        thread.start()
        self.addCleanup(self.release, thread)
        return thread, results

    def release(self, thread):
        """Limpieza: si la prueba falló a medias, el hijo recibe la orden de terminar."""
        try:
            with open(self.flag, "w", encoding="utf-8"):
                pass
        except OSError:
            pass
        thread.join(10)

    def stop(self, thread):
        with open(self.flag, "w", encoding="utf-8"):
            pass
        thread.join(10)
        self.assertFalse(thread.is_alive())

    def wait_for_socket(self):
        deadline = time.monotonic() + 10
        while not os.path.exists(self.path) and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertTrue(os.path.exists(self.path))

    def wait_for_connections(self, fake, count):
        """Espera a que el servidor simulado haya aceptado `count` conexiones; devuelve el total."""
        deadline = time.monotonic() + 10
        while len(fake._connections) < count and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertGreaterEqual(len(fake._connections), count)
        return len(fake._connections)

    def test_bridges_the_unix_socket_to_the_server(self):
        with FakeOpenRGB([make_controller()]) as fake:
            thread, results = self.start(fake.port)
            self.wait_for_socket()
            self.assertEqual(stat.S_IMODE(os.stat(self.path).st_mode), 0o600)
            with Client(self.path, timeout=5.0) as client:
                self.assertEqual(client.handshake(), 3)
                controllers = client.read_all()
                self.assertEqual([item.name for item in controllers], ["Teclado de prueba"])
            self.stop(thread)
        self.assertEqual(results, [0])
        self.assertFalse(os.path.exists(self.path))

    def test_serves_several_clients_one_after_another(self):
        with FakeOpenRGB([make_controller()]) as fake:
            thread, _ = self.start(fake.port)
            self.wait_for_socket()
            for _ in range(3):
                with Client(self.path, timeout=5.0) as client:
                    self.assertEqual(client.handshake(), 3)
            self.stop(thread)

    def orphan_socket(self):
        """Socket Unix sin dueño: enlazado y cerrado sin atender (resto de una caída)."""
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as stale:
            stale.bind(self.path)
        self.assertTrue(stat.S_ISSOCK(os.lstat(self.path).st_mode))
        return relay.socket_identity(self.path)

    def real_relay(self, port):
        """El `relay.py` real como proceso aparte (así corre en la caja de arena)."""
        process = subprocess.Popen(  # noqa: S603 - argv fijo, programa y auxiliar propios
            [
                sys.executable, "-I", "-B", relay.__file__, self.path, str(port), "--",
                sys.executable, "-I", "-B", "-c", WAIT_FOR_FILE, self.flag,
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            start_new_session=True,
        )
        self.addCleanup(process.stderr.close)
        self.addCleanup(process.wait)  # recoge DESPUÉS de `kill_group` (orden inverso)
        self.addCleanup(kill_group, process)
        self.addCleanup(self.touch_flag)
        return process

    def touch_flag(self):
        try:
            with open(self.flag, "w", encoding="utf-8"):
                pass
        except OSError:
            pass

    def test_orphan_socket_is_replaced(self):
        self.orphan_socket()
        with FakeOpenRGB([make_controller()]) as fake:
            thread, results = self.start(fake.port)
            self.wait_for_connections_ready()
            with Client(self.path, timeout=5.0) as client:
                self.assertEqual(client.handshake(), 3)
            self.stop(thread)
        self.assertEqual(results, [0])

    def wait_for_connections_ready(self):
        """Espera a que el relé atienda: un cliente consigue conectar."""
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            try:
                probe.connect(self.path)
                return
            except OSError:
                time.sleep(0.05)
            finally:
                probe.close()
        self.fail("el relé no atiende")

    def test_a_regular_file_on_the_socket_path_is_never_deleted(self):
        with open(self.path, "w", encoding="utf-8") as handle:
            handle.write("datos ajenos")
        with FakeOpenRGB([make_controller()]) as fake:
            thread, results = self.start(fake.port)
            thread.join(15)
            self.assertFalse(thread.is_alive())
        self.assertEqual(results, [1])
        self.assertTrue(stat.S_ISREG(os.lstat(self.path).st_mode))
        with open(self.path, encoding="utf-8") as handle:
            self.assertEqual(handle.read(), "datos ajenos")

    def test_a_symlink_on_the_socket_path_is_never_deleted(self):
        target = os.path.join(self.directory, "ajeno")
        with open(target, "w", encoding="utf-8") as handle:
            handle.write("datos ajenos")
        os.symlink(target, self.path)
        with FakeOpenRGB([make_controller()]) as fake:
            thread, results = self.start(fake.port)
            thread.join(15)
            self.assertFalse(thread.is_alive())
        self.assertEqual(results, [1])
        self.assertTrue(os.path.islink(self.path))
        self.assertEqual(os.readlink(self.path), target)
        with open(target, encoding="utf-8") as handle:
            self.assertEqual(handle.read(), "datos ajenos")

    def test_a_live_socket_on_the_path_is_not_taken_over(self):
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as alive:
            alive.bind(self.path)
            alive.listen(1)
            identity = relay.socket_identity(self.path)
            with FakeOpenRGB([make_controller()]) as fake:
                thread, results = self.start(fake.port)
                thread.join(15)
                self.assertFalse(thread.is_alive())
            self.assertEqual(results, [1])
            self.assertEqual(relay.socket_identity(self.path), identity)
            probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            self.addCleanup(probe.close)
            probe.connect(self.path)

    def test_the_real_relay_keeps_a_foreign_file(self):
        # Prueba con el relay.py real: el archivo ajeno sigue ahí, intacto, y el
        # proceso sale con error sin haberlo borrado.
        with open(self.path, "w", encoding="utf-8") as handle:
            handle.write("datos ajenos")
        with FakeOpenRGB([make_controller()]) as fake:
            process = self.real_relay(fake.port)
            self.assertEqual(process.wait(20), 1)
        self.assertIn(b"ocupada", process.stderr.read())
        with open(self.path, encoding="utf-8") as handle:
            self.assertEqual(handle.read(), "datos ajenos")

    def test_the_real_relay_replaces_an_orphan_socket_and_removes_only_its_own(self):
        self.orphan_socket()
        with FakeOpenRGB([make_controller()]) as fake:
            process = self.real_relay(fake.port)
            self.wait_for_connections_ready()
            with Client(self.path, timeout=5.0) as client:
                self.assertEqual(client.handshake(), 3)
            self.touch_flag()
            self.assertEqual(process.wait(20), 0)
        self.assertFalse(os.path.lexists(self.path))

    def test_the_real_relay_does_not_delete_a_file_that_replaced_its_socket(self):
        with FakeOpenRGB([make_controller()]) as fake:
            process = self.real_relay(fake.port)
            self.wait_for_connections_ready()
            # Alguien sustituye el socket por un archivo suyo mientras el relé corre.
            os.unlink(self.path)
            with open(self.path, "w", encoding="utf-8") as handle:
                handle.write("datos ajenos")
            self.touch_flag()
            # El hijo termina bien y el relé sale con 0: solo falta su socket,
            # que ya no está, y no por eso falla ni toca el archivo ajeno.
            self.assertEqual(process.wait(20), 0)
        self.assertTrue(stat.S_ISREG(os.lstat(self.path).st_mode))
        with open(self.path, encoding="utf-8") as handle:
            self.assertEqual(handle.read(), "datos ajenos")

    def test_claim_socket_path_only_frees_what_nobody_serves(self):
        self.assertTrue(relay.claim_socket_path(self.path))  # no existe
        self.orphan_socket()
        self.assertTrue(relay.claim_socket_path(self.path))
        self.assertFalse(os.path.lexists(self.path))
        with open(self.path, "w", encoding="utf-8"):
            pass
        self.assertFalse(relay.claim_socket_path(self.path))
        self.assertTrue(os.path.exists(self.path))
        self.assertIsNone(relay.socket_identity(self.path))
        os.unlink(self.path)

    def test_unlink_if_same_checks_the_identity(self):
        identity = self.orphan_socket()
        os.unlink(self.path)
        with open(self.path, "w", encoding="utf-8"):
            pass
        self.assertFalse(relay.unlink_if_same(self.path, identity))
        self.assertTrue(os.path.exists(self.path))
        os.unlink(self.path)
        self.orphan_socket()
        self.assertFalse(relay.unlink_if_same(self.path, None))
        self.assertTrue(relay.unlink_if_same(self.path, relay.socket_identity(self.path)))
        self.assertFalse(os.path.lexists(self.path))

    def test_peer_credentials_are_checked(self):
        left, right = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
        self.addCleanup(left.close)
        self.addCleanup(right.close)
        self.assertTrue(relay.peer_allowed(left))
        self.assertTrue(relay.peer_allowed(left, uid=os.getuid()))
        self.assertFalse(relay.peer_allowed(left, uid=os.getuid() + 1))
        right.close()
        # Un socket ya cerrado no tiene credenciales legibles: se rechaza.
        left.close()
        self.assertFalse(relay.peer_allowed(left))

    def test_connection_from_another_uid_is_dropped(self):
        with FakeOpenRGB([make_controller()]) as fake:
            thread, _ = self.start(fake.port)
            self.wait_for_socket()
            # Línea base: el socket existe, así que el sondeo de arranque del
            # relé (una única conexión, que cierra) ya ha llegado al servidor.
            baseline = self.wait_for_connections(fake, 1)
            # El relé compara el uid del cliente con el suyo: si el suyo fuese
            # otro, el cliente (este mismo proceso) sería un extraño.
            with mock.patch.object(os, "getuid", return_value=os.getuid() + 1):
                stranger = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                self.addCleanup(stranger.close)
                stranger.settimeout(5)
                deadline = time.monotonic() + 5
                while True:
                    try:
                        stranger.connect(self.path)
                        break
                    except ConnectionRefusedError:  # bind() hecho, listen() aún no
                        if time.monotonic() > deadline:
                            raise
                        time.sleep(0.02)
                try:
                    stranger.sendall(b"ORGB")
                    received = stranger.recv(16)
                except (BrokenPipeError, ConnectionResetError):
                    received = b""
            # El relé cierra la conexión de inmediato (EOF). Si la atendiera,
            # recv() esperaría hasta el plazo y fallaría con socket.timeout.
            self.assertEqual(received, b"")
            # No ha llegado ni un solo byte del extraño...
            self.assertEqual(bytes(fake.received), b"")
            # Con su propio uid sí se atiende.
            with Client(self.path, timeout=5.0) as client:
                self.assertEqual(client.handshake(), 3)
            self.assertNotEqual(bytes(fake.received), b"")
            # ...ni se ha abierto ninguna conexión con el servidor por él: el
            # servidor acepta en orden, así que, cuando el cliente legítimo ya
            # ha completado el saludo, cualquier conexión anterior (la del
            # extraño, de haberse abierto aunque no enviase nada) ya contaría.
            self.assertEqual(len(fake._connections), baseline + 1)
            self.stop(thread)

    def test_gives_up_when_the_server_never_listens(self):
        with closed_port() as port:
            code = relay.run(
                self.path,
                port,
                [sys.executable, "-I", "-B", "-c", HANG],
                start_seconds=0.5,
            )
        self.assertEqual(code, 1)
        self.assertFalse(os.path.exists(self.path))

    def test_child_that_dies_is_an_error(self):
        with closed_port() as port:
            code = relay.run(
                self.path, port, [sys.executable, "-I", "-B", "-c", "raise SystemExit(3)"], start_seconds=5
            )
        self.assertEqual(code, 1)

    def test_stop_kills_the_whole_process_group(self):
        child, (child_pid, grand_pid) = spawn_tree(self, self.directory, "wait")
        self.assertTrue(process_alive(grand_pid))
        relay._stop(child)
        self.assertTrue(wait_until_gone(child_pid))
        self.assertTrue(wait_until_gone(grand_pid))

    def test_stop_escalates_when_the_child_ignores_sigterm(self):
        child, (child_pid, grand_pid) = spawn_tree(self, self.directory, "ignore")
        with mock.patch.object(relay, "STOP_SECONDS", 0.3):
            relay._stop(child)
        self.assertTrue(wait_until_gone(child_pid))
        self.assertTrue(wait_until_gone(grand_pid))

    def test_stop_reaches_a_grandchild_that_outlived_its_parent(self):
        child, (_child_pid, grand_pid) = spawn_tree(self, self.directory, "exit")
        # El hijo ya terminó, pero NO se recoge: así su número de grupo sigue
        # reservado y el nieto, que sigue en ese grupo, recibe la señal.
        self.assertTrue(relay.wait_exit(child, 10))
        self.assertIsNone(child.returncode)
        self.assertTrue(process_alive(grand_pid))
        relay._stop(child)
        self.assertTrue(wait_until_gone(grand_pid))
        self.assertIsNotNone(child.returncode)

    def test_the_signal_goes_out_before_the_child_is_reaped(self):
        child, _ = spawn_tree(self, self.directory, "exit")
        self.assertTrue(relay.wait_exit(child, 10))
        order = []
        real_killpg, real_wait = os.killpg, child.wait

        def killpg(pid, number):
            order.append(("killpg", pid, number, child.returncode))
            real_killpg(pid, number)

        def wait(*args, **kwargs):
            order.append(("wait",))
            return real_wait(*args, **kwargs)

        with mock.patch.object(os, "killpg", killpg), mock.patch.object(child, "wait", wait):
            relay.stop_group(child, 0.1)
        self.assertEqual(order[0], ("killpg", child.pid, signal.SIGKILL, None))
        self.assertEqual(order[-1], ("wait",))

    def test_no_signal_is_sent_to_a_group_once_the_child_is_reaped(self):
        child, _ = spawn_tree(self, self.directory, "exit")
        self.assertTrue(relay.wait_exit(child, 10))
        relay.stop_group(child, 0.1)  # recoge al hijo
        self.assertIsNotNone(child.returncode)
        with mock.patch.object(os, "killpg") as killpg:
            relay.signal_group(child, signal.SIGKILL)
            relay.stop_group(child, 0.1)
        killpg.assert_not_called()

    def test_kill_group_cleanup_signals_before_reaping(self):
        # El líder ya terminó y no se recogió: la limpieza de las pruebas no lo
        # recoge antes (`poll()`) ni se salta la señal, así que el nieto muere.
        child, (_, grand_pid) = spawn_tree(self, self.directory, "exit")
        self.assertTrue(relay.wait_exit(child, 10))
        self.assertIsNone(child.returncode)
        self.assertTrue(process_alive(grand_pid))
        kill_group(child)
        self.assertTrue(wait_until_gone(grand_pid))
        self.assertIsNone(child.returncode)  # recoger es cosa del `wait` posterior

    def test_kill_group_cleanup_sends_nothing_once_the_leader_is_reaped(self):
        child, _ = spawn_tree(self, self.directory, "exit")
        self.assertTrue(relay.wait_exit(child, 10))
        child.wait()
        with mock.patch.object(os, "killpg") as killpg:
            kill_group(child)
        killpg.assert_not_called()

    def start_helper(self):
        """Auxiliar de la prueba (HELPER_SLEEPER); devuelve (Popen, pid que él mismo escribió)."""
        pidfile = os.path.join(self.directory, "helper.pid")
        helper = subprocess.Popen(  # noqa: S603 - argv fijo con el intérprete de la prueba, sin shell
            [sys.executable, "-I", "-B", "-c", HELPER_SLEEPER, pidfile],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        self.addCleanup(helper.wait)
        self.addCleanup(helper.kill)
        return helper, wait_for_pid(pidfile)

    def test_cleanup_by_pid_goes_through_a_pidfd_never_a_bare_pid(self):
        _, pid = self.start_helper()
        case = CleanupRecorder()
        watch_pid(case, pid)
        self.assertEqual(len(case.cleanups), 1)
        self.assertTrue(process_alive(pid))
        with mock.patch.object(os, "kill") as bare_kill:
            case.run()
        bare_kill.assert_not_called()
        self.assertTrue(wait_until_gone(pid))

    def test_cleanup_by_pid_is_harmless_once_the_helper_is_gone(self):
        helper, pid = self.start_helper()
        case = CleanupRecorder()
        watch_pid(case, pid)
        self.assertEqual(len(case.cleanups), 1)
        fd = case.cleanups[0][1][0]
        helper.kill()
        helper.wait()  # recogido: su número queda libre, el pidfd sigue siendo suyo
        with (
            mock.patch.object(os, "kill") as bare_kill,
            mock.patch.object(signal, "pidfd_send_signal", wraps=signal.pidfd_send_signal) as sent,
            mock.patch.object(os, "close", wraps=os.close) as closed,
        ):
            case.run()  # no lanza aunque el proceso ya no exista
        bare_kill.assert_not_called()
        sent.assert_any_call(fd, signal.SIGKILL)  # solo por su pidfd
        closed.assert_any_call(fd)  # y lo cierra

    def test_cleanup_by_pid_registers_nothing_for_a_reused_pid(self):
        _, pid = self.start_helper()
        # El pid existe, pero con otra hora de arranque que la que escribió el
        # auxiliar: es lo que verían la limpieza si el número se hubiera
        # reutilizado entre leer el archivo y abrir el pidfd.
        case = CleanupRecorder()
        before = len(os.listdir("/proc/self/fd"))
        with mock.patch.dict(support._STARTED, {pid: "0"}):
            watch_pid(case, pid)
        self.assertEqual(case.cleanups, [])
        self.assertEqual(len(os.listdir("/proc/self/fd")), before)  # no deja el pidfd abierto
        self.assertTrue(process_alive(pid))

    def spawn_relay(self, port, *child_args):
        command = [
            sys.executable, "-I", "-B", relay.__file__, self.path, str(port), "--",
            sys.executable, "-I", "-B", "-c", *child_args,
        ]  # fmt: skip
        process = subprocess.Popen(  # noqa: S603 - argv fijo con el intérprete de la prueba, sin shell
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        self.addCleanup(process.wait)
        self.addCleanup(kill_group, process)
        return process

    def test_child_dies_with_the_relay_even_if_it_is_killed(self):
        pidfile = os.path.join(self.directory, "child.pid")
        with closed_port() as port:
            process = self.spawn_relay(port, HELPER_SLEEPER, pidfile)
            pid = wait_for_pid(pidfile)
            watch_pid(self, pid)
            self.assertTrue(process_alive(pid))
            process.kill()  # sin limpieza: no corre ningún finally del relé
            process.wait(10)
            self.assertTrue(wait_until_gone(pid), "el hijo quedó huérfano")

    def test_sigterm_leaves_no_child_or_grandchild(self):
        child_file = os.path.join(self.directory, "child.pid")
        grand_file = os.path.join(self.directory, "grand.pid")
        with closed_port() as port:
            process = self.spawn_relay(port, HELPER_TREE, child_file, HELPER_SLEEPER, grand_file, "wait")
            pids = (wait_for_pid(child_file), wait_for_pid(grand_file))
            for pid in pids:
                watch_pid(self, pid)
            process.send_signal(signal.SIGTERM)
            self.assertEqual(process.wait(10), 0)
            for pid in pids:
                self.assertTrue(wait_until_gone(pid), "quedó un proceso huérfano")

    def test_grandchild_dies_with_the_relay_even_if_it_is_killed(self):
        child_file = os.path.join(self.directory, "child.pid")
        grand_file = os.path.join(self.directory, "grand.pid")
        with closed_port() as port:
            process = self.spawn_relay(port, HELPER_TREE, child_file, HELPER_SLEEPER, grand_file, "wait")
            pids = (wait_for_pid(child_file), wait_for_pid(grand_file))
            for pid in pids:
                watch_pid(self, pid)
                self.assertTrue(process_alive(pid))
            process.kill()  # sin limpieza: no corre ningún finally del relé
            process.wait(10)
            for pid in pids:
                self.assertTrue(wait_until_gone(pid), "quedó un proceso huérfano")

    def test_more_signals_during_the_stop_do_not_interrupt_it(self):
        child_file = os.path.join(self.directory, "child.pid")
        grand_file = os.path.join(self.directory, "grand.pid")
        with closed_port() as port:
            # El hijo ignora SIGTERM: la parada espera STOP_SECONDS antes del SIGKILL.
            process = self.spawn_relay(port, HELPER_TREE, child_file, HELPER_SLEEPER, grand_file, "ignore")
            pids = (wait_for_pid(child_file), wait_for_pid(grand_file))
            for pid in pids:
                watch_pid(self, pid)
            process.send_signal(signal.SIGTERM)
            time.sleep(0.8)  # el relé ya está parando al hijo que ignora SIGTERM
            self.assertTrue(process_alive(pids[0]))
            for number in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP, signal.SIGTERM):
                process.send_signal(number)
                time.sleep(0.1)
            self.assertEqual(process.wait(15), 0)
            for pid in pids:
                self.assertTrue(wait_until_gone(pid), "la segunda señal dejó un proceso huérfano")

    def spawn_guarded_tree(self, mode):
        """Guardián real con un hijo que lanza un nieto (`HELPER_TREE`); devuelve (guardián, pids)."""
        child_file = os.path.join(self.directory, "child.pid")
        grand_file = os.path.join(self.directory, "grand.pid")
        command = [sys.executable, "-I", "-B", "-c", HELPER_TREE, child_file, HELPER_SLEEPER, grand_file, mode]
        guardian, lifeline = relay.spawn_guarded(command, stderr=subprocess.DEVNULL)
        self.addCleanup(guardian.wait)
        self.addCleanup(kill_group, guardian)
        self.addCleanup(self.close_quietly, lifeline)
        pids = (wait_for_pid(child_file), wait_for_pid(grand_file))
        for pid in pids:
            watch_pid(self, pid)
        return guardian, lifeline, pids

    @staticmethod
    def close_quietly(fd):
        try:
            os.close(fd)
        except OSError:
            pass

    def test_guardian_kills_the_group_when_the_launcher_goes_away(self):
        guardian, lifeline, pids = self.spawn_guarded_tree("wait")
        for pid in pids:
            self.assertTrue(process_alive(pid))
        os.close(lifeline)  # es lo que hace el núcleo si el relé muere por SIGKILL
        self.assertEqual(guardian.wait(10), 1)
        for pid in pids:
            self.assertTrue(wait_until_gone(pid), "quedó un proceso huérfano")

    def test_child_dies_when_the_guardian_is_killed(self):
        # El guardián muere de golpe (kill -9, falta de memoria, escalada de
        # quien lo para) mientras el lanzador sigue vivo: su `lifeline` abierto
        # no avisa a nadie, así que solo `setpriv --pdeathsig KILL` mata al hijo.
        # El nieto queda fuera del alcance (en producción lo cubre bwrap); la
        # limpieza de la prueba lo mata.
        guardian, _, (child_pid, grand_pid) = self.spawn_guarded_tree("wait")
        self.assertTrue(process_alive(child_pid))
        self.assertTrue(process_alive(grand_pid))
        guardian.kill()
        guardian.wait(10)
        self.assertTrue(wait_until_gone(child_pid), "el hijo sobrevivió a la muerte del guardián")

    def test_child_dies_when_a_slow_stop_escalates_to_sigkill(self):
        # `_stop` escala a SIGKILL sobre el guardián si su parada pasa del margen;
        # el hijo ignora SIGTERM y el guardián no llega a limpiar.
        guardian, _, (child_pid, _) = self.spawn_guarded_tree("ignore")
        with mock.patch.object(relay, "STOP_SECONDS", 0.0), mock.patch.object(relay, "GUARD_MARGIN", 0.0):
            relay._stop(guardian, guarded=True)
        self.assertTrue(wait_until_gone(child_pid), "el hijo sobrevivió a la escalada a SIGKILL")

    def test_guardian_runs_the_command_under_pdeathsig_kill(self):
        report = os.path.join(self.directory, "pdeathsig")
        script = (
            "import ctypes, sys\n"
            "value = ctypes.c_int(-1)\n"
            "ctypes.CDLL(None).prctl(2, ctypes.byref(value))\n"  # PR_GET_PDEATHSIG
            "with open(sys.argv[1], 'w') as handle:\n"
            "    handle.write(str(value.value))\n"
        )
        guardian, lifeline = relay.spawn_guarded([sys.executable, "-I", "-B", "-c", script, report])
        self.addCleanup(guardian.wait)
        self.addCleanup(self.close_quietly, lifeline)
        self.assertEqual(guardian.wait(10), 0)
        with open(report, encoding="utf-8") as handle:
            self.assertEqual(handle.read(), str(int(signal.SIGKILL)))

    def test_guardian_kills_what_a_finished_child_left_behind(self):
        guardian, _, (_, grand_pid) = self.spawn_guarded_tree("exit")
        self.assertEqual(guardian.wait(10), 0)
        self.assertTrue(wait_until_gone(grand_pid))

    def test_stopping_a_guardian_reaches_a_child_that_ignores_sigterm(self):
        guardian, _, pids = self.spawn_guarded_tree("ignore")
        relay._stop(guardian, guarded=True)
        for pid in pids:
            self.assertTrue(wait_until_gone(pid), "quedó un proceso huérfano")

    def test_guardian_reports_the_exit_code_of_the_child(self):
        cases = (
            ("raise SystemExit(3)", 3),
            ("import os, signal; os.kill(os.getpid(), signal.SIGKILL)", 128 + signal.SIGKILL),
        )
        for script, expected in cases:
            guardian, lifeline = relay.spawn_guarded([sys.executable, "-I", "-B", "-c", script])
            self.addCleanup(guardian.wait)
            self.addCleanup(self.close_quietly, lifeline)
            self.assertEqual(guardian.wait(10), expected, script)

    def test_guardian_reports_a_command_that_cannot_start(self):
        guardian, lifeline = relay.spawn_guarded(["/nonexistent/openrgb"], stderr=subprocess.PIPE)
        self.addCleanup(guardian.wait)
        self.addCleanup(guardian.stderr.close)
        self.addCleanup(self.close_quietly, lifeline)
        # Es `setpriv` quien no consigue ejecutarla: falla con su código y avisa por stderr.
        self.assertNotEqual(guardian.wait(10), 0)
        self.assertIn(b"/nonexistent/openrgb", guardian.stderr.read())

    def test_arguments_are_validated(self):
        cases = (
            [],
            ["--guard"],
            ["--guard", "x", "--", "true"],
            ["--guard", "5"],
            ["--guard", "5", "--"],  # sin orden
            ["--guard", "2", "--", "true"],  # no puede ser stdin/stdout/stderr
            ["sdk.sock", "6742", "--", "x"],  # ruta relativa
            [self.path, "6742", "x", "y"],  # falta «--»
            [self.path, "no", "--", "x"],
            [self.path, "0", "--", "x"],
            [self.path, "70000", "--", "x"],
            [self.path, "6742", "--"],  # sin orden
        )
        for argv in cases:
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                self.assertEqual(relay.main(argv), 2, argv)
            self.assertNotEqual(err.getvalue(), "")


if __name__ == "__main__":
    unittest.main()
