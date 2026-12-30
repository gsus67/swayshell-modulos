"""SwayShell sobre Linux: archivos en las carpetas XDG, hijos con plazo y agentes en foot."""

import os
import re
import secrets
import selectors
import shutil
import signal
import stat
import subprocess
import tempfile
import time
import unicodedata
from contextlib import contextmanager
from pathlib import Path

from core.system import Dialogue, Folders, Missing, System, TimedOut, Unavailable, Untrusted

MAX_OUTPUT = 64 * 1024
TIMEOUT = '/usr/bin/timeout'  # coreutils: da a cada hijo un plazo propio aunque este proceso muera
SYSTEMD_RUN = '/usr/bin/systemd-run'  # la terminal vive en su propia unidad: sobrevive a reiniciar el shell
LAUNCH_TIMEOUT = 10
LOCALE_FILE = Path('/etc/locale.conf')
LOCALE = re.compile(r'[A-Za-z0-9_.@-]{1,64}')
# Lista blanca de lo que recibe la unidad de la terminal: entorno gráfico, idioma, rutas de usuario y PATH/HOME.
# Nada más: ni claves de API ni tokens ni proxies con usuario y clave (systemd guardaría el valor como
# Environment= de la unidad, legible con `systemctl --user show`). Cada CLI usa sus propios archivos de sesión.
LAUNCH_ENV = frozenset({
    'PATH', 'HOME', 'LANG', 'LANGUAGE',
    'WAYLAND_DISPLAY', 'SWAYSOCK', 'DISPLAY', 'XAUTHORITY', 'XDG_CURRENT_DESKTOP', 'XDG_SESSION_TYPE',
    'XDG_RUNTIME_DIR', 'DBUS_SESSION_BUS_ADDRESS',
    'XDG_CONFIG_HOME', 'XDG_DATA_HOME', 'XDG_STATE_HOME', 'XDG_CACHE_HOME',
})
LAUNCH_ENV_LOCALE = re.compile(r'LC_[A-Z]+')  # LC_ALL, LC_CTYPE, LC_MESSAGES…
LAUNCH_VALUE_LIMIT = 8192


def xdg_home(variable, *default):
    base = os.environ.get(variable, '')
    return Path(base) if base.startswith('/') else Path.home().joinpath(*default)


def absolute_entries(path):
    """Las entradas absolutas de un PATH: las vacías y las relativas (`.`, `bin`) se descartan."""
    return [entry for entry in path.split(os.pathsep) if entry.startswith('/')]


def search_path():
    local = str(Path.home() / '.local' / 'bin')
    return os.pathsep.join([*absolute_entries(os.environ.get('PATH', '')), local])


def read_locale(path):
    """Líneas de un locale.conf (archivo normal; sin bloquearse con una tubería); [] si no se puede leer."""
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NONBLOCK)  # el de ~/.config puede ser un enlace de dotfiles
    except OSError:
        return []
    try:
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            return []
        return os.read(descriptor, 4096).decode('utf-8').splitlines()
    except (OSError, ValueError):
        return []
    finally:
        os.close(descriptor)


def system_language():
    """LANG de ~/.config/locale.conf o, si no lo define, de /etc/locale.conf, si es UTF-8; si no, C.UTF-8."""
    for path in (xdg_home('XDG_CONFIG_HOME', '.config') / 'locale.conf', LOCALE_FILE):
        for line in read_locale(path):
            key, _, value = line.strip().partition('=')
            value = value.strip().strip('"\'')
            if key == 'LANG':  # el primer archivo que define LANG decide
                utf8 = LOCALE.fullmatch(value) and re.search(r'utf-?8', value, re.IGNORECASE)
                return value if utf8 else 'C.UTF-8'
    return 'C.UTF-8'


def session_environment():
    """Entorno de la sesión. El ejecutor del shell fuerza LC_ALL=C y LANG=C: aquí se deshace."""
    env = dict(os.environ)
    if env.get('LC_ALL') in ('C', 'POSIX'):
        del env['LC_ALL']
        if env.get('LANG', '') in ('', 'C', 'POSIX'):
            env['LANG'] = system_language()
    return env


def environment():
    """Entorno de los hijos de consulta: el de la sesión (bus, proxy, certificados) y sin color."""
    return {**session_environment(), 'NO_COLOR': '1'}


def bounded(argv, seconds):
    """Antepone `timeout`: el hijo muere por su cuenta aunque este proceso reciba SIGKILL."""
    if os.access(TIMEOUT, os.X_OK):
        return [TIMEOUT, '--kill-after=2', str(int(seconds) + 1), *argv]
    return argv


