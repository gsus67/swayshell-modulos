"""Pruebas del backend con HOME temporal y ejecutables simulados; no tocan el perfil real ni hardware."""

import sys

sys.dont_write_bytecode = True  # antes de importar el backend: nada de __pycache__ en la carpeta del módulo

import contextlib
import io
import json
import os
import shutil
import stat
import subprocess
import tempfile
import time
import unittest
import uuid
from pathlib import Path
from typing import ClassVar
from unittest import mock

from core import agents, cli
from core import roles as saved_roles
from core import usage as agent_usage
from core.errors import Failure
from swayshell import system as adapter

ROOT = Path(__file__).resolve().parents[2]
SYSTEM = adapter.SwayshellSystem()

CODEX = '''import json, sys, time
from pathlib import Path
if sys.argv[1:] == ['--version']:
    print('codex-cli 9.9.9')
    sys.exit(0)
for line in sys.stdin:
    message = json.loads(line)
    method = message.get('method')
    if method == 'initialize':
        if (Path.home() / 'codex-deep').exists():
            print('[' * 20000, flush=True)
        print(json.dumps({'id': message['id'], 'result': {}}), flush=True)
    elif method == 'account/rateLimits/read':
        if (Path.home() / 'codex-fail').exists():
            print(json.dumps({'id': message['id'], 'error': {'message': 'no'}}), flush=True)
        elif (Path.home() / 'codex-list').exists():
            print(json.dumps({'id': message['id'], 'result': {'rateLimitsByLimitId': []}}), flush=True)
        else:
            reset = time.time() + 3600
            rows = {'primary': {'usedPercent': 41.4, 'windowDurationMins': 300, 'resetsAt': reset},
                    'secondary': {'usedPercent': 7, 'windowDurationMins': 10080, 'resetsAt': reset + 86400}}
            print(json.dumps({'id': message['id'], 'result': {'rateLimits': rows}}), flush=True)
'''
AGY = '''import sys
if sys.argv[1:] == ['--version']:
    print('agy 1.0\\x1b[31m\\x07')
elif sys.argv[1:] == ['usage']:
    print('Gemini Models\\t5h\\t80%\\t')
    print('Gemini Models\\tWeekly (7-day)\\t90%\\t')
    print('Otro grupo\\t5h\\t10%\\t')
    print('Gemini Models\\t5h\\tbasura\\t')
'''
# Escribe su pid en HOME/pid y se queda dormido: sirve para comprobar que se le mata.
SLEEPER = '''import os, time
from pathlib import Path
Path.home().joinpath('pid').write_text(str(os.getpid()))
time.sleep(60)
'''


def fake(directory, name, body):
    path = directory / name
    path.write_text(f'#!{sys.executable}\n{body}', encoding='utf-8')
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


def alive(pid):
    try:
        text = Path(f'/proc/{pid}/stat').read_text(encoding='utf-8')
    except OSError:
        return False
    return text.rsplit(')', 1)[1].split()[0] != 'Z'  # un zombi ya no es un proceso en marcha


def wait_dead(pid, seconds=8):
    deadline = time.monotonic() + seconds
    while alive(pid) and time.monotonic() < deadline:
        time.sleep(0.05)
    return not alive(pid)


class BackendCase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name) / 'home'
        self.bin = Path(self.temp.name) / 'bin'
        self.home.mkdir()
        self.bin.mkdir()
        env = mock.patch.dict(os.environ, {'HOME': str(self.home), 'PATH': str(self.bin)}, clear=True)
        env.start()
        self.addCleanup(env.stop)
        locale = mock.patch.object(adapter,'LOCALE_FILE', Path(self.temp.name) / 'sin-locale.conf')
        locale.start()
        self.addCleanup(locale.stop)
        fake(self.bin, 'claude', "print('2.5.0 (Claude Code)')\n")
        fake(self.bin, 'codex', CODEX)
        fake(self.bin, 'agy', AGY)
        fake(self.bin, 'foot', 'pass\n')

    def pid(self):
        pid_file = self.home / 'pid'
        deadline = time.monotonic() + 5
        while not pid_file.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertTrue(pid_file.exists(), 'el proceso simulado no llegó a arrancar')
        return int(pid_file.read_text(encoding='utf-8'))


class StatusTests(BackendCase):
    def test_detects_installed_agents_with_versions(self):
        result = cli.status(SYSTEM)
        rows = {row['id']: row for row in result['agents']}
        self.assertEqual(rows['claude']['version'], '2.5.0 (Claude Code)')
        self.assertEqual(rows['codex']['version'], 'codex-cli 9.9.9')
        self.assertFalse(rows['pi']['installed'])
        self.assertEqual(rows['pi']['version'], '')
        self.assertTrue(result['terminal'])
        self.assertFalse(result['configInvalid'])

    def test_only_antigravity_puts_the_effort_in_the_model(self):
        rows = {row['id']: row for row in cli.status(SYSTEM)['agents']}
        self.assertEqual({key for key, row in rows.items() if row['effortInModel']}, {'antigravity'})

    def test_ansi_sequences_never_reach_the_panel(self):
        rows = {row['id']: row for row in cli.status(SYSTEM)['agents']}
        self.assertEqual(rows['antigravity']['version'], 'agy 1.0')

    def test_clean_removes_whole_escape_sequences(self):
        self.assertEqual(agents.clean('a\x1b[31mb\x1b[0m\x1b]0;titulo\x07c\x1bMd', 60), 'abcd')
        self.assertEqual(agents.clean('x\x9b31my', 60), 'xy')
        self.assertEqual(agents.clean('  uno\x00dos  ', 60), 'unodos')
        self.assertEqual(agents.clean('abcdef', 3), 'abc')

    def test_missing_terminal_is_reported(self):
        (self.bin / 'foot').unlink()
        self.assertFalse(cli.status(SYSTEM)['terminal'])

    def test_local_bin_is_searched(self):
        local = self.home / '.local' / 'bin'
        local.mkdir(parents=True)
        fake(local, 'pi', "print('pi 3')\n")
        rows = {row['id']: row for row in cli.status(SYSTEM)['agents']}
        self.assertEqual(rows['pi']['version'], 'pi 3')

    def test_status_writes_nothing(self):
        cli.status(SYSTEM)
        self.assertEqual(list(self.home.iterdir()), [])

    def test_too_much_output_is_discarded(self):
        fake(self.bin, 'pi', "print('x' * 200000)\n")
        self.assertEqual(SYSTEM.capture([str(self.bin / 'pi'), '--version'], 5), '')
        rows = {row['id']: row for row in cli.status(SYSTEM)['agents']}
        self.assertTrue(rows['pi']['installed'])
        self.assertEqual(rows['pi']['version'], '')

    def test_children_inherit_the_session_environment(self):
        fake(self.bin, 'pi', "import os\nprint(os.environ.get('HTTPS_PROXY'), os.environ.get('DBUS_SESSION_BUS_ADDRESS'), os.environ.get('NO_COLOR'))\n")
        session = {'HTTPS_PROXY': 'http://proxy.test:3128', 'DBUS_SESSION_BUS_ADDRESS': 'unix:path=/run/test/bus'}
        with mock.patch.dict(os.environ, session):
            rows = {row['id']: row for row in cli.status(SYSTEM)['agents']}
        self.assertEqual(rows['pi']['version'], 'http://proxy.test:3128 unix:path=/run/test/bus 1')

    def test_environment_keeps_cache_and_certificates(self):
        extra = {'XDG_CACHE_HOME': '/run/prueba/cache', 'SSL_CERT_FILE': '/etc/prueba/ca.pem', 'NO_PROXY': 'localhost'}
        with mock.patch.dict(os.environ, extra):
            env = adapter.environment()
        for key, value in extra.items():
            self.assertEqual(env[key], value)
        self.assertEqual(env['NO_COLOR'], '1')


