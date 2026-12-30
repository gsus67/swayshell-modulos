"""El núcleo no nombra ni toca ningún sistema: cada uno vive en su carpeta."""

import sys

sys.dont_write_bytecode = True

import ast
import re
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# Las palabras se escriben partidas para que este archivo no se delate a sí mismo.
NEVER = ('omar' + 'chy', 'hypr' + 'land', 'hypr' + 'ctl', 'way' + 'bar', 'wl' + 'ogout', 'ya' + 'y ')
SHELL = 'sw' + 'ayshell'
OTHER = 'wi' + 'ndows'
# Palabras de cada sistema: solo dentro de la carpeta que lleva su nombre y de tests/<nombre>/.
OWN = {
    SHELL: (r'(?<![a-z])sw' + r'ay', r'(?<![a-z])fo' + r'ot(?![a-z])', 'system' + 'd', 'fed' + 'ora', 'pac' + 'man',
            'ar' + 'ch linux'),
    OTHER: (OTHER, 'ws' + 'l', 'power' + 'shell'),
}
# Lo único que puede importar el núcleo: nada que toque el sistema operativo.
ALLOWED_IMPORTS = {'abc', 'argparse', 'collections', 'concurrent', 'contextlib', 'datetime', 'json', 'math', 'pathlib',
                   're', 'typing', 'unicodedata', 'core'}
FORBIDDEN_CALLS = {'open', 'read_text', 'write_text', 'read_bytes', 'write_bytes', 'mkdir'}


def owner(relative):
    """Sistema dueño de un archivo; '' si es común. Los archivos de la raíz los exige el shell."""
    parts = relative.parts
    if parts[0] == 'tests':
        return parts[1] if len(parts) > 2 else ''
    return parts[0] if len(parts) > 1 else SHELL


def violations(root):
    found = []
    for path in sorted(p for p in root.rglob('*') if p.is_file() and '__pycache__' not in p.parts):
        relative = path.relative_to(root)
        text = f'{relative}\n{path.read_text(encoding="utf-8")}'.lower()
        found += [f'{relative}: {word}' for word in NEVER if word in text]
        found += [f'{relative}: {word}' for name, words in OWN.items() if owner(relative) != name
                  for word in words if re.search(word, text)]
    return found


def impurities(source):
    """Lo que un archivo del núcleo importa o llama sin poder hacerlo."""
    found = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            found += [a.name for a in node.names if a.name.split('.')[0] not in ALLOWED_IMPORTS]
        elif isinstance(node, ast.ImportFrom):
            if node.level or (node.module or '').split('.')[0] not in ALLOWED_IMPORTS:
                found.append(node.module or '.')
        elif isinstance(node, ast.Call):
            called = node.func
            if isinstance(called, ast.Name) and called.id in FORBIDDEN_CALLS | {'__import__'}:
                found.append(called.id)
            elif isinstance(called, ast.Attribute) and called.attr in FORBIDDEN_CALLS | {'home'}:
                found.append(called.attr)
    return found


class CleanTreeTests(unittest.TestCase):
    def test_no_system_is_named_outside_its_folder(self):
        self.assertEqual(violations(ROOT), [])

    def test_the_search_finds_what_it_looks_for(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for relative in ('core/a.py', f'{SHELL}/b.py', f'tests/{SHELL}/c.py', 'tests/d.py'):
                path = root / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text('system' + 'd-run\n', encoding='utf-8')
            self.assertEqual(violations(root), ['core/a.py: system' + 'd', 'tests/d.py: system' + 'd'])
            (root / SHELL / 'b.py').write_text(NEVER[0], encoding='utf-8')
            self.assertIn(f'{SHELL}/b.py: {NEVER[0]}', violations(root))
            aur = 'ya' + 'y '  # ayudante de AUR
            (root / SHELL / 'b.py').write_text(f'{aur}-S x', encoding='utf-8')
            self.assertIn(f'{SHELL}/b.py: {aur}', violations(root))


class CorePurityTests(unittest.TestCase):
    def test_the_core_does_not_touch_the_operating_system(self):
        files = sorted((ROOT / 'core').rglob('*.py'))
        self.assertIn('system.py', [path.name for path in files])
        for path in files:
            with self.subTest(file=path.name):
                self.assertEqual(impurities(path.read_text(encoding='utf-8')), [])

    def test_the_purity_check_sees_imports_and_calls(self):
        source = 'import os\nfrom subprocess import run\nfrom . import x\nPath.home()\nopen("a")\np.write_text("a")\n'
        self.assertEqual(sorted(impurities(source)), ['.', 'home', 'open', 'os', 'subprocess', 'write_text'])


if __name__ == '__main__':
    unittest.main()