def exited(child, seconds):
    """Espera a que el principal termine SIN recogerlo (el pidfd se vuelve legible): su PID sigue reservado."""
    descriptor = os.pidfd_open(child.pid)
    try:
        with selectors.DefaultSelector() as selector:
            selector.register(descriptor, selectors.EVENT_READ)
            return bool(selector.select(seconds))
    finally:
        os.close(descriptor)


def stop(child):
    """Mata el grupo de procesos del hijo (él y lo que haya lanzado), aunque el principal ya haya terminado.
    Solo si no se ha recogido: hasta entonces su PID no se reutiliza y el grupo es seguro el suyo."""
    if child.returncode is None:  # no usar poll(): recogería el proceso
        try:
            os.killpg(child.pid, signal.SIGKILL)
        except OSError:
            child.kill()


def acceptable(value):
    """¿Admite systemd el valor? UTF-8 válido, hasta LAUNCH_VALUE_LIMIT BYTES (no caracteres), sin NUL ni
    caracteres de control salvo tabulador y salto de línea."""
    try:
        size = len(value.encode('utf-8'))
    except UnicodeError:
        return False
    if size > LAUNCH_VALUE_LIMIT:
        return False
    return all(unicodedata.category(c) != 'Cc' or c in '\t\n' for c in value)


def launch_environment():
    """Del entorno de la sesión (con el idioma corregido), solo lo de la lista blanca y con valores admisibles.
    PATH solo con sus entradas absolutas: con `--working-directory=HOME`, una entrada vacía o `.` haría buscar
    ejecutables en la carpeta personal."""
    env = {name: value for name, value in session_environment().items()
           if name in LAUNCH_ENV or LAUNCH_ENV_LOCALE.fullmatch(name)}
    if 'PATH' in env:
        env['PATH'] = os.pathsep.join(absolute_entries(env['PATH']))
        if not env['PATH']:
            del env['PATH']  # sin entradas válidas: systemd usa el suyo por defecto
    return {name: value for name, value in env.items() if acceptable(value)}


def open_directory(path, create):
    """Descriptor de la carpeta propia del módulo: sin seguir enlaces, del usuario y con modo 0700."""
    if create:
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.mkdir(path, 0o700)
        except FileExistsError:
            pass
    descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)  # un enlace da ELOOP
    try:
        info = os.fstat(descriptor)
        if info.st_uid != os.getuid():
            raise PermissionError(path)
        if create and stat.S_IMODE(info.st_mode) != 0o700:
            os.fchmod(descriptor, 0o700)
    except OSError:
        os.close(descriptor)
        raise
    return descriptor


class PipeDialogue(Dialogue):
    def __init__(self, child, selector, seconds):
        self.child = child
        self.selector = selector
        self.deadline = time.monotonic() + seconds
        self.buffer = b''

    def send(self, line):
        try:
            self.child.stdin.write((line + '\n').encode())
            self.child.stdin.flush()
        except (OSError, ValueError):  # incluye BrokenPipeError
            raise Unavailable from None

    def receive(self):
        while True:
            left = self.deadline - time.monotonic()
            if left <= 0:
                raise TimedOut
            line, newline, rest = self.buffer.partition(b'\n')
            if len(line) > MAX_OUTPUT:
                raise Unavailable
            if newline:
                self.buffer = rest
                return line.decode('utf-8', 'replace')
            try:
                if not self.selector.select(min(left, 0.5)):
                    continue
                chunk = os.read(self.child.stdout.fileno(), 65536)
            except OSError:
                raise Unavailable from None
            if not chunk:
                raise Unavailable
            self.buffer += chunk


