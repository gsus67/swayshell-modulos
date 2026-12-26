# SPDX-License-Identifier: GPL-3.0-or-later
"""Relé que corre dentro de la caja de arena: socket Unix privado -> OpenRGB.

Se ejecuta con `python3 -I -B relay.py <socket> <puerto> -- <orden>` dentro de
bubblewrap y en el espacio de red propio de la caja. OpenRGB solo escucha en
el 127.0.0.1 de ese espacio, que ningún otro usuario del equipo puede alcanzar;
lo único que sale al exterior es un socket Unix (modo 0600) en una carpeta 0700
del usuario. Así el servidor del SDK, que no tiene autenticación, solo atiende
a quien pueda abrir ese socket: el propio usuario.

Solo biblioteca estándar y sin importar nada del paquete: se lanza como
archivo suelto. El mismo archivo, con `--guard <fd> -- <orden>`, es el
guardián que usan el relé y el supervisor (`spawn_guarded`): si muere quien
lo lanzó, mata la orden y su grupo. La orden se ejecuta con
`setpriv --pdeathsig KILL`, así que el núcleo la mata también si muere el
guardián (salvo entre el `fork` y el `prctl`), pero no a sus descendientes.
Estos solo los cubre, en producción, la caja de arena (`--unshare-pid` y
`--die-with-parent`); el alcance exacto está en `spawn_guarded`.
"""

import os
import select
import signal
import socket
import stat
import struct
import subprocess
import sys
import threading
import time

HOST = "127.0.0.1"
SETPRIV = "/usr/bin/setpriv"
START_SECONDS = 15.0
STOP_SECONDS = 3.0
# Margen extra al parar a un guardián: espera a su propio hijo STOP_SECONDS
# antes de escalar a SIGKILL.
GUARD_MARGIN = 2.0
GUARD_POLL = 0.1
CONNECT_SECONDS = 5.0
MAX_CLIENTS = 8
CHUNK = 65536


class StopFlag:
    """Petición de parada: el manejador de señales solo levanta la bandera.

    Las señales que se enganchan aquí (SIGTERM, SIGINT y SIGHUP) no lanzan
    excepciones, así que no interrumpen el código de parada (matar al hijo y a
    su grupo). SIGKILL no se puede manejar y sí lo interrumpiría.
    """

    def __init__(self):
        self.requested = False

    def request(self, *_):
        self.requested = True


def peer_allowed(client, uid=None):
    """El otro extremo del socket Unix es un proceso del usuario (SO_PEERCRED).

    Defensa en profundidad: además de los permisos 0700/0600 del socket y de su
    carpeta, solo se atiende a procesos con el mismo uid. Si no se pueden leer
    las credenciales, se rechaza.
    """
    uid = os.getuid() if uid is None else uid
    try:
        raw = client.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
        return struct.unpack("3i", raw)[1] == uid
    except (OSError, struct.error):
        return False


def _pump(source, target):
    """Copia datos en un sentido; al terminar corta los dos sentidos."""
    try:
        while True:
            data = source.recv(CHUNK)
            if not data:
                break
            target.sendall(data)
    except OSError:
        pass
    finally:
        for sock in (source, target):
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass


def _bridge(client, port):
    try:
        upstream = socket.create_connection((HOST, port), timeout=CONNECT_SECONDS)
    except OSError:
        client.close()
        return
    upstream.settimeout(None)
    client.settimeout(None)
    back = threading.Thread(target=_pump, args=(upstream, client), daemon=True)
    back.start()
    _pump(client, upstream)
    back.join()
    client.close()
    upstream.close()


def _serve_client(client, port, slots):
    try:
        _bridge(client, port)
    finally:
        slots.release()


def _upstream_open(port):
    try:
        with socket.create_connection((HOST, port), timeout=0.3):
            return True
    except OSError:
        return False


