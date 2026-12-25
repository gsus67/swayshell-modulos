"""Pequeño backend del módulo ai-team de swayshell.

Se ejecuta siempre como usuario, con `python3 -I -B`, y solo cuando el panel o el
usuario lo piden: no hay procesos residentes ni temporizadores. Imprime una línea
JSON sin prosa (la interfaz traduce los códigos). No guarda ni lee credenciales.
"""

import argparse
import json
import os
import re
import secrets
import selectors
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

ROLES = ('plan', 'code', 'review', 'simple')
DEFAULT_EFFORT = {'plan': 'xhigh', 'code': 'high', 'review': 'high', 'simple': 'medium'}
# id -> (binario, nombre visible, esfuerzos admitidos)
AGENTS = {
    'claude': ('claude', 'Claude', ('low', 'medium', 'high', 'xhigh', 'max')),
    'codex': ('codex', 'Codex', ('low', 'medium', 'high', 'xhigh')),
    'pi': ('pi', 'Pi', ('low', 'medium', 'high')),
    'antigravity': ('agy', 'Antigravity', ('low', 'medium', 'high', 'xhigh')),
}
EFFORT_IN_MODEL = ('antigravity',)  # su esfuerzo forma parte del identificador del modelo
MODEL = re.compile(r'[A-Za-z0-9][A-Za-z0-9._:/-]{0,63}')
MAX_FILE = 64 * 1024
MAX_OUTPUT = 64 * 1024
VERSION_TIMEOUT = 5
USAGE_TIMEOUT = 15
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
ANSI = re.compile(r'\x1b\[[0-?]*[ -/]*[@-~]|\x9b[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)?|\x1b[@-Z\\-_]')
USAGE_WINDOWS = {  # etiquetas de `agy usage` -> ventana
    '5h': '5h', '5-hour': '5h', '5 hours': '5h', 'five hour limit remaining': '5h',
    'weekly': '7d', 'weekly (7-day)': '7d', 'weekly limit remaining': '7d',
}
USAGE_GROUPS = ('Gemini Models', 'Claude and GPT models')
NO_USAGE = {'claude': 'needs-credentials', 'pi': 'unsupported'}


class Failure(Exception):
    """Error esperado: el texto es un código estable, no prosa."""


def config_home():
    base = os.environ.get('XDG_CONFIG_HOME', '')
    return Path(base) if base.startswith('/') else Path.home() / '.config'


def config_file():
    return config_home() / 'swayshell' / 'ai-team' / 'roles.json'


def clean(text, limit):
    """Quita las secuencias de escape ANSI enteras y los caracteres de control."""
    kept = ''.join(c for c in ANSI.sub('', text) if unicodedata.category(c) not in {'Cc', 'Cf', 'Cs', 'Zl', 'Zp'})
    return kept.strip()[:limit]


def absolute_entries(path):
    """Las entradas absolutas de un PATH: las vacías y las relativas (`.`, `bin`) se descartan."""
    return [entry for entry in path.split(os.pathsep) if entry.startswith('/')]


def search_path():
    local = str(Path.home() / '.local' / 'bin')
    return os.pathsep.join([*absolute_entries(os.environ.get('PATH', '')), local])


def find_binary(name):
    found = shutil.which(name, path=search_path())
    return found if found and Path(found).is_file() else ''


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
    for path in (config_home() / 'locale.conf', LOCALE_FILE):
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


def stop(child):
    """Mata el grupo de procesos del hijo (él y lo que haya lanzado), si sigue vivo."""
    if child.poll() is None:
        try:
            os.killpg(child.pid, signal.SIGKILL)
        except OSError:
            child.kill()


