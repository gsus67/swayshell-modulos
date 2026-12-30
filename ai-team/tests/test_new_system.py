"""Añadir un sistema es crear dos carpetas nuevas: ni un archivo existente cambia."""

import sys

sys.dont_write_bytecode = True

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from tests.test_clean import OTHER, violations

ROOT = Path(__file__).resolve().parents[1]

ADAPTER = '''"""Un sistema inventado: cumple lo justo para responder a `status`."""

from core.system import Folders, Missing, System, Unavailable


class OtroSystem(System):
    client_name = 'otro-cliente'
    terminal_name = 'otra-terminal'

    def __init__(self, base):
        self.base = base

    def folders(self):
        return Folders(*(self.base / name for name in ('home', 'config', 'data', 'state', 'cache')))

    def find(self, name):
        return ''

    def read_private(self, path, limit):
        raise Missing

    def write_private(self, path, data):
        raise Unavailable

    def capture(self, argv, seconds):
        raise Unavailable

    def dialogue(self, argv, seconds):
        raise Unavailable

    def terminal_ready(self):
        return True

    def open_terminal(self, argv, folder):
        raise Unavailable
'''

ENTRY = '''import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.cli import main
from otro.system import OtroSystem

if __name__ == '__main__':
    sys.exit(main(OtroSystem(Path('/simulado')), sys.argv[1:]))
'''


def snapshot(root):
    return {path.relative_to(root).as_posix(): path.read_bytes()
            for path in root.rglob('*') if path.is_file() and '__pycache__' not in path.parts}


class NewSystemTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.copy = Path(temp.name) / ROOT.name
        shutil.copytree(ROOT, self.copy, ignore=shutil.ignore_patterns('__pycache__'))

    def add(self, name, files):
        folder = self.copy / name
        folder.mkdir()
        for file, text in files.items():
            (folder / file).write_text(text, encoding='utf-8')
        return folder

    def test_a_new_folder_is_enough(self):
        before = snapshot(self.copy)
        self.add('otro', {'__init__.py': '', 'system.py': ADAPTER, 'ai_team.py': ENTRY})
        done = subprocess.run(  # noqa: S603 - intérprete de la prueba y script que escribe el propio test, sin shell
            [sys.executable, '-I', '-B', str(self.copy / 'otro' / 'ai_team.py'), 'status'],
            capture_output=True, text=True, timeout=60, check=False, env={'PATH': os.environ.get('PATH', '')})
        self.assertEqual(done.returncode, 0, done.stderr + done.stdout)
        result = json.loads(done.stdout)
        self.assertIs(result['ok'], True)
        self.assertEqual(result['terminalName'], 'otra-terminal')
        self.assertIs(result['terminal'], True)
        after = snapshot(self.copy)
        self.assertEqual({name: data for name, data in after.items() if name in before}, before)

    def test_each_system_may_name_itself_only_in_its_folder(self):
        self.add(OTHER, {'system.py': f'NAME = "{OTHER}"\n'})
        self.assertEqual(violations(self.copy), [])
        (self.copy / 'core' / 'extra.py').write_text(f'NAME = "{OTHER}"\n', encoding='utf-8')
        self.assertEqual(violations(self.copy), [f'core/extra.py: {OTHER}'])


if __name__ == '__main__':
    unittest.main()