class LocaleTests(BackendCase):
    def forced(self):
        return mock.patch.dict(os.environ, {'LC_ALL': 'C', 'LANG': 'C'})

    def test_forced_c_locale_is_undone_with_the_system_language(self):
        conf = Path(self.temp.name) / 'locale.conf'
        conf.write_text('# comentario\nLANG="es_ES.UTF-8"\n', encoding='utf-8')
        with self.forced(), mock.patch.object(adapter,'LOCALE_FILE', conf):
            env = adapter.session_environment()
        self.assertNotIn('LC_ALL', env)
        self.assertEqual(env['LANG'], 'es_ES.UTF-8')

    def test_falls_back_to_a_utf8_locale(self):
        conf = Path(self.temp.name) / 'locale.conf'
        for text in (None, 'LANG=es_ES.ISO-8859-1\n', 'LANG=$(rm -rf)\n', 'OTRA=en_US.UTF-8\n'):
            with self.subTest(text=text):
                if text is not None:
                    conf.write_text(text, encoding='utf-8')
                with self.forced(), mock.patch.object(adapter,'LOCALE_FILE', conf if text else self.temp.name + '/no'):
                    env = adapter.session_environment()
                self.assertNotIn('LC_ALL', env)
                self.assertEqual(env['LANG'], 'C.UTF-8')

    def test_the_users_own_locale_file_wins_over_the_system_one(self):
        system = Path(self.temp.name) / 'locale.conf'
        system.write_text('LANG=en_US.UTF-8\n', encoding='utf-8')
        user = self.home / '.config' / 'locale.conf'
        user.parent.mkdir()
        with self.forced(), mock.patch.object(adapter,'LOCALE_FILE', system):
            self.assertEqual(adapter.session_environment()['LANG'], 'en_US.UTF-8')  # sin archivo propio: el del sistema
            user.write_text('LANG=es_ES.UTF-8\nLC_TIME=en_GB.UTF-8\n', encoding='utf-8')
            self.assertEqual(adapter.session_environment()['LANG'], 'es_ES.UTF-8')
            user.write_text('LC_TIME=en_GB.UTF-8\n', encoding='utf-8')  # no define LANG: sigue el del sistema
            self.assertEqual(adapter.session_environment()['LANG'], 'en_US.UTF-8')
            user.write_text('LANG=es_ES.ISO-8859-1\n', encoding='utf-8')  # lo define y no es UTF-8: C.UTF-8
            self.assertEqual(adapter.session_environment()['LANG'], 'C.UTF-8')

    def test_the_users_locale_file_follows_xdg_config_home_and_may_be_a_symlink(self):
        real = Path(self.temp.name) / 'dotfiles.conf'
        real.write_text('LANG=fr_FR.UTF-8\n', encoding='utf-8')
        folder = self.home / 'cfg'
        folder.mkdir()
        (folder / 'locale.conf').symlink_to(real)  # los gestores de dotfiles lo hacen
        with self.forced(), mock.patch.dict(os.environ, {'XDG_CONFIG_HOME': str(folder)}):
            self.assertEqual(adapter.session_environment()['LANG'], 'fr_FR.UTF-8')

    def test_a_locale_file_that_is_not_a_regular_file_never_blocks(self):
        folder = self.home / '.config'
        folder.mkdir()
        os.mkfifo(folder / 'locale.conf')  # abrirlo para leer sin O_NONBLOCK se quedaría esperando
        with self.forced():
            self.assertEqual(adapter.session_environment()['LANG'], 'C.UTF-8')

    def test_the_users_own_locale_is_left_alone(self):
        with mock.patch.dict(os.environ, {'LC_ALL': 'en_US.UTF-8', 'LANG': 'es_ES.UTF-8'}):
            env = adapter.session_environment()
        self.assertEqual((env['LC_ALL'], env['LANG']), ('en_US.UTF-8', 'es_ES.UTF-8'))
        with mock.patch.dict(os.environ, {'LANG': 'C'}):
            self.assertEqual(adapter.session_environment()['LANG'], 'C')