class SwayshellSystem(System):
    client_name = 'swayshell-ai-team'
    terminal_name = 'foot'

    def folders(self):
        bases = (('XDG_CONFIG_HOME', '.config'), ('XDG_DATA_HOME', '.local', 'share'),
                 ('XDG_STATE_HOME', '.local', 'state'), ('XDG_CACHE_HOME', '.cache'))
        return Folders(Path.home(), *(xdg_home(*base) / 'ai-team' for base in bases))

    def find(self, name):
        found = shutil.which(name, path=search_path())
        return found if found and Path(found).is_file() else ''

    def read_private(self, path, limit):
        try:
            folder = open_directory(path.parent, False)
        except FileNotFoundError:
            raise Missing from None
        except OSError:  # enlace simbólico, otro propietario, permisos: no se confía en ello
            raise Untrusted from None
        try:
            try:
                descriptor = os.open(path.name, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=folder)
            except FileNotFoundError:
                raise Missing from None
            except OSError:
                raise Untrusted from None
            try:
                info = os.fstat(descriptor)
                if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid():
                    raise Untrusted
                data = os.read(descriptor, limit + 1)
            except OSError:
                raise Untrusted from None
            finally:
                os.close(descriptor)
        finally:
            os.close(folder)
        if len(data) > limit:
            raise Untrusted
        return data

    def write_private(self, path, data):
        """Escritura atómica y duradera (fsync del archivo y de la carpeta) dentro de la carpeta propia."""
        temporary = f'.{path.stem}-{secrets.token_hex(8)}.tmp'
        try:
            folder = open_directory(path.parent, True)
            try:
                try:
                    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600,
                                         dir_fd=folder)
                    with os.fdopen(descriptor, 'wb') as handle:
                        handle.write(data)
                        handle.flush()
                        os.fsync(handle.fileno())
                    os.replace(temporary, path.name, src_dir_fd=folder, dst_dir_fd=folder)
                    os.fsync(folder)
                except OSError:
                    try:
                        os.unlink(temporary, dir_fd=folder)
                    except OSError:
                        pass
                    raise
            finally:
                os.close(folder)
        except OSError:
            raise Unavailable from None

    def capture(self, argv, seconds):
        """Salida estándar acotada de un hijo con plazo; '' ante cualquier fallo."""
        deadline = time.monotonic() + seconds
        output = bytearray()
        try:
            with subprocess.Popen(bounded(argv, seconds), cwd=Path.home(), env=environment(),  # noqa: S603
                                  stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                  start_new_session=True) as child:
                try:
                    with selectors.DefaultSelector() as selector:
                        selector.register(child.stdout, selectors.EVENT_READ)
                        while len(output) <= MAX_OUTPUT:
                            left = deadline - time.monotonic()
                            if left <= 0 or not selector.select(left):
                                return ''
                            chunk = os.read(child.stdout.fileno(), MAX_OUTPUT + 1 - len(output))
                            if not chunk:
                                break
                            output.extend(chunk)
                    if len(output) > MAX_OUTPUT or not exited(child, max(0.1, deadline - time.monotonic())):
                        return ''
                    stop(child)  # antes de recoger el principal: barre lo que haya dejado en segundo plano
                    if child.wait():
                        return ''
                finally:
                    stop(child)
            return output.decode('utf-8', 'replace')
        except (OSError, subprocess.TimeoutExpired):
            return ''

    @contextmanager
    def dialogue(self, argv, seconds):
        try:
            with tempfile.TemporaryDirectory(prefix='ai-team-') as workdir, subprocess.Popen(  # noqa: S603
                    bounded(argv, seconds), cwd=workdir, env=environment(), stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=True) as child:
                try:
                    with selectors.DefaultSelector() as selector:
                        selector.register(child.stdout, selectors.EVENT_READ)
                        yield PipeDialogue(child, selector, seconds)
                finally:
                    stop(child)
        except OSError:
            raise Unavailable from None

    def terminal_ready(self):
        return bool(self.find('foot'))

    def open_terminal(self, argv, folder):
        terminal = self.find('foot')
        if not terminal:
            raise Unavailable
        # Solo la lista blanca (sin claves ni tokens) y sin el LC_ALL=C del ejecutor. Los valores no van en la orden
        # (se verían en /proc): `--setenv=NOMBRE` toma el valor del entorno de systemd-run, que es este mismo.
        environ = launch_environment()
        command = [SYSTEMD_RUN, '--user', '--collect', '--quiet', '-p', 'Type=exec', '--expand-environment=no',
                   '--description=swayshell ai-team', f'--working-directory={folder}',
                   *(f'--setenv={name}' for name in sorted(environ)),
                   '--', terminal, '--app-id', 'swayshell-ai-team', '-e', *argv]
        try:
            # Una unidad propia: la terminal no cuelga del cgroup del shell y sobrevive a reiniciarlo.
            # Con Type=exec, systemd-run vuelve en cuanto la terminal está en marcha.
            done = subprocess.run(command, cwd=folder, env=environ, stdin=subprocess.DEVNULL,  # noqa: S603
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True,
                                  timeout=LAUNCH_TIMEOUT, check=False)
        except (OSError, subprocess.SubprocessError):
            raise Unavailable from None
        if done.returncode != 0:
            raise Unavailable
