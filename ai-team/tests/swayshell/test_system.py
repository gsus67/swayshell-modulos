"""El adaptador de SwayShell cumple el contrato y protege sus archivos; HOME temporal y programas simulados."""

import sys

sys.dont_write_bytecode = True

import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from core.system import Unavailable, Untrusted
from swayshell import system as adapter

from tests.contract import LIMIT, SystemContract


class SwayshellSystemTests(SystemContract, unittest.TestCase):
    def make_system(self):
        self.home = self.scratch / 'home'
        self.bin = self.scratch / 'bin'
        self.home.mkdir()
        self.bin.mkdir()
        env = mock.patch.dict(os.environ, {'HOME': str(self.home), 'PATH': str(self.bin)}, clear=True)
        env.start()
        self.addCleanup(env.stop)
        locale = mock.patch.object(adapter, 'LOCALE_FILE', self.scratch / 'sin-locale.conf')
        locale.start()
        self.addCleanup(locale.stop)
        return adapter.SwayshellSystem()

    def make_program(self, name, code):
        path = self.bin / name
        path.write_text(f'#!{sys.executable}\n{code}', encoding='utf-8')
        path.chmod(path.stat().st_mode | stat.S_IXUSR)
        return str(path)

    def test_the_names_it_gives(self):
        self.assertEqual((self.system.client_name, self.system.terminal_name), ('swayshell-ai-team', 'foot'))

    def test_the_folder_is_0700_and_the_file_0600(self):
        path = self.system.folders().config / 'dato'
        path.parent.mkdir(parents=True, mode=0o755)
        path.parent.chmod(0o755)
        self.system.write_private(path, b'x')
        self.assertEqual(stat.S_IMODE(path.parent.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)

    def test_links_and_foreign_owners_are_not_trusted(self):
        path = self.system.folders().config / 'dato'
        self.system.write_private(path, b'x')
        link = path.with_name('enlace')
        link.symlink_to(path)
        with self.assertRaises(Untrusted):
            self.system.read_private(link, LIMIT)
        with mock.patch.object(adapter.os, 'getuid', return_value=os.getuid() + 1), self.assertRaises(Untrusted):
            self.system.read_private(path, LIMIT)
        folder = path.parent.with_name('enlazada')
        folder.symlink_to(path.parent)
        with self.assertRaises(Untrusted):
            self.system.read_private(folder / 'dato', LIMIT)
        with self.assertRaises(Unavailable):
            self.system.write_private(folder / 'dato', b'y')
        self.assertEqual(path.read_bytes(), b'x')

    def test_folders_follow_the_xdg_variables(self):
        base = self.scratch / 'xdg'
        variables = {'XDG_CONFIG_HOME': 'c', 'XDG_DATA_HOME': 'd', 'XDG_STATE_HOME': 's', 'XDG_CACHE_HOME': 'k'}
        with mock.patch.dict(os.environ, {name: str(base / value) for name, value in variables.items()}):
            folders = self.system.folders()
        self.assertEqual(list(folders), [self.home, *(base / value / 'ai-team' for value in 'cdsk')])
        with mock.patch.dict(os.environ, {'XDG_CONFIG_HOME': 'relativa'}):
            folders = self.system.folders()
        self.assertEqual(folders[1:], (self.home / '.config' / 'ai-team', self.home / '.local' / 'share' / 'ai-team',
                                       self.home / '.local' / 'state' / 'ai-team', self.home / '.cache' / 'ai-team'))

    def test_the_terminal_command_carries_no_secrets(self):
        foot = self.make_program('foot', 'pass\n')
        self.assertTrue(self.system.terminal_ready())
        secret_env = {'OPENAI_API_KEY': 'sk-secreta', 'GITHUB_TOKEN': 'ghp', 'HTTPS_PROXY': 'http://u:c@h',
                      'LC_MESSAGES': 'es_ES.UTF-8'}
        with mock.patch.dict(os.environ, secret_env), \
                mock.patch.object(adapter.subprocess, 'run', return_value=mock.Mock(returncode=0)) as run:
            self.system.open_terminal(['/bin/agente', '-x'], self.home)
        command = run.call_args[0][0]
        names = sorted(run.call_args[1]['env'])
        self.assertEqual(names, ['HOME', 'LC_MESSAGES', 'PATH'])
        self.assertEqual(command, [
            adapter.SYSTEMD_RUN, '--user', '--collect', '--quiet', '-p', 'Type=exec', '--expand-environment=no',
            '--description=swayshell ai-team', f'--working-directory={self.home}',
            *(f'--setenv={name}' for name in names),
            '--', foot, '--app-id', 'swayshell-ai-team', '-e', '/bin/agente', '-x'])
        self.assertEqual(run.call_args[1]['cwd'], Path(self.home))

    def test_a_failed_launch_is_unavailable(self):
        self.make_program('foot', 'pass\n')
        for result in ({'return_value': mock.Mock(returncode=1)}, {'side_effect': OSError('x')}):
            with self.subTest(result=list(result)), mock.patch.object(adapter.subprocess, 'run', **result), \
                    self.assertRaises(Unavailable):
                self.system.open_terminal(['/bin/agente'], self.home)


class TemporaryNameTests(unittest.TestCase):
    def test_a_write_that_fails_leaves_nothing_behind(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'ai-team' / 'dato'
            with mock.patch.object(adapter.os, 'replace', side_effect=OSError('x')), self.assertRaises(Unavailable):
                adapter.SwayshellSystem().write_private(path, b'x')
            self.assertEqual(list(path.parent.iterdir()), [])


if __name__ == '__main__':
    unittest.main()