def exit_status(child):
    """Código de salida del hijo si ya terminó, o None si sigue en marcha.

    No recoge al hijo (`WNOWAIT`): mientras no se recoja, su número de proceso
    y de grupo siguen reservados y `signal_group` no puede alcanzar a un grupo
    ajeno que haya reutilizado ese número. Quien llame a esto debe recoger al
    hijo después con `child.wait()`, y solo tras haber enviado las señales.
    """
    if child.returncode is not None:
        return child.returncode
    try:
        info = os.waitid(os.P_PID, child.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT)
    except ChildProcessError:
        # Alguien lo recogió ya (no debería ocurrir): `poll` lo deja anotado
        # y `signal_group` deja de enviarle señales.
        code = child.poll()
        return -1 if code is None else code
    if info is None:
        return None
    return info.si_status if info.si_code == os.CLD_EXITED else 128 + info.si_status


def wait_exit(child, seconds):
    """Espera hasta `seconds` a que el hijo termine, sin recogerlo. True si terminó."""
    deadline = time.monotonic() + seconds
    while exit_status(child) is None:
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.02)
    return True


def signal_group(child, number):
    """Envía la señal a todo el grupo del hijo (los miembros que sigan en él).

    Solo mientras el hijo no se haya recogido: el grupo lleva su número y, una
    vez recogido el hijo, ese número queda libre en cuanto no queda ningún
    miembro y puede ser el de otro grupo del usuario. Por eso la señal se envía
    siempre antes de `child.wait()`: un hijo ya terminado pero sin recoger
    sigue reservando el número, y un nieto vivo en su grupo recibe la señal.
    """
    if child.returncode is not None:
        return
    try:
        os.killpg(child.pid, number)
    except (ProcessLookupError, PermissionError):
        pass


def stop_group(child, grace):
    """Para al hijo: SIGTERM a su grupo y, pasado `grace`, SIGKILL a ese grupo.

    El SIGKILL final se envía antes de recoger al hijo, tanto si terminó con
    el SIGTERM como si ya había terminado solo: los nietos que sigan en su
    grupo mueren con él.
    """
    if exit_status(child) is None:
        signal_group(child, signal.SIGTERM)
        wait_exit(child, grace)
    signal_group(child, signal.SIGKILL)
    child.wait()


def _stop(child, guarded=False):
    """Para al hijo con `stop_group` y el plazo `STOP_SECONDS`.

    Solo alcanza al grupo de `child`; el alcance completo (qué ocurre con los
    descendientes que salgan de ese grupo) está en `spawn_guarded`.

    Con `guarded`, el hijo es un guardián (ver `guard`): él mismo para a su
    hijo, que va en otro grupo, y necesita más margen antes del SIGKILL final.
    Si el guardián no termina en ese margen, el SIGKILL final lo mata sin que
    pueda limpiar: a su hijo lo mata entonces `setpriv --pdeathsig KILL`, pero
    no a los descendientes de este.
    """
    stop_group(child, STOP_SECONDS + (GUARD_MARGIN if guarded else 0.0))


def socket_identity(path):
    """(dispositivo, inodo) del socket Unix en `path`, o None si no hay uno ahí.

    No sigue enlaces simbólicos: un enlace o un archivo cualquiera no cuentan.
    """
    try:
        info = os.lstat(path)
    except OSError:
        return None
    if not stat.S_ISSOCK(info.st_mode):
        return None
    return (info.st_dev, info.st_ino)


def unlink_if_same(path, identity):
    """Borra `path` solo si sigue siendo el socket `identity` (el que se vio crear).

    Alcance: la comprobación y el `unlink` no son atómicos; queda una ventana
    mínima en la que otro proceso del usuario podría sustituir el socket.
    """
    if identity is None or socket_identity(path) != identity:
        return False
    try:
        os.unlink(path)
    except OSError:
        return False
    return True


def claim_socket_path(path):
    """Deja libre `path` para un `bind`, sin tocar nada que no sea un socket sin dueño.

    Devuelve True si `path` no existe o era un socket Unix al que nadie
    atiende (se retira). Devuelve False si hay otra cosa (un archivo que no
    es un socket, un enlace, un socket vivo o uno que no se puede sondear):
    queda intacta. Alcance: entre el sondeo y el `unlink` queda una ventana
    mínima (el inodo se vuelve a comprobar justo antes de borrar).
    """
    before = socket_identity(path)
    if before is None:
        return not os.path.lexists(path)
    probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        probe.settimeout(0.3)
        probe.connect(path)
        return False  # alguien lo atiende
    except FileNotFoundError:
        return True
    except ConnectionRefusedError:
        pass  # socket huérfano de una ejecución anterior
    except OSError:
        return False
    finally:
        probe.close()
    unlink_if_same(path, before)
    return not os.path.lexists(path)