class ChildLifetimeTests(BackendCase):
    @unittest.skipUnless(os.access(adapter.TIMEOUT, os.X_OK), 'falta timeout (coreutils)')
    def test_children_get_their_own_deadline(self):
        self.assertEqual(adapter.bounded(['x', 'y'], 15), [adapter.TIMEOUT, '--kill-after=2', '16', 'x', 'y'])
        with mock.patch.object(adapter,'TIMEOUT', '/no/existe/timeout'):
            self.assertEqual(adapter.bounded(['x'], 15), ['x'])

    @unittest.skipUnless(os.access(adapter.TIMEOUT, os.X_OK), 'falta timeout (coreutils)')
    def test_child_dies_on_its_own_when_nobody_stops_it(self):
        # Como si el proceso del backend recibiera SIGKILL a mitad: el hijo cae por el plazo que lleva consigo.
        fake(self.bin, 'pi', SLEEPER)
        with subprocess.Popen(adapter.bounded([str(self.bin / 'pi')], 1), start_new_session=True) as wrapper:  # noqa: S603
            pid = self.pid()
            self.assertTrue(wait_dead(pid))
            wrapper.wait(timeout=10)

    def test_version_timeout_kills_the_child(self):
        fake(self.bin, 'pi', SLEEPER)
        started = time.monotonic()
        self.assertEqual(SYSTEM.capture([str(self.bin / 'pi'), '--version'], 2), '')
        self.assertLess(time.monotonic() - started, 10)
        self.assertTrue(wait_dead(self.pid()))

    def leaver(self, redirect):
        # Termina enseguida y deja en segundo plano un hijo de su grupo, cuyo pid queda en HOME/pid.
        fake(self.bin, 'pi', 'import subprocess, sys\nfrom pathlib import Path\n'
             f"child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']{redirect})\n"
             "Path.home().joinpath('pid').write_text(str(child.pid))\nprint('1.0', flush=True)\n")

    def test_background_child_dies_when_the_query_succeeds(self):
        self.leaver(', stdout=subprocess.DEVNULL')
        self.assertEqual(SYSTEM.capture([str(self.bin / 'pi')], 5), '1.0\n')
        self.assertTrue(wait_dead(self.pid()))

    def test_background_child_holding_the_output_dies_with_the_deadline(self):
        self.leaver('')
        self.assertEqual(SYSTEM.capture([str(self.bin / 'pi')], 2), '')
        self.assertTrue(wait_dead(self.pid()))

    def test_background_child_dies_after_a_dialogue_whose_main_process_ended(self):
        self.leaver(', stdout=subprocess.DEVNULL')
        with SYSTEM.dialogue([str(self.bin / 'pi')], 5) as dialogue:
            self.assertEqual(dialogue.receive(), '1.0')
            self.assertTrue(wait_dead(dialogue.child.pid))  # el principal ya terminó, sin recogerlo
        self.assertTrue(wait_dead(self.pid()))


class RoleTests(BackendCase):
    def config_dir(self):
        return self.home / '.config' / 'ai-team'

    def test_defaults_when_nothing_is_saved(self):
        roles, invalid = saved_roles.load(SYSTEM)
        self.assertFalse(invalid)
        self.assertEqual(roles['plan'], {'agent': 'claude', 'model': '', 'effort': 'xhigh'})

    def test_set_role_saves_privately_and_reloads(self):
        saved_roles.set_role(SYSTEM,'code', 'codex', 'gpt-6', 'high')
        path = self.config_dir() / 'roles.json'
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(path.parent.stat().st_mode), 0o700)
        self.assertEqual(saved_roles.load(SYSTEM)[0]['code'], {'agent': 'codex', 'model': 'gpt-6', 'effort': 'high'})
        self.assertEqual(saved_roles.load(SYSTEM)[0]['plan']['agent'], 'claude')
        self.assertEqual([p.name for p in path.parent.iterdir()], ['roles.json'])

    def write_roles(self, roles):
        folder = self.config_dir()
        folder.mkdir(parents=True)
        (folder / 'roles.json').write_text(json.dumps({'schema': 1, 'roles': roles}), encoding='utf-8')

    def test_values_that_are_not_text_never_crash_the_roles(self):
        good = {'agent': 'codex', 'model': '', 'effort': 'high'}
        bad = [{'agent': ['claude'], 'model': '', 'effort': 'high'}, {'agent': {'a': 1}, 'model': '', 'effort': 'high'},
               {'agent': 'claude', 'model': '', 'effort': ['high']}, {'agent': 'claude', 'model': '', 'effort': {}},
               {'agent': 'claude', 'model': ['x'], 'effort': 'high'}, {'agent': 7, 'model': '', 'effort': 'high'},
               {'agent': None, 'model': '', 'effort': None}]
        for entry in bad:
            with self.subTest(entry=entry):
                self.assertFalse(saved_roles.valid_role(entry))
        self.write_roles({'plan': bad[0], 'code': good})
        roles, invalid = saved_roles.load(SYSTEM)  # antes: TypeError (unhashable) y todo el panel caía
        self.assertTrue(invalid)
        self.assertEqual((roles['plan']['agent'], roles['code']), ('claude', good))
        status = cli.status(SYSTEM)  # y el estado sigue siendo legible: se puede reparar desde la interfaz
        self.assertTrue(status['configInvalid'])
        self.assertEqual(saved_roles.set_role(SYSTEM,'plan', 'pi', '', 'low')['roles']['plan']['agent'], 'pi')
        self.assertFalse(saved_roles.load(SYSTEM)[1])

    def test_set_role_refuses_values_that_are_not_text(self):
        cases = [(([], 'claude', '', 'high'), 'invalid-role'), (('plan', ['claude'], '', 'high'), 'invalid-agent'),
                 (('plan', {}, '', 'high'), 'invalid-agent'), (('plan', 'claude', ['x'], 'high'), 'invalid-model'),
                 (('plan', 'claude', '', ['high']), 'invalid-effort'), (('plan', 'claude', '', None), 'invalid-effort')]
        for args, code in cases:
            with self.subTest(args=args), self.assertRaises(Failure) as raised:
                saved_roles.set_role(SYSTEM,*args)
            self.assertEqual(str(raised.exception), code)
        self.assertFalse((self.home / '.config').exists())

    def test_xdg_config_home_is_respected_only_when_absolute(self):
        with mock.patch.dict(os.environ, {'XDG_CONFIG_HOME': 'relativo'}):
            self.assertTrue(str(saved_roles.path(SYSTEM)).startswith(str(self.home / '.config')))
        with mock.patch.dict(os.environ, {'XDG_CONFIG_HOME': str(self.home / 'cfg')}):
            self.assertTrue(str(saved_roles.path(SYSTEM)).startswith(str(self.home / 'cfg')))

    def test_invalid_values_are_rejected_with_a_code(self):
        cases = [(('nope', 'claude', '', 'high'), 'invalid-role'), (('plan', 'nope', '', 'high'), 'invalid-agent'),
                 (('plan', 'claude', '--x', 'high'), 'invalid-model'), (('plan', 'claude', 'a b', 'high'), 'invalid-model'),
                 (('plan', 'pi', '', 'max'), 'invalid-effort')]
        for args, code in cases:
            with self.subTest(args=args), self.assertRaises(Failure) as raised:
                saved_roles.set_role(SYSTEM,*args)
            self.assertEqual(str(raised.exception), code)
        self.assertFalse((self.home / '.config').exists())

    def test_corrupt_file_falls_back_to_defaults_and_is_reported(self):
        path = saved_roles.path(SYSTEM)
        path.parent.mkdir(parents=True)
        for text in ('{no json', '[]', json.dumps({'roles': {'plan': {'agent': 'x'}}})):
            with self.subTest(text=text):
                path.write_text(text, encoding='utf-8')
                roles, invalid = saved_roles.load(SYSTEM)
                self.assertTrue(invalid)
                self.assertEqual(roles, saved_roles.defaults())

    def test_an_invalid_entry_does_not_discard_the_valid_ones_after_it(self):
        saved = {'agent': 'pi', 'model': 'm-1', 'effort': 'low'}
        self.write_roles({'plan': {'agent': 'x'}, 'code': saved, 'review': 5, 'simple': saved})
        roles, invalid = saved_roles.load(SYSTEM)
        self.assertTrue(invalid)
        self.assertEqual((roles['plan'], roles['code'], roles['review'], roles['simple']),
                         (saved_roles.defaults()['plan'], saved, saved_roles.defaults()['review'], saved))

    def test_symlinked_config_is_not_followed(self):
        path = saved_roles.path(SYSTEM)
        path.parent.mkdir(parents=True)
        target = self.home / 'otro.json'
        target.write_text(json.dumps({'roles': {'plan': {'agent': 'pi', 'model': '', 'effort': 'low'}}}), encoding='utf-8')
        path.symlink_to(target)
        roles, invalid = saved_roles.load(SYSTEM)
        self.assertTrue(invalid)
        self.assertEqual(roles['plan']['agent'], 'claude')

    def test_symlinked_directory_is_neither_read_nor_written_through(self):
        elsewhere = self.home / 'elsewhere'
        elsewhere.mkdir()
        (elsewhere / 'roles.json').write_text(
            json.dumps({'roles': {'plan': {'agent': 'pi', 'model': '', 'effort': 'low'}}}), encoding='utf-8')
        folder = self.config_dir()
        folder.parent.mkdir(parents=True)
        folder.symlink_to(elsewhere, target_is_directory=True)
        roles, invalid = saved_roles.load(SYSTEM)
        self.assertTrue(invalid)
        self.assertEqual(roles['plan']['agent'], 'claude')
        with self.assertRaises(Failure) as raised:
            saved_roles.set_role(SYSTEM,'code', 'codex', '', 'high')
        self.assertEqual(str(raised.exception), 'write-failed')
        self.assertEqual([p.name for p in elsewhere.iterdir()], ['roles.json'])

    def test_existing_directory_gets_private_permissions(self):
        folder = self.config_dir()
        folder.mkdir(parents=True)
        folder.chmod(0o755)
        saved_roles.set_role(SYSTEM,'code', 'codex', '', 'high')
        self.assertEqual(stat.S_IMODE(folder.stat().st_mode), 0o700)

    def test_file_is_synced_before_it_replaces_the_old_one_and_the_folder_after(self):
        events = []
        real_fsync, real_replace = os.fsync, os.replace

        def fsync(descriptor):
            events.append('fsync')
            return real_fsync(descriptor)

        def replace(*args, **kwargs):
            events.append('replace')
            return real_replace(*args, **kwargs)

        with mock.patch.object(adapter.os, 'fsync', fsync), mock.patch.object(adapter.os, 'replace', replace):
            saved_roles.set_role(SYSTEM,'code', 'codex', '', 'high')
        self.assertEqual(events, ['fsync', 'replace', 'fsync'])

    def test_failed_write_leaves_no_temporary_file(self):
        with mock.patch.object(adapter.os, 'replace', side_effect=OSError), self.assertRaises(Failure) as raised:
            saved_roles.set_role(SYSTEM,'code', 'codex', '', 'high')
        self.assertEqual(str(raised.exception), 'write-failed')
        self.assertEqual(list(self.config_dir().iterdir()), [])