def run_text(argv, timeout):
    """Salida estándar acotada de un hijo con plazo; '' ante cualquier fallo."""
    deadline = time.monotonic() + timeout
    output = bytearray()
    try:
        with subprocess.Popen(bounded(argv, timeout), cwd=Path.home(), env=environment(),  # noqa: S603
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
                if len(output) > MAX_OUTPUT or child.wait(timeout=max(0.1, deadline - time.monotonic())):
                    return ''
            finally:
                stop(child)
        return output.decode('utf-8', 'replace')
    except (OSError, subprocess.TimeoutExpired):
        return ''


# --- Configuración de papeles -------------------------------------------------------------------

def defaults():
    return {role: {'agent': 'claude', 'model': '', 'effort': DEFAULT_EFFORT[role]} for role in ROLES}


def valid_role(entry):
    if not (isinstance(entry, dict) and set(entry) == {'agent', 'model', 'effort'}):
        return False
    agent, model, effort = entry['agent'], entry['model'], entry['effort']
    # Primero el tipo: un valor que no es texto (una lista, un objeto) no debe llegar a `in AGENTS`.
    return (all(isinstance(value, str) for value in (agent, model, effort)) and agent in AGENTS
            and (model == '' or MODEL.fullmatch(model) is not None) and effort in AGENTS[agent][2])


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


def load_roles():
    """Papeles guardados; una entrada ausente o inválida vuelve a su valor por defecto."""
    roles = defaults()
    path = config_file()
    try:
        folder = open_directory(path.parent, False)
    except FileNotFoundError:
        return roles, False
    except OSError:  # enlace simbólico, otro propietario, permisos: no se confía en ello
        return roles, True
    try:
        try:
            fd = os.open(path.name, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=folder)
        except FileNotFoundError:
            return roles, False
        except OSError:
            return roles, True
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                return roles, True
            data = json.loads(os.read(fd, MAX_FILE + 1)[:MAX_FILE])
        except (OSError, ValueError, RecursionError):
            return roles, True
        finally:
            os.close(fd)
    finally:
        os.close(folder)
    stored = data.get('roles') if isinstance(data, dict) else None
    if not isinstance(stored, dict):
        return roles, True
    invalid = False
    for role in ROLES:
        if valid_role(stored.get(role)):
            roles[role] = stored[role]
        elif role in stored:  # una entrada inválida no descarta las válidas que la siguen
            invalid = True
    return roles, invalid


def save_roles(roles):
    """Escritura atómica y duradera (fsync del archivo y de la carpeta) dentro de la carpeta propia."""
    path = config_file()
    folder = open_directory(path.parent, True)
    temporary = f'.roles-{secrets.token_hex(8)}.tmp'
    try:
        try:
            descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=folder)
            with os.fdopen(descriptor, 'w', encoding='utf-8') as handle:
                json.dump({'schema': 1, 'roles': roles}, handle, indent=2, sort_keys=True)
                handle.write('\n')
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


def set_role(role, agent, model, effort):
    for value, code in ((role, 'invalid-role'), (agent, 'invalid-agent'), (model, 'invalid-model'),
                        (effort, 'invalid-effort')):
        if not isinstance(value, str):  # un tipo ajeno no debe llegar a `in AGENTS` (TypeError si no es hashable)
            raise Failure(code)
    if role not in ROLES:
        raise Failure('invalid-role')
    if agent not in AGENTS:
        raise Failure('invalid-agent')
    if model != '' and not MODEL.fullmatch(model):
        raise Failure('invalid-model')
    if effort not in AGENTS[agent][2]:
        raise Failure('invalid-effort')
    roles, _ = load_roles()
    roles[role] = {'agent': agent, 'model': model, 'effort': effort}
    try:
        save_roles(roles)
    except OSError:
        raise Failure('write-failed') from None
    return {'roles': roles}


# --- Estado de los agentes -----------------------------------------------------------------------

def inspect(agent):
    binary = find_binary(AGENTS[agent][0])
    version = clean(run_text([binary, '--version'], VERSION_TIMEOUT).split('\n', 1)[0], 60) if binary else ''
    return {'id': agent, 'name': AGENTS[agent][1], 'installed': bool(binary), 'binary': binary, 'version': version,
            'efforts': list(AGENTS[agent][2]), 'effortInModel': agent in EFFORT_IN_MODEL}


def status():
    with ThreadPoolExecutor(max_workers=len(AGENTS)) as pool:
        agents = list(pool.map(inspect, AGENTS))
    roles, invalid = load_roles()
    return {'agents': agents, 'roles': roles, 'configInvalid': invalid, 'terminal': bool(find_binary('foot'))}


# --- Uso (solo al abrir el panel; sin leer credenciales) --------------------------------------------

def seconds_left(reset):
    """Segundos hasta el reinicio de una época en s/ms, o ISO 8601; None si no se sabe (o no es creíble)."""
    if isinstance(reset, bool):
        return None
    if isinstance(reset, (int, float)):
        if not 0 < reset < 1e14:  # descarta también NaN, infinitos y enteros que no caben en un float
            return None
        moment = reset / 1000 if reset > 1e12 else reset
        return moment - time.time() if moment < 1e11 else None
    if isinstance(reset, str) and reset:
        try:
            parsed = datetime.fromisoformat(reset.replace('Z', '+00:00'))
            return (parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)).timestamp() - time.time()
        except (ValueError, OverflowError, OSError):
            return None
    return None