def _self_command(*arguments):
    """Orden para ejecutar este mismo archivo como proceso suelto."""
    return [sys.executable or "/usr/bin/python3", "-I", "-B", os.path.abspath(__file__), *arguments]


def spawn_guarded(command, **options):
    """Lanza `command` tras un guardián que lo mata, con su grupo, si morimos.

    Devuelve `(guardián, extremo)`. El guardián es un proceso hijo, en su
    propio grupo, que ejecuta `command` en otro grupo y vigila una tubería
    cuyo único extremo de escritura (`extremo`) tiene este proceso. Si este
    proceso muere por cualquier causa (también SIGKILL), el núcleo cierra la
    tubería y el guardián, que la sondea cada `GUARD_POLL`, mata el grupo de
    `command` poco después. Si es el guardián quien muere de golpe (SIGKILL, falta de memoria,
    la escalada de `_stop`), el núcleo mata a `command` por
    `setpriv --pdeathsig KILL` (ver `guard`); a sus descendientes, no. No usa
    `preexec_fn`, que no es seguro con hilos. Se para con
    `_stop(guardián, guarded=True)` y después se cierra `extremo`.

    Alcance: con el guardián vivo, el grupo de `command`; si el guardián muere
    de golpe, solo `command`. Un descendiente que cree su propia sesión o
    grupo (`setsid`, `setpgid`), o que sobreviva a esa muerte abrupta, escapa;
    en producción lo cubre la caja de arena (`--unshare-pid` y
    `--die-with-parent`), no este mecanismo. Además, entre el `fork` con el
    que el guardián lanza `command` y el `prctl` de `setpriv` la muerte
    abrupta del guardián no alcanza a `command`.
    """
    read_end, write_end = os.pipe()
    argv = _self_command("--guard", str(read_end), "--", *command)
    try:
        guardian = subprocess.Popen(  # noqa: S603 - orden fija armada por el supervisor, sin shell
            argv,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            close_fds=True,
            pass_fds=(read_end,),
            start_new_session=True,
            **options,
        )
    except BaseException:
        os.close(write_end)
        raise
    finally:
        os.close(read_end)
    return guardian, write_end


def guard(fd, command):
    """Modo guardián: ejecuta `command` en su propio grupo y mata ese grupo al acabar.

    Si `command` termina solo, termina con su código y mata con SIGKILL lo que
    quede en su grupo. Si se cierra el otro extremo de `fd` (murió quien nos
    lanzó) mata su grupo con SIGKILL y termina con 1; con SIGTERM, SIGINT o
    SIGHUP lo para con gracia (`_stop`) y termina con 0. Solo actúa sobre el
    grupo de `command`: el alcance completo está en `spawn_guarded`.

    El guardián mismo puede morir sin limpiar (SIGKILL, el OOM, la escalada de
    quien lo para). Para ese caso `command` se lanza con
    `setpriv --pdeathsig KILL --`: el núcleo le envía SIGKILL cuando muere el
    guardián. Eso cubre a `command`, no a sus descendientes, y deja sin cubrir
    el instante entre el `fork` y el `prctl` de `setpriv` (ver el alcance en
    `spawn_guarded`).
    """
    stop = StopFlag()
    for number in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        signal.signal(number, stop.request)
    try:
        child = subprocess.Popen(  # noqa: S603 - orden fija armada por el supervisor, sin shell
            [SETPRIV, "--pdeathsig", "KILL", "--", *command],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            close_fds=True,
            process_group=0,
        )
    except OSError as error:
        sys.stderr.write("no se pudo lanzar la orden: %s\n" % error.strerror)
        return 127
    launcher_died = False
    # Sin `poll()`: no se recoge al hijo hasta haber enviado las señales.
    while exit_status(child) is None and not stop.requested:
        if select.select([fd], [], [], GUARD_POLL)[0]:
            launcher_died = True  # el lanzador nunca escribe: solo puede ser EOF
            break
    if launcher_died:
        signal_group(child, signal.SIGKILL)
        child.wait()
        code = 1
    elif stop.requested:
        _stop(child)
        code = 0
    else:
        signal_group(child, signal.SIGKILL)  # nietos que sobrevivan a su padre
        child.wait()
        code = child.returncode
        code = code if code >= 0 else 128 - code
    return code