class UsageTests(BackendCase):
    def test_codex_and_antigravity_limits(self):
        rows = {row['id']: row for row in agent_usage.usage(SYSTEM)['usage']}
        codex = rows['codex']
        self.assertEqual(codex['state'], 'ok')
        self.assertEqual([(w['label'], w['used']) for w in codex['limits']], [('5h', 41), ('7d', 7)])
        self.assertTrue(55 <= codex['limits'][0]['resetMinutes'] <= 60)
        agy = rows['antigravity']
        self.assertEqual([(w['label'], w['used'], w['group']) for w in agy['limits']],
                         [('5h', 20, 'Gemini Models'), ('7d', 10, 'Gemini Models')])

    def test_claude_usage_is_left_out_without_reading_credentials(self):
        rows = {row['id']: row for row in agent_usage.usage(SYSTEM)['usage']}
        self.assertEqual(rows['claude'], {'id': 'claude', 'state': 'needs-credentials', 'limits': []})
        self.assertNotIn('pi', rows)  # no instalado: no se consulta

    def test_codex_error_is_a_state_not_a_crash(self):
        (self.home / 'codex-fail').write_text('', encoding='utf-8')
        rows = {row['id']: row for row in agent_usage.usage(SYSTEM)['usage']}
        self.assertEqual(rows['codex']['state'], 'usage-failed')

    def test_codex_reply_with_a_list_of_buckets_is_a_state_not_a_crash(self):
        (self.home / 'codex-list').write_text('', encoding='utf-8')
        rows = {row['id']: row for row in agent_usage.usage(SYSTEM)['usage']}
        self.assertEqual(rows['codex']['state'], 'usage-failed')

    def test_absurdly_nested_json_from_codex_is_skipped(self):
        (self.home / 'codex-deep').write_text('', encoding='utf-8')
        rows = {row['id']: row for row in agent_usage.usage(SYSTEM)['usage']}
        self.assertEqual(rows['codex']['state'], 'ok')

    def test_codex_timeout_kills_the_child(self):
        fake(self.bin, 'codex', SLEEPER)
        started = time.monotonic()
        with mock.patch.object(agent_usage, 'USAGE_SECONDS', 2):
            row = agent_usage.usage_of(SYSTEM,{'id': 'codex', 'binary': str(self.bin / 'codex')})
        self.assertLess(time.monotonic() - started, 10)
        self.assertEqual(row['state'], 'usage-timeout')
        self.assertTrue(wait_dead(self.pid()))

    def test_antigravity_timeout_kills_the_child(self):
        fake(self.bin, 'agy', SLEEPER)
        with mock.patch.object(agent_usage, 'USAGE_SECONDS', 2):
            row = agent_usage.usage_of(SYSTEM,{'id': 'antigravity', 'binary': str(self.bin / 'agy')})
        self.assertEqual(row['state'], 'usage-failed')
        self.assertTrue(wait_dead(self.pid()))

    def test_antigravity_output_over_the_limit_is_a_failure(self):
        fake(self.bin, 'agy', "print('Gemini Models\\t5h\\t80%\\t' * 20000)\n")
        row = agent_usage.usage_of(SYSTEM,{'id': 'antigravity', 'binary': str(self.bin / 'agy')})
        self.assertEqual(row, {'id': 'antigravity', 'state': 'usage-failed', 'limits': []})

    def test_reset_parsing(self):
        self.assertIsNone(agent_usage.seconds_left(True))
        self.assertIsNone(agent_usage.seconds_left('no es fecha'))
        self.assertAlmostEqual(agent_usage.seconds_left(time.time() * 1000 + 60000), 60, delta=2)
        self.assertGreater(agent_usage.seconds_left('2999-01-01T00:00:00Z'), 0)

    def test_absurd_resets_are_unknown_not_a_crash(self):
        for reset in (10**400, -10**400, 1e300, float('inf'), float('nan'), 10**15, 0, -5, 1e14,
                      '9999-12-31T23:59:59+23:59', '0001-01-01T00:00:00Z', '0001-01-01T00:00:00-23:59', '2999-13-45'):
            with self.subTest(reset=reset):
                left = agent_usage.seconds_left(reset)
                self.assertTrue(left is None or isinstance(left, float), left)
                row = agent_usage.limit_row('5h', 10, reset)  # resetMinutes siempre entero o None
                self.assertTrue(row['resetMinutes'] is None or isinstance(row['resetMinutes'], int))
        for reset in (10**400, 1e300, float('inf'), float('nan'), 10**15):
            self.assertIsNone(agent_usage.seconds_left(reset))

    def test_a_huge_reset_from_codex_keeps_the_whole_usage_alive(self):
        # Antes: OverflowError en un entero enorme, sin capturar, y usage() caía entero.
        huge = {'rateLimits': {'primary': {'usedPercent': 10, 'windowDurationMins': 300, 'resetsAt': 10**400},
                               'secondary': {'usedPercent': 20, 'windowDurationMins': 10080, 'resetsAt': 1e300}}}
        rows = agent_usage.codex_limits(huge)
        self.assertEqual([(w['label'], w['used'], w['resetMinutes']) for w in rows], [('5h', 10, None), ('7d', 20, None)])
        with mock.patch.object(agent_usage, 'codex_request', return_value=huge):
            result = agent_usage.usage(SYSTEM)
        by_id = {row['id']: row for row in result['usage']}
        self.assertEqual(by_id['codex']['state'], 'ok')
        self.assertEqual(set(by_id), {'claude', 'codex', 'antigravity'})

    def test_an_unexpected_value_fails_only_that_agents_usage(self):
        for error in (OverflowError, ValueError, TypeError):
            with self.subTest(error=error), mock.patch.object(agent_usage, 'codex_request', side_effect=error('x')):
                by_id = {row['id']: row for row in agent_usage.usage(SYSTEM)['usage']}
            self.assertEqual(by_id['codex'], {'id': 'codex', 'state': 'usage-failed', 'limits': []})
            self.assertEqual(by_id['antigravity']['state'], 'ok')

    def test_antigravity_iso_resets_and_groups(self):
        text = ('Gemini Models\t5h\t80%\t2999-01-01T00:00:00Z\n'
                'Claude and GPT models\tWeekly\t50\t2000-01-01T00:00:00Z\n'
                'Claude and GPT models\t5h\t120%\t\n')
        first, second = agent_usage.antigravity_limits(text)
        self.assertEqual((first['label'], first['used'], first['group']), ('5h', 20, 'Gemini Models'))
        self.assertIsInstance(first['resetMinutes'], int)
        self.assertGreater(first['resetMinutes'], 0)
        self.assertEqual((second['label'], second['used'], second['group']), ('7d', 50, 'Claude and GPT models'))
        self.assertIsNone(second['resetMinutes'])  # ya pasó

    def test_untrusted_limits_are_filtered(self):
        response = {'rateLimits': {'primary': {'usedPercent': 120, 'windowDurationMins': 300},
                                   'secondary': {'usedPercent': 'x', 'windowDurationMins': 10080}}}
        self.assertEqual(agent_usage.codex_limits(response), [])
        self.assertEqual(agent_usage.codex_limits('basura'), [])

    def test_codex_buckets_of_any_shape_never_raise(self):
        good = {'primary': {'usedPercent': 10, 'windowDurationMins': 300}}
        self.assertEqual([(w['label'], w['used']) for w in agent_usage.codex_limits({'rateLimitsByLimitId': {'codex': good}})],
                         [('5h', 10)])
        self.assertEqual(agent_usage.codex_limits({'rateLimitsByLimitId': {'otro': good}, 'rateLimits': good})[0]['used'], 10)
        self.assertEqual(agent_usage.codex_limits({'rateLimitsByLimitId': {'codex': ['x']}, 'rateLimits': good})[0]['used'], 10)
        for response in ({'rateLimitsByLimitId': []}, {'rateLimitsByLimitId': 'x'}, {'rateLimitsByLimitId': {'codex': 'x'}},
                         {'rateLimitsByLimitId': {'codex': {'primary': 'x', 'secondary': []}}}, {'rateLimits': 5},
                         {'rateLimits': ['x']}, [], None, 7):
            with self.subTest(response=response):
                self.assertEqual(agent_usage.codex_limits(response), [])

    def test_unusual_window_lengths_are_labelled_in_minutes(self):
        rows = agent_usage.codex_limits({'rateLimits': {'primary': {'usedPercent': 5, 'windowDurationMins': 60}}})
        self.assertEqual(rows[0]['label'], '60m')