def window(label, used, reset):
    left = seconds_left(reset)
    return {'label': label, 'used': round(used), 'resetMinutes': int(left // 60) if left is not None and left > 0 else None}


def codex_windows(response):
    """Ventanas del servicio de Codex; cualquier forma inesperada de la respuesta da []."""
    if not isinstance(response, dict):
        return []
    buckets = response.get('rateLimitsByLimitId')
    bucket = buckets.get('codex') if isinstance(buckets, dict) else None
    if not isinstance(bucket, dict):
        bucket = response.get('rateLimits')
    if not isinstance(bucket, dict):
        return []
    rows = []
    for key in ('primary', 'secondary'):
        row = bucket.get(key)
        used, minutes = (row.get('usedPercent'), row.get('windowDurationMins')) if isinstance(row, dict) else (None, None)
        if (isinstance(used, (int, float)) and not isinstance(used, bool) and 0 <= used <= 100
                and type(minutes) is int and 0 < minutes <= 10**6):
            label = '5h' if minutes == 300 else '7d' if minutes == 10080 else f'{minutes}m'
            rows.append(window(label, used, row.get('resetsAt')))
    return rows


def codex_request(binary, method):
    """Petición al servicio local de Codex (`app-server --stdio`), sin crear hilo ni modelo."""
    with tempfile.TemporaryDirectory(prefix='ai-team-') as workdir, subprocess.Popen(  # noqa: S603
            bounded([binary, 'app-server', '--stdio'], USAGE_TIMEOUT), cwd=workdir, env=environment(),
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            start_new_session=True) as child:
        buffer = b''
        deadline = time.monotonic() + USAGE_TIMEOUT
        try:
            with selectors.DefaultSelector() as selector:
                selector.register(child.stdout, selectors.EVENT_READ)

                def ask(identifier, name, params):
                    nonlocal buffer
                    child.stdin.write((json.dumps({'id': identifier, 'method': name, 'params': params}) + '\n').encode())
                    child.stdin.flush()
                    while time.monotonic() < deadline:
                        while b'\n' in buffer:
                            line, buffer = buffer.split(b'\n', 1)
                            try:
                                reply = json.loads(line)
                            except (ValueError, RecursionError):
                                continue
                            if isinstance(reply, dict) and reply.get('id') == identifier:
                                if 'error' in reply or 'result' not in reply:
                                    raise Failure('usage-failed')
                                return reply['result']
                        if selector.select(0.5):
                            chunk = os.read(child.stdout.fileno(), 65536)
                            if not chunk or len(buffer) > MAX_OUTPUT:
                                raise Failure('usage-failed')
                            buffer += chunk
                    raise Failure('usage-timeout')

                ask(1, 'initialize', {'clientInfo': {'name': 'swayshell-ai-team', 'version': '1'}, 'capabilities': {}})
                child.stdin.write(b'{"method":"initialized"}\n')
                child.stdin.flush()
                return ask(2, method, {})
        except OSError:  # incluye BrokenPipeError
            raise Failure('usage-failed') from None
        finally:
            stop(child)


def antigravity_windows(text):
    rows = []
    for line in text.splitlines():
        fields = line.split('\t')
        if len(fields) != 4 or fields[0] not in USAGE_GROUPS:
            continue
        group, label, remaining, reset = fields
        name = USAGE_WINDOWS.get(label.casefold())
        if not name or not re.fullmatch(r'[0-9]{1,3}(?:\.[0-9]+)?%?', remaining) or float(remaining.rstrip('%')) > 100:
            continue
        rows.append({**window(name, 100 - float(remaining.rstrip('%')), reset), 'group': group})
    return rows


def usage_of(agent):
    if agent['id'] in NO_USAGE:
        return {'id': agent['id'], 'state': NO_USAGE[agent['id']], 'windows': []}
    try:
        if agent['id'] == 'codex':
            rows = codex_windows(codex_request(agent['binary'], 'account/rateLimits/read'))
        else:
            rows = antigravity_windows(run_text([agent['binary'], 'usage'], USAGE_TIMEOUT))
    except Failure as error:
        return {'id': agent['id'], 'state': str(error), 'windows': []}
    except (OSError, ArithmeticError, ValueError, TypeError):  # binario perdido o dato inesperado: falla solo ese agente
        return {'id': agent['id'], 'state': 'usage-failed', 'windows': []}
    return {'id': agent['id'], 'state': 'ok' if rows else 'usage-failed', 'windows': rows}


def usage():
    found = [{'id': agent, 'binary': find_binary(AGENTS[agent][0])} for agent in AGENTS]
    with ThreadPoolExecutor(max_workers=len(AGENTS)) as pool:
        return {'usage': list(pool.map(usage_of, [row for row in found if row['binary']]))}


# --- Abrir un agente en la terminal ------------------------------------------------------------------

def agent_arguments(agent, role):
    model, effort = role['model'], role['effort']
    if agent == 'claude':
        return [*(['--model', model] if model else []), '--effort', effort]
    if agent == 'codex':
        return [*(['-m', model] if model else []), '-c', 'model_reasoning_effort=' + json.dumps(effort)]
    if agent == 'pi':
        return [*(['--model', model] if model else []), '--thinking', effort]
    return ['--model', f'{model}-{effort}'] if model else []  # antigravity: sin modelo, el esfuerzo no se aplica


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


def launch(agent, role=None):
    if agent not in AGENTS:
        raise Failure('invalid-agent')
    if role is not None and role not in ROLES:
        raise Failure('invalid-role')
    binary = find_binary(AGENTS[agent][0])
    if not binary:
        raise Failure('not-installed')
    terminal = find_binary('foot')
    if not terminal:
        raise Failure('no-terminal')
    arguments = []
    if role is not None:
        roles, _ = load_roles()
        if roles[role]['agent'] != agent:
            raise Failure('role-other-agent')
        arguments = agent_arguments(agent, roles[role])
    # Solo la lista blanca (sin claves ni tokens) y sin el LC_ALL=C del ejecutor. Los valores no van en la orden
    # (se verían en /proc): `--setenv=NOMBRE` toma el valor del entorno de systemd-run, que es este mismo.
    environ = launch_environment()
    names = sorted(environ)
    command = [SYSTEMD_RUN, '--user', '--collect', '--quiet', '-p', 'Type=exec', '--expand-environment=no',
               '--description=swayshell ai-team', f'--working-directory={Path.home()}',
               *(f'--setenv={name}' for name in names),
               '--', terminal, '--app-id', 'swayshell-ai-team', '-e', binary, *arguments]
    try:
        # Una unidad propia: la terminal no cuelga del cgroup del shell y sobrevive a reiniciarlo.
        # Con Type=exec, systemd-run vuelve en cuanto la terminal está en marcha.
        done = subprocess.run(command, cwd=Path.home(), env=environ, stdin=subprocess.DEVNULL,  # noqa: S603
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True,
                              timeout=LAUNCH_TIMEOUT, check=False)
    except (OSError, subprocess.SubprocessError):
        raise Failure('launch-failed') from None
    if done.returncode != 0:
        raise Failure('launch-failed')
    return {'launched': agent}


def main(argv=None):
    parser = argparse.ArgumentParser(prog='ai_team')
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('status')
    commands.add_parser('usage')
    commands.add_parser('set-role', usage='ai_team set-role ROLE AGENT MODEL EFFORT')
    opened = commands.add_parser('launch')
    opened.add_argument('agent')
    opened.add_argument('--role')
    # set-role no pasa por argparse: el modelo viene del campo de texto del panel y uno que empieza por "-" (p. ej.
    # "-x" o "--") se leería como opción (código 2 y sin JSON). Sus valores llegan tal cual a set_role, que rechaza el
    # modelo con `invalid-model`; aquí solo se comprueba cuántos son.
    argv = sys.argv[1:] if argv is None else list(argv)
    values = []
    if argv[:1] == ['set-role']:
        values, argv = argv[1:], argv[:1]
    args = parser.parse_args(argv)
    if args.command == 'set-role' and len(values) != 4:
        parser.error('set-role necesita: papel agente modelo esfuerzo')
    try:
        if args.command == 'status':
            result = status()
        elif args.command == 'usage':
            result = usage()
        elif args.command == 'set-role':
            result = set_role(*values)
        else:
            result = launch(args.agent, args.role)
        print(json.dumps({'ok': True, **result}, ensure_ascii=False))
        return 0
    except Failure as error:
        print(json.dumps({'ok': False, 'error': str(error)}))
        return 1
    except Exception:  # noqa: BLE001 - la interfaz siempre recibe una línea JSON, nunca una traza
        print(json.dumps({'ok': False, 'error': 'internal'}))
        return 1


if __name__ == '__main__':
    sys.exit(main())
