"""Manifiesto, textos es/en, QML y reglas del paquete (sin ejecutar nada del módulo)."""

import sys

sys.dont_write_bytecode = True

import json  # noqa: E402
import os  # noqa: E402
import re  # noqa: E402
import shutil  # noqa: E402
import subprocess  # noqa: E402
import tempfile  # noqa: E402
import unittest  # noqa: E402
from pathlib import Path  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
FIELDS = {'schema', 'id', 'name', 'nameKey', 'widget', 'panel', 'packages', 'network', 'defaultEnabled',
          'defaultSection', 'settings', 'permissions'}
PERMISSIONS = {'files', 'process', 'network', 'credentials', 'auth', 'firewall', 'admin'}
FORBIDDEN = ('omar' + 'chy', 'hypr' + 'land', 'hypr' + 'ctl', 'way' + 'bar', 'wl' + 'ogout', 'ar' + 'ch linux',
             'pac' + 'man', 'ya' + 'y ', 'ws' + 'l')
SECRET_FILES = ('credentials', '.credentials.json', 'auth.json', '.claude.json', 'keyring', 'access_token', 'refresh_token')
ROLES = ('plan', 'code', 'review', 'simple')


def files():
    return [path for path in sorted(ROOT.rglob('*')) if '__pycache__' not in path.parts and path.is_file()]


def source(name):
    return (ROOT / name).read_text(encoding='utf-8')


def messages():
    body = source('Text.js').split('const messages = ', 1)[1].split(';\n\nfunction t', 1)[0]
    return json.loads(body)


def qml_files():
    return sorted(ROOT.glob('*.qml'))


class ManifestTests(unittest.TestCase):
    def setUp(self):
        self.manifest = json.loads(source('module.json'))

    def test_schema_one_without_unknown_keys(self):
        self.assertEqual(self.manifest['schema'], 1)
        self.assertLessEqual(set(self.manifest), FIELDS)
        self.assertEqual(self.manifest['id'], ROOT.name)
        self.assertLessEqual(set(self.manifest['permissions']), PERMISSIONS)
        self.assertEqual(len(set(self.manifest['permissions'])), len(self.manifest['permissions']))

    def test_network_modules_start_disabled(self):
        self.assertIs(self.manifest['network'], True)
        self.assertIs(self.manifest['defaultEnabled'], False)

    def test_qml_files_exist_with_valid_names(self):
        for key in ('widget', 'panel'):
            name = self.manifest[key]
            self.assertRegex(name, r'[A-Z][A-Za-z0-9_]{0,63}\.qml')
            self.assertTrue((ROOT / name).is_file())

    def test_only_fedora_packages_and_no_credential_permission(self):
        self.assertEqual(set(self.manifest['packages']['required']) | set(self.manifest['packages'].get('optional', [])),
                         {'python3', 'foot'})
        self.assertNotIn('credentials', self.manifest['permissions'])