class LaunchTests(BackendCase):
    def launched(self, *args, returncode=0):
        with mock.patch.object(adapter.subprocess, 'run', return_value=mock.Mock(returncode=returncode)) as run:
            result = cli.launch(SYSTEM,*args)
        return result, run.call_args

    @staticmethod
    def terminal(call):
        """Lo que va tras `--`: la terminal y su orden, sin las opciones de systemd-run."""
        command = call.args[0]
        return command[command.index('--') + 1:]

    def test_opens_the_agent_in_foot_in_its_own_user_unit(self):
        _, call = self.launched('claude')
        command = call.args[0]
        self.assertEqual(command[:4], [adapter.SYSTEMD_RUN, '--user', '--collect', '--quiet'])
        self.assertIn('Type=exec', command)  # systemd-run vuelve en cuanto la terminal está en marcha
        self.assertIn('--expand-environment=no', command)
        self.assertIn(f'--working-directory={self.home}', command)
        self.assertEqual(self.terminal(call), [str(self.bin / 'foot'), '--app-id', 'swayshell-ai-team', '-e', str(self.bin / 'claude')])
        self.assertNotIn('shell', call.kwargs)
        self.assertEqual(call.kwargs['cwd'], self.home)
        self.assertEqual(call.kwargs['timeout'], adapter.LAUNCH_TIMEOUT)

    def test_the_terminal_does_not_live_in_the_shells_own_unit(self):
        # Sin systemd-run la terminal quedaría en el cgroup de swayshell.service y moriría al reiniciarlo.
        with mock.patch.object(adapter.subprocess, 'Popen') as popen, \
                mock.patch.object(adapter.subprocess, 'run', return_value=mock.Mock(returncode=0)) as run:
            cli.launch(SYSTEM,'claude')
        popen.assert_not_called()
        self.assertEqual(run.call_args.args[0][0], adapter.SYSTEMD_RUN)

    GRAPHICS: ClassVar[dict] = {'WAYLAND_DISPLAY': 'wayland-1', 'SWAYSOCK': '/run/user/1000/sway-ipc.sock', 'DISPLAY': ':0',
                'XAUTHORITY': '/run/user/1000/xauth', 'XDG_CURRENT_DESKTOP': 'sway', 'XDG_SESSION_TYPE': 'wayland',
                'XDG_RUNTIME_DIR': '/run/user/1000', 'DBUS_SESSION_BUS_ADDRESS': 'unix:path=/run/user/1000/bus'}

    @staticmethod
    def forwarded(call):
        return {item.removeprefix('--setenv=') for item in call.args[0] if item.startswith('--setenv=')}

    @staticmethod
    def decoy(name):
        """Un valor distinto por variable y que no puede coincidir por casualidad con ningún otro texto de la orden."""
        return f'{name.lower()}-{uuid.uuid4().hex}'

    def test_only_the_graphics_language_and_path_reach_the_unit_by_name_never_by_value(self):
        names = [*self.GRAPHICS, 'LANG', 'LANGUAGE', 'LC_TIME', 'XDG_CONFIG_HOME']
        extra = {name: self.decoy(name) for name in names}
        extra['LANG'] = 'es_ES.UTF-8'  # un LANG UTF-8 se respeta tal cual; el resto, valores únicos
        with mock.patch.dict(os.environ, extra):
            _, call = self.launched('claude')
        setenv = self.forwarded(call)
        self.assertEqual(setenv, {*extra, 'PATH', 'HOME'})
        self.assertNotIn('=', ''.join(setenv))
        argv = ' '.join(call.args[0])
        for name, value in extra.items():  # los argumentos se ven en /proc: solo los nombres
            if name != 'LANG':
                self.assertNotIn(value, argv, name)
        self.assertNotIn(str(self.home), argv.replace(f'--working-directory={self.home}', ''))
        self.assertEqual(call.kwargs['env'], {**extra, 'PATH': str(self.bin), 'HOME': str(self.home)})

    def test_keys_tokens_proxies_and_the_shells_own_variables_are_not_forwarded(self):
        decoy = self.decoy('valor')
        extra = {**self.GRAPHICS, 'ANTHROPIC_API_KEY': decoy, 'OPENAI_API_KEY': decoy, 'GH_TOKEN': decoy,
                 'MI_TOKEN': decoy, 'AWS_SECRET_ACCESS_KEY': decoy, 'HTTPS_PROXY': f'http://usuario:{decoy}@proxy.test:3128',
                 'ALL_PROXY': decoy, 'SSL_CERT_FILE': '/etc/ca.pem', 'SSH_AUTH_SOCK': '/run/agent',
                 'INVOCATION_ID': 'x', 'NOTIFY_SOCKET': '/run/x', 'SYSTEMD_EXEC_PID': '7', 'LISTEN_FDS': '1', 'PWD': '/x',
                 'MALA-VARIABLE': 'x', 'LC_': 'x', 'LC_minuscula': 'x'}
        with mock.patch.dict(os.environ, extra):
            _, call = self.launched('claude')
        setenv = self.forwarded(call)
        self.assertEqual(setenv, {*self.GRAPHICS, 'PATH', 'HOME'})
        self.assertNotIn(decoy, ' '.join(call.args[0]))
        self.assertEqual(set(call.kwargs['env']), setenv)  # tampoco llegan al propio systemd-run
        self.assertNotIn(decoy, ' '.join(call.kwargs['env'].values()))
        for name in (n for n in extra if n.endswith(('_KEY', '_TOKEN', '_PROXY')) or n.startswith('AWS_')):
            self.assertNotIn(name, setenv)

    def test_values_systemd_would_reject_are_dropped_not_fatal(self):
        # No va en os.environ (un NUL no puede ser variable de entorno): se simula el entorno de la sesión.
        session = {'WAYLAND_DISPLAY': 'wayland-1', 'DISPLAY': ':0\x01', 'XAUTHORITY': 'a\x00b', 'LANGUAGE': 'es\x1b[0m',
                   'LC_TIME': 'x\udcff', 'XDG_SESSION_TYPE': 'x\x7f', 'XDG_CURRENT_DESKTOP': 'a\tb\nc',
                   'DBUS_SESSION_BUS_ADDRESS': 'x' * (adapter.LAUNCH_VALUE_LIMIT + 1),
                   'PATH': str(self.bin), 'HOME': str(self.home)}
        with mock.patch.object(adapter,'session_environment', return_value=session):
            _, call = self.launched('claude')
        self.assertEqual(self.forwarded(call), {'WAYLAND_DISPLAY', 'XDG_CURRENT_DESKTOP', 'PATH', 'HOME'})  # \t y \n sí valen

    def test_a_clean_value_at_the_limit_is_kept(self):
        self.assertTrue(adapter.acceptable('x' * adapter.LAUNCH_VALUE_LIMIT))
        self.assertTrue(adapter.acceptable(''))
        self.assertTrue(adapter.acceptable('es_ES.UTF-8'))
        self.assertTrue(adapter.acceptable('ñandú'))
        for bad in ('\x00', 'a\x1fb', '\x7f', '\x85', '\udc80'):
            self.assertFalse(adapter.acceptable(bad), repr(bad))

    def test_the_limit_counts_bytes_not_characters(self):
        limit = adapter.LAUNCH_VALUE_LIMIT
        self.assertTrue(adapter.acceptable('ñ' * (limit // 2)))  # 2 bytes cada una: justo en el límite
        self.assertFalse(adapter.acceptable('ñ' * (limit // 2 + 1)))  # menos de `limit` caracteres, pero más de `limit` bytes
        self.assertTrue(adapter.acceptable('x' * (limit - 2) + 'ñ'))
        self.assertFalse(adapter.acceptable('x' * (limit - 1) + 'ñ'))  # `limit` caracteres, `limit + 1` bytes
        self.assertFalse(adapter.acceptable('€' * (limit // 3 + 1)))  # 3 bytes cada una
        with mock.patch.dict(os.environ, {'XDG_CURRENT_DESKTOP': 'ñ' * (limit // 2 + 1), 'WAYLAND_DISPLAY': 'wayland-1'}):
            _, call = self.launched('claude')
        self.assertEqual(self.forwarded(call), {'WAYLAND_DISPLAY', 'PATH', 'HOME'})

    def test_relative_and_empty_path_entries_are_not_forwarded(self):
        # La unidad arranca con --working-directory=HOME: una entrada vacía o `.` buscaría ejecutables allí.
        path = os.pathsep.join(['', '.', 'bin', '../x', str(self.bin), '', '/usr/bin', './local'])
        with mock.patch.dict(os.environ, {'PATH': path}):
            _, call = self.launched('claude')
            self.assertEqual(adapter.launch_environment()['PATH'], os.pathsep.join([str(self.bin), '/usr/bin']))
        self.assertEqual(call.kwargs['env']['PATH'], os.pathsep.join([str(self.bin), '/usr/bin']))
        self.assertIn('--setenv=PATH', call.args[0])

    def test_a_path_without_absolute_entries_is_not_forwarded_at_all(self):
        # find_binary tiene su propia entrada de respaldo (~/.local/bin): el agente está allí.
        local = self.home / '.local' / 'bin'
        local.mkdir(parents=True)
        fake(local, 'claude', "print('2.5.0 (Claude Code)')\n")
        fake(local, 'foot', 'pass\n')
        with mock.patch.dict(os.environ, {'PATH': os.pathsep.join(['', '.', 'bin'])}):
            _, call = self.launched('claude')
        self.assertNotIn('PATH', call.kwargs['env'])
        self.assertNotIn('--setenv=PATH', call.args[0])
        self.assertIn('--setenv=HOME', call.args[0])

    def test_systemd_run_failures_are_reported(self):
        with self.assertRaises(Failure) as raised:
            self.launched('claude', returncode=1)
        self.assertEqual(str(raised.exception), 'launch-failed')
        for error in (subprocess.TimeoutExpired('systemd-run', 10), FileNotFoundError()):
            with self.subTest(error=error), mock.patch.object(adapter.subprocess, 'run', side_effect=error), \
                    self.assertRaises(Failure) as raised:
                cli.launch(SYSTEM,'claude')
            self.assertEqual(str(raised.exception), 'launch-failed')

    def test_role_adds_model_and_effort_per_agent(self):
        saved_roles.set_role(SYSTEM,'code', 'codex', 'gpt-6', 'high')
        _, call = self.launched('codex', 'code')
        self.assertEqual(self.terminal(call)[5:], ['-m', 'gpt-6', '-c', 'model_reasoning_effort="high"'])
        saved_roles.set_role(SYSTEM,'plan', 'claude', '', 'max')
        _, call = self.launched('claude', 'plan')
        self.assertEqual(self.terminal(call)[5:], ['--effort', 'max'])
        saved_roles.set_role(SYSTEM,'plan', 'claude', 'opus', 'low')
        _, call = self.launched('claude', 'plan')
        self.assertEqual(self.terminal(call)[5:], ['--model', 'opus', '--effort', 'low'])

    def test_pi_uses_thinking(self):
        fake(self.bin, 'pi', 'pass\n')
        saved_roles.set_role(SYSTEM,'simple', 'pi', 'modelo-1', 'medium')
        _, call = self.launched('pi', 'simple')
        self.assertEqual(self.terminal(call)[5:], ['--model', 'modelo-1', '--thinking', 'medium'])
        saved_roles.set_role(SYSTEM,'simple', 'pi', '', 'low')
        _, call = self.launched('pi', 'simple')
        self.assertEqual(self.terminal(call)[5:], ['--thinking', 'low'])

    def test_antigravity_effort_is_part_of_the_model(self):
        saved_roles.set_role(SYSTEM,'review', 'antigravity', 'gemini-x', 'low')
        _, call = self.launched('antigravity', 'review')
        self.assertEqual(self.terminal(call)[5:], ['--model', 'gemini-x-low'])

    def test_antigravity_without_a_model_has_no_effort_to_apply(self):
        saved_roles.set_role(SYSTEM,'review', 'antigravity', '', 'xhigh')
        _, call = self.launched('antigravity', 'review')
        self.assertEqual(self.terminal(call), [str(self.bin / 'foot'), '--app-id', 'swayshell-ai-team', '-e', str(self.bin / 'agy')])

    def test_agent_does_not_inherit_the_forced_c_locale(self):
        conf = Path(self.temp.name) / 'locale.conf'
        conf.write_text('LANG=es_ES.UTF-8\n', encoding='utf-8')
        with mock.patch.dict(os.environ, {'LC_ALL': 'C', 'LANG': 'C', 'HTTPS_PROXY': 'http://proxy.test:3128'}), \
                mock.patch.object(adapter,'LOCALE_FILE', conf):
            _, call = self.launched('claude')
        env = call.kwargs['env']
        self.assertNotIn('LC_ALL', env)
        self.assertEqual(env['LANG'], 'es_ES.UTF-8')
        self.assertNotIn('HTTPS_PROXY', env)  # lo que no está en la lista blanca no pasa
        self.assertNotIn('NO_COLOR', env)
        self.assertIn('--setenv=LANG', call.args[0])  # el idioma corregido llega a la unidad de la terminal
        self.assertNotIn('--setenv=LC_ALL', call.args[0])

    def test_refusals(self):
        saved_roles.set_role(SYSTEM,'code', 'codex', '', 'high')
        cases = [(('nope',), 'invalid-agent'), (('claude', 'nope'), 'invalid-role'), (('pi',), 'not-installed'),
                 (('claude', 'code'), 'role-other-agent')]
        for args, code in cases:
            with self.subTest(args=args), mock.patch.object(adapter.subprocess, 'run') as run:
                with self.assertRaises(Failure) as raised:
                    cli.launch(SYSTEM,*args)
                self.assertEqual(str(raised.exception), code)
                run.assert_not_called()
        (self.bin / 'foot').unlink()
        with self.assertRaises(Failure) as raised:
            cli.launch(SYSTEM,'claude')
        self.assertEqual(str(raised.exception), 'no-terminal')

    def test_spawn_error_is_reported(self):
        with mock.patch.object(adapter.subprocess, 'run', side_effect=OSError), self.assertRaises(Failure) as raised:
            cli.launch(SYSTEM,'claude')
        self.assertEqual(str(raised.exception), 'launch-failed')


class CredentialTests(BackendCase):
    SENTINEL = 'TOKEN-CENTINELA-1234'
    SECRET_FILES = ('.claude/.credentials.json', '.codex/auth.json', '.pi/agent/auth.json', '.gemini/oauth_creds.json',
                    '.config/gcloud/credentials.db', '.local/share/keyrings/login.keyring')
    MARKERS = ('credentials', 'auth.json', 'oauth', 'keyring', 'gcloud', '/.claude', '/.codex', '/.pi/', '/.gemini')

    def test_no_command_opens_a_credential_file(self):
        for relative in self.SECRET_FILES:
            path = self.home / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(self.SENTINEL, encoding='utf-8')
        opened = []
        real_os_open, real_open = os.open, io.open

        def spy_os_open(path, *args, **kwargs):
            opened.append(str(path))
            return real_os_open(path, *args, **kwargs)

        def spy_open(file, *args, **kwargs):  # file puede ser un descriptor (os.fdopen)
            opened.append(str(file))
            return real_open(file, *args, **kwargs)

        with mock.patch.object(os, 'open', spy_os_open), mock.patch.object(io, 'open', spy_open), \
                mock.patch('builtins.open', spy_open):
            results = [cli.status(SYSTEM), agent_usage.usage(SYSTEM),
                       saved_roles.set_role(SYSTEM, 'code', 'codex', 'gpt-6', 'high')]
            with mock.patch.object(adapter.subprocess, 'run', return_value=mock.Mock(returncode=0)):
                results.append(cli.launch(SYSTEM,'codex', 'code'))
        self.assertEqual({row['id'] for row in results[1]['usage']}, {'claude', 'codex', 'antigravity'})  # sí se ejecutó todo
        self.assertTrue(any('ai-team' in path for path in opened), 'el espía no vio ni la configuración propia')
        for path in opened:
            for marker in self.MARKERS:
                self.assertNotIn(marker, path.lower(), path)
        self.assertNotIn(self.SENTINEL, json.dumps(results))


class CommandLineTests(BackendCase):
    def run_main(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = cli.main(SYSTEM,list(args))
        return code, json.loads(out.getvalue())

    def test_json_envelopes(self):
        code, data = self.run_main('set-role', 'plan', 'pi', '', 'low')
        self.assertEqual((code, data['ok'], data['roles']['plan']['agent']), (0, True, 'pi'))
        code, data = self.run_main('set-role', 'plan', 'pi', '', 'max')
        self.assertEqual((code, data), (1, {'ok': False, 'error': 'invalid-effort'}))

    def test_a_model_that_looks_like_an_option_reaches_set_role_and_is_refused_with_its_code(self):
        # Sale del campo de texto del panel: argparse no debe tomarlo por una opción (código 2, sin JSON, y el panel
        # mostraría "unreadable" en vez de "invalid-model").
        for model in ('-x', '--x', '-h', '--help', '-', '--'):
            with self.subTest(model=model):
                code, data = self.run_main('set-role', 'plan', 'claude', model, 'high')
                self.assertEqual((code, data), (1, {'ok': False, 'error': 'invalid-model'}))
        self.assertFalse((self.home / '.config').exists())

    def test_set_role_needs_its_four_values(self):
        for values in ((), ('plan',), ('plan', 'pi', '', 'low', 'extra')):
            with self.subTest(values=values), contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                cli.main(SYSTEM,['set-role', *values])

    def test_an_unexpected_failure_is_still_one_json_line(self):
        with mock.patch.object(cli, 'status', side_effect=RuntimeError('boom')):
            code, data = self.run_main('status')
        self.assertEqual((code, data), (1, {'ok': False, 'error': 'internal'}))

    def test_odd_codex_reply_does_not_break_the_usage_command(self):
        (self.home / 'codex-list').write_text('', encoding='utf-8')
        code, data = self.run_main('usage')
        self.assertEqual((code, data['ok']), (0, True))
        self.assertEqual({row['id']: row['state'] for row in data['usage']}['codex'], 'usage-failed')

    def test_runs_isolated_without_writing_bytecode(self):
        copy = Path(self.temp.name) / 'copia'
        for folder in ('core', 'swayshell'):
            shutil.copytree(ROOT / folder, copy / folder, ignore=shutil.ignore_patterns('__pycache__'))
        before = sorted(p.relative_to(copy) for p in copy.rglob('*'))
        done = subprocess.run([sys.executable, '-I', '-B', str(copy / 'swayshell' / 'ai_team.py'), 'status'],  # noqa: S603
                              env={'HOME': str(self.home), 'PATH': str(self.bin)}, cwd=self.home, capture_output=True,
                              text=True, timeout=60, check=False)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertTrue(json.loads(done.stdout)['ok'])
        self.assertEqual(sorted(p.relative_to(copy) for p in copy.rglob('*')), before)


if __name__ == '__main__':
    unittest.main()