def run(path, port, command, start_seconds=START_SECONDS, stop=None):
    """Lanza `command` (OpenRGB), espera a su puerto y atiende el socket Unix.

    Devuelve el código de salida: 0 si el hijo terminó bien o se pidió parar
    con `stop`, 1 si no llegó a escuchar a tiempo, terminó con error o la ruta
    del socket está ocupada por algo que no es un socket huérfano (que queda
    intacto: ver `claim_socket_path`). El hijo
    va tras un guardián (`spawn_guarded`): si el relé cae sin limpiar, el
    guardián mata el grupo del hijo. El alcance, y lo que cubre la caja de
    arena (`--unshare-pid`) en producción, está en `spawn_guarded`. `stop`
    (`StopFlag`) pide una parada ordenada.
    """
    stop = StopFlag() if stop is None else stop
    child, lifeline = spawn_guarded(command)
    listener = None
    mine = None
    try:
        deadline = time.monotonic() + start_seconds
        while not _upstream_open(port):
            if stop.requested:
                return 0
            if exit_status(child) is not None or time.monotonic() > deadline:
                return 1
            time.sleep(0.1)
        # Solo se retira un socket huérfano de una ejecución anterior: un
        # archivo cualquiera o un socket que alguien atiende no se tocan.
        if not claim_socket_path(path):
            sys.stderr.write("la ruta del socket ya está ocupada\n")
            return 1
        listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        old_mask = os.umask(0o177)
        try:
            listener.bind(path)
        finally:
            os.umask(old_mask)
        mine = socket_identity(path)
        listener.listen(MAX_CLIENTS)
        listener.settimeout(0.5)
        slots = threading.BoundedSemaphore(MAX_CLIENTS)
        while exit_status(child) is None and not stop.requested:
            try:
                client, _ = listener.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            if not peer_allowed(client):
                client.close()
                continue
            if not slots.acquire(blocking=False):
                client.close()
                continue
            threading.Thread(target=_serve_client, args=(client, port, slots), daemon=True).start()
        if stop.requested:
            return 0
        return 0 if exit_status(child) == 0 else 1
    finally:
        # Las señales manejadas (TERM, INT y HUP) solo levantan la bandera y no
        # interrumpen lo que sigue: el SIGKILL final al grupo se envía siempre
        # que este proceso siga vivo.
        try:
            _stop(child, guarded=True)
        finally:
            os.close(lifeline)
        if listener is not None:
            listener.close()
            # Solo el socket que este relé creó (mismo dispositivo e inodo).
            unlink_if_same(path, mine)


def _guard_main(argv):
    """`--guard <fd> -- <orden>` (solo lo lanza `spawn_guarded`)."""
    try:
        fd = int(argv[0]) if len(argv) >= 3 and argv[1] == "--" else -1
    except ValueError:
        fd = -1
    if fd < 3:
        sys.stderr.write("uso: relay.py --guard <fd> -- <orden>\n")
        return 2
    return guard(fd, argv[2:])


def main(argv):
    if argv[:1] == ["--guard"]:
        return _guard_main(argv[1:])
    if len(argv) < 4 or argv[2] != "--" or not os.path.isabs(argv[0]):
        sys.stderr.write("uso: relay.py <socket absoluto> <puerto> -- <orden>\n")
        return 2
    try:
        port = int(argv[1])
    except ValueError:
        port = 0
    if not 1 <= port <= 65535:
        sys.stderr.write("puerto no válido\n")
        return 2
    stop = StopFlag()
    for number in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        signal.signal(number, stop.request)
    return run(argv[0], port, argv[3:], stop=stop)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