class PackageTests(unittest.TestCase):
    def test_no_symlinks_and_within_installer_limits(self):
        total = 0
        for path in ROOT.rglob('*'):
            if '__pycache__' in path.parts:
                continue
            self.assertFalse(path.is_symlink(), path)
            self.assertLessEqual(len(path.relative_to(ROOT).parts), 8)
            total += path.stat().st_size if path.is_file() else 0
        self.assertLess(total, 5 * 1024 * 1024)
        self.assertLess(len(files()), 500)

    def test_no_other_system_names(self):
        for path in files():
            text = path.read_text(encoding='utf-8').lower()
            for word in FORBIDDEN:
                self.assertNotIn(word, text, f'{path.relative_to(ROOT)}: {word}')

    def test_license_and_readme_in_spanish(self):
        self.assertIn('MIT License', source('LICENSE'))
        readme = source('README.md')
        for fragment in ('## Qué hace', '## Qué no hace', 'Instalación', 'python3 -m unittest'):
            self.assertIn(fragment, readme)

    def test_backend_has_no_secret_names_network_or_privilege_calls(self):
        # Comprobación de texto, complementaria: la de comportamiento está en CredentialTests (test_backend.py).
        backend = source('backend/ai_team.py').lower()
        for name in SECRET_FILES:
            self.assertNotIn(name, backend.replace('needs-credentials', ''), name)
        for call in ('urllib', 'http.client', 'requests', 'socket', 'sudo', 'pkexec', 'dnf', 'os.system', 'shell=true'):
            self.assertNotIn(call, backend)

    def test_running_the_tests_leaves_no_bytecode_in_the_module(self):
        with tempfile.TemporaryDirectory() as parent:
            copy = Path(parent) / ROOT.name
            shutil.copytree(ROOT, copy, ignore=shutil.ignore_patterns('__pycache__'))
            env = {key: value for key, value in os.environ.items() if key != 'PYTHONDONTWRITEBYTECODE'}
            done = subprocess.run([sys.executable, '-m', 'unittest', 'tests.test_module.ManifestTests'],  # noqa: S603
                                  cwd=copy, env=env, capture_output=True, text=True, timeout=120, check=False)
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertEqual([str(p) for p in copy.rglob('__pycache__')], [])


class LoadTests(unittest.TestCase):
    """Nada arranca ni consulta al cargarse el módulo: todo ocurre al abrir el panel."""

    def test_widget_only_draws_the_button(self):
        self.assertNotRegex(source('Widget.qml'), r'Timer|Process|Runner|Backend|onCompleted|SplitParser')

    def test_no_timers_or_processes_outside_the_backend(self):
        for path in qml_files():
            text = path.read_text(encoding='utf-8')
            self.assertNotRegex(text, r'\bTimer\b|\bProcess\b|SplitParser|Quickshell', path.name)
            if path.name != 'Backend.qml':
                self.assertNotRegex(text, r'Runner', path.name)

    def test_only_the_panel_creates_the_backend_and_asks_on_open(self):
        for path in qml_files():
            text = path.read_text(encoding='utf-8')
            if path.name == 'Panel.qml':
                self.assertEqual(len(re.findall(r'^\s*Backend \{', text, re.MULTILINE)), 1)
                self.assertEqual(re.findall(r'Component\.onCompleted: (.+)', text), ['backend.refresh()'])
            else:
                self.assertNotRegex(text, r'^\s*Backend \{|Component\.onCompleted', path.name)
        backend = source('Backend.qml')
        self.assertEqual(len(re.findall(r'^\s*LocalRunner \{', backend, re.MULTILINE)), 1)

    def test_backend_is_run_isolated(self):
        backend = source('Backend.qml')
        self.assertIn('["-I", "-B", script]', backend)
        self.assertIn('executable: "/usr/bin/python3"', backend)

    def test_a_rejected_command_is_reported_and_the_queue_goes_on(self):
        backend = source('Backend.qml')
        self.assertIn('if (!runner.run(', backend)
        self.assertIn('fail("not-started")', backend)
        # El comportamiento (cola, finish) lo ejecuta tests/test_logic.py con node; aquí solo el texto.

    def test_the_panel_has_the_anchors_the_logic_tests_extract(self):
        # El comportamiento del campo de modelo lo ejecuta tests/test_logic.py con node: los cuerpos reales de estos
        # manejadores, leídos de Panel.qml (si falta uno, ese archivo falla al extraerlo). Aquí solo lo que la extracción
        # no comprueba: las propiedades de la fila que el arnés imita y las señales del Backend que cablean el panel.
        panel = source('Panel.qml')
        backend = source('Backend.qml')
        self.assertIn('property string typedAgent: ""', panel)
        self.assertIn('property var lastChoice: null', panel)
        self.assertRegex(backend, r'function saving\(role: string\): bool \{')
        self.assertIn('signal roleSaved(string role)', backend)
        self.assertIn('signal commandEnded()', backend)
        self.assertIn('function onCommandEnded(): void', panel)

    def test_the_panel_decides_nothing_the_view_logic_can_decide(self):
        panel = source('Panel.qml')
        self.assertIn('import "View.js" as View', panel)
        for name in ('agentChoice', 'effortChoice', 'modelEdit', 'banner', 'usageLine', 'canOpen', 'needsModelNote',
                     'effortsOf', 'roleOf', 'shownModel', 'effectiveRole', 'changesAgent', 'unchangedAction',
                     'ownsTyped'):
            self.assertIn(f'View.{name}(', panel)
        self.assertNotRegex(panel, r'\.find\(|\.includes\(|\? modelField|\?\? ')  # ni búsquedas ni elecciones del modelo en el QML

    def test_usage_rows_show_their_group(self):
        self.assertIn('Words.usageText(', source('View.js'))
        self.assertIn('View.usageLine(', source('Panel.qml'))


class TextTests(unittest.TestCase):
    def test_spanish_and_english_have_the_same_keys_and_placeholders(self):
        table = messages()
        self.assertEqual(set(table), {'es', 'en'})
        self.assertEqual(set(table['es']), set(table['en']))
        for key, text in table['es'].items():
            self.assertEqual(set(re.findall(r'\{(\w+)\}', text)), set(re.findall(r'\{(\w+)\}', table['en'][key])), key)
            self.assertTrue(text.strip() and table['en'][key].strip(), key)

    def test_the_texts_are_exactly_the_ones_in_use(self):
        used = set()
        for path in qml_files():
            text = path.read_text(encoding='utf-8')
            used |= set(re.findall(r'\btr\("([a-z0-9_]+)"(?!\s*\+)', text))  # tr("role_" + id) es un prefijo
            used |= set(re.findall(r'Words\.t\([^,]+, "(\w+)"', text))
        logic = source('Text.js').split(';\n\nfunction t', 1)[1]
        used |= set(re.findall(r'\bt\(language, "(\w+)"', logic))
        reply = source('Reply.js')
        used |= set(re.findall(r'Words\.t\(language, "(\w+)"', source('View.js')))
        used |= set(re.findall(r'\bnotice: "(\w+)"', reply))
        # Los códigos de Reply.js son constantes (también el que va en una rama de un ternario).
        self.assertNotRegex(reply, r'\{error: (?:[^}"]*\? )?"')  # ninguno suelto, ni en una rama: no se vería aquí
        constants = re.findall(r'^const [A-Z]+ = "([a-z-]+)";$', reply, re.MULTILINE)
        self.assertEqual(sorted(constants), ['aborted', 'unreadable'])
        errors = set(constants) | set(re.findall(r'\bfail\("([a-z-]+)"\)', source('Backend.qml')))
        backend = source('backend/ai_team.py')
        errors |= set(re.findall(r"Failure\('([a-z-]+)'\)", backend)) | set(re.findall(r"'error': '([a-z-]+)'", backend))
        errors -= {'usage-failed', 'usage-timeout'}  # se convierten en estado de uso, no en error
        used |= {'error_' + code.replace('-', '_') for code in errors}
        used |= {'role_' + role for role in ROLES}
        used |= {'usage_' + code.replace('-', '_').removeprefix('usage_')
                 for code in re.findall(r"'(needs-credentials|unsupported|usage-failed|usage-timeout)'", backend)}
        table = messages()['es']
        self.assertEqual(sorted(used - set(table)), [], 'textos usados que no existen')
        self.assertEqual(sorted(set(table) - used), [], 'textos que nadie usa')

    def test_text_file_is_valid_for_the_shell_catalogue_rules(self):
        self.assertTrue(source('Text.js').startswith('.pragma library'))
        self.assertNotIn('tests/test_i18n.py', source('Text.js'))


if __name__ == '__main__':
    unittest.main()
