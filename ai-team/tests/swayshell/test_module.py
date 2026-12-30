"""Manifiesto, textos es/en, QML y reglas del paquete (sin ejecutar nada del módulo)."""

import sys

sys.dont_write_bytecode = True

import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from core import team

ROOT = Path(__file__).resolve().parents[2]
FIELDS = {'schema', 'id', 'name', 'nameKey', 'widget', 'panel', 'packages', 'network', 'defaultEnabled',
          'defaultSection', 'settings', 'permissions'}
PERMISSIONS = {'files', 'process', 'network', 'credentials', 'auth', 'firewall', 'admin'}
SECRET_FILES = ('credentials', '.credentials.json', 'auth.json', '.claude.json', 'keyring', 'access_token', 'refresh_token')
ROLES = ('plan', 'code', 'code2', 'review', 'simple')


def files():
    return [path for path in sorted(ROOT.rglob('*')) if '__pycache__' not in path.parts and path.is_file()]


def source(name):
    return (ROOT / name).read_text(encoding='utf-8')


def backend_sources():
    paths = sorted((ROOT / 'core').glob('*.py')) + sorted((ROOT / 'swayshell').glob('*.py'))
    return '\n'.join(path.read_text(encoding='utf-8') for path in paths)


def messages():
    body = source('core/ui/Text.js').split('const messages = ', 1)[1].split(';\n\nfunction t', 1)[0]
    return json.loads(body)


def qml_files():
    return sorted(ROOT.rglob('*.qml'))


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

    def test_license_and_readme_in_spanish(self):
        self.assertIn('MIT License', source('LICENSE'))
        readme = source('README.md')
        for fragment in ('## Qué hace', '## Qué no hace', 'Instalación', 'python3 -m unittest'):
            self.assertIn(fragment, readme)

    def test_backend_has_no_secret_names_network_or_privilege_calls(self):
        # Comprobación de texto, complementaria: la de comportamiento está en CredentialTests (test_backend.py).
        backend = backend_sources().lower()
        for name in SECRET_FILES:
            self.assertNotIn(name, backend.replace('needs-credentials', ''), name)
        for call in ('urllib', 'http.client', 'requests', 'socket', 'sudo', 'pkexec', 'dnf', 'os.system', 'shell=true'):
            self.assertNotIn(call, backend)

    def test_running_the_tests_leaves_no_bytecode_in_the_module(self):
        with tempfile.TemporaryDirectory() as parent:
            copy = Path(parent) / ROOT.name
            shutil.copytree(ROOT, copy, ignore=shutil.ignore_patterns('__pycache__'))
            env = {key: value for key, value in os.environ.items() if key != 'PYTHONDONTWRITEBYTECODE'}
            done = subprocess.run([sys.executable, '-m', 'unittest', 'tests.swayshell.test_module.ManifestTests'],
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
            if path.name == 'AgentsPanel.qml':
                self.assertEqual(len(re.findall(r'^\s*Backend \{', text, re.MULTILINE)), 1)
                self.assertEqual(re.findall(r'Component\.onCompleted: (.+)', text), ['backend.refresh()'])
            else:
                self.assertNotRegex(text, r'^\s*Backend \{|Component\.onCompleted', path.name)
        backend = source('swayshell/Backend.qml')
        self.assertEqual(len(re.findall(r'^\s*LocalRunner \{', backend, re.MULTILINE)), 1)

    def test_backend_is_run_isolated(self):
        backend = source('swayshell/Backend.qml')
        self.assertIn('["-I", "-B", script]', backend)
        self.assertIn('executable: "/usr/bin/python3"', backend)

    def test_a_rejected_command_is_reported_and_the_queue_goes_on(self):
        backend = source('swayshell/Backend.qml')
        self.assertIn('if (!runner.run(', backend)
        self.assertIn('fail("not-started")', backend)
        # El comportamiento (cola, finish) lo ejecuta tests/swayshell/test_panel_logic.py con node; aquí solo el texto.

    def test_the_panel_has_the_anchors_the_logic_tests_extract(self):
        # El comportamiento del campo de modelo lo ejecuta tests/swayshell/test_panel_logic.py con node: los cuerpos
        # reales de estos manejadores, leídos de AgentsPanel.qml (si falta uno, ese archivo falla al extraerlo). Aquí solo
        # lo que la extracción no comprueba: las propiedades de la fila que el arnés imita y las señales del Backend que
        # cablean el panel.
        panel = source('swayshell/AgentsPanel.qml')
        backend = source('swayshell/Backend.qml')
        self.assertIn('property string typedAgent: ""', panel)
        self.assertIn('property var lastChoice: null', panel)
        self.assertRegex(backend, r'function saving\(role: string\): bool \{')
        self.assertIn('signal roleSaved(string role)', backend)
        self.assertIn('signal commandEnded()', backend)
        self.assertIn('function onCommandEnded(): void', panel)
        self.assertIn('signal rolesReplaced()', backend)
        self.assertIn('function onRolesReplaced(): void', panel)

    def test_the_panel_decides_nothing_the_view_logic_can_decide(self):
        panel = source('swayshell/AgentsPanel.qml')
        self.assertIn('import "../core/ui/View.js" as View', panel)
        for name in ('agentChoice', 'effortChoice', 'modelEdit', 'banner', 'usageLine', 'canOpen', 'needsModelNote',
                     'effortsOf', 'roleOf', 'shownModel', 'effectiveRole', 'changesAgent', 'unchangedAction',
                     'ownsTyped', 'isActive', 'roleWarnings', 'toggledRole', 'roleSummary', 'roleMarked',
                     'roleAccessibleName', 'modelLabel', 'secondCoderLabel', 'revealedY'):
            self.assertIn(f'View.{name}(', panel)
        self.assertNotRegex(panel, r'\.find\(|\.includes\(|\? modelField|\?\? ')  # ni búsquedas ni elecciones del modelo en el QML

    def test_the_panel_works_with_the_keyboard_and_names_its_controls(self):
        panel = source('swayshell/AgentsPanel.qml')
        for key in ('onReturnPressed', 'onEnterPressed', 'onSpacePressed'):
            self.assertEqual(len(re.findall(rf'Keys\.{key}:', panel)), 2, key)  # Pill y la línea de papel
        self.assertEqual(len(re.findall(r'activeFocusOnTab:', panel)), 3)  # y el campo de modelo
        self.assertEqual(len(re.findall(r'Accessible\.name:', panel)), 3)
        self.assertEqual(len(re.findall(r'Accessible\.role:', panel)), 2)
        self.assertIn('Window.activeFocusItem', panel)  # al enfocar con Tab, la vista se desplaza
        self.assertNotIn('Keys.onEscapePressed', panel)  # Escape es del panel del shell

    def test_the_panel_has_a_scroll_bar_and_only_theme_colours_without_animations(self):
        panel = source('swayshell/AgentsPanel.qml')
        self.assertIn('Controls.ScrollBar.vertical: Controls.ScrollBar {', panel)
        self.assertNotRegex(panel, r'"#|Qt\.rgba|"transparent"|Behavior on|Animation|Transition')

    def test_usage_rows_show_their_group(self):
        self.assertIn('Words.usageText(', source('core/ui/View.js'))
        self.assertIn('View.usageLine(', source('swayshell/AgentsPanel.qml'))


# Guarda contra descuidos en el código del módulo (alguien añade un Text sin texto plano, un tipo nuevo o un marcador
# con datos de terceros). No pretende frenar código ofuscado a propósito. Son reglas simples y estrictas sobre el texto
# CRUDO de cada archivo: no quitan cadenas y no hay analizador léxico, así que lo que parece una infracción (también
# dentro de una cadena) falla. Los .qml no pueden llevar comentarios (ni `//` ni `/*`): así ninguna regla tiene que
# distinguir un comentario de código.
PLAIN_LINE = 'textFormat: Text.PlainText'
COMMENT = re.compile(r'//|/\*')
# Un Text, o un componente cuya raíz es un Text (`component Caption: Text {`), o un archivo con un Text de raíz.
TEXT_OPENING = re.compile(r'(?<![\w.])Text\s*\{')
# La siguiente línea con código tras la de textFormat (se saltan las vacías) no puede continuar la expresión
# (`? ...`, `|| ...`, `.x`, `+ ...`, una plantilla con comilla invertida o un comentario).
CONTINUATION = re.compile(r'\s*(?:[?:+\-*%&|.,<>=!~^(\[{`/]|(?:as|in|instanceof)\b)')
BANNED = re.compile(r'textFormat|RichText|StyledText|MarkdownText|AutoText|createQmlObject|createComponent')
PLACEHOLDER = re.compile(r'placeholderText(?!Color\b)')
PLACEHOLDER_LINE = re.compile(r'placeholderText: Words\.t\(panel\.language, "[a-z0-9_]+"\)')  # solo un texto propio
# Tipos QML que el módulo usa hoy (los propios incluidos: Pill y Caption son `component` de AgentsPanel.qml). Un tipo
# nuevo falla hasta que alguien lo revise y lo añada aquí. Se comparan por su nombre tal cual se escribe
# (Controls.TextField).
ALLOWED_TYPES = frozenset({'Backend', 'BarModule', 'Caption', 'Column', 'Connections', 'Controls.ScrollBar',
                           'Controls.TextField', 'Flickable', 'Flow', 'Item', 'LocalRunner', 'MouseArea', 'Pill',
                           'Rectangle', 'Repeater', 'Row', 'Sway.AgentsPanel', 'Text'})
# Un tipo usado: Nombre o Calificado.Nombre (también `Behavior on x {`) seguido de su llave.
TYPE_OPENING = re.compile(r'(?<![\w.$])((?:[A-Za-z_]\w*\.)*[A-Z]\w*)(?:\s+on\s+[A-Za-z_][\w.]*)?\s*\{')
COMPONENT_DECLARATION = re.compile(r'(?<![\w.$])component\s+([A-Za-z_]\w*)\s*:')
# El tooltip del botón de la barra: toda aparición de la palabra (en cualquier mayúscula/minúscula, también como clave de
# un texto o como asignación desde JS) es esta línea entera, una única llamada completa a Words.t con una clave propia, y
# solo puede estar en Widget.qml y una sola vez en los .qml y .js (`bar_button=True` solo para ese archivo).
TOOLTIP = re.compile(r'tooltip', re.IGNORECASE)
OWN_TOOLTIP_VALUE = 'Words.t(I18n.selectedLanguage === "en" ? "en" : "es", "bar_hint")'
OWN_TOOLTIP = re.compile(r'tooltip: Words\.t\(I18n\.selectedLanguage === "en" \? "en" : "es", "[a-z0-9_]+"\)')


def used_types(text):
    """Los tipos QML que aparecen en un texto: usados (`Nombre {`) o declarados (`component Nombre:`)."""
    return {match.group(1) for pattern in (TYPE_OPENING, COMPONENT_DECLARATION) for match in pattern.finditer(text)}


def type_drift(texts):
    """(tipos sin revisar, tipos permitidos que ya nadie usa) de un conjunto de textos QML."""
    found = set().union(*(used_types(text) for text in texts))
    return found - ALLOWED_TYPES, ALLOWED_TYPES - found


def continuation_line(lines, row):
    """Número (desde 1) de la siguiente línea con código tras la línea `row` (desde 0) si continúa su expresión, o None.

    La única definición de "la siguiente línea significativa no continúa la expresión" que usan todas las reglas por
    línea (textFormat, placeholderText, tooltip): se saltan las líneas vacías.
    """
    following = row + 1
    while following < len(lines) and not lines[following].strip():
        following += 1
    if following < len(lines) and CONTINUATION.match(lines[following]):
        return following + 1
    return None


def plain_text_problems(text, qml=True, bar_button=False):
    """(código, línea) de cada incumplimiento de la política de texto plano de un `.qml` (o un `.js`), o [] si no hay.

    `qml` activa las reglas (a) y (c) y la de comentarios, que solo valen para los `.qml`; el resto vale también para
    los `.js`. `bar_button` es True solo para `Widget.qml` (el botón de la barra): es el único archivo donde puede estar
    la línea del tooltip, y una sola vez.

    Reglas sobre el texto crudo, línea a línea:
    - comentario (solo `.qml`): cualquier `//` o `/*`, en comentario, cadena o código.
    - sin-plain (a): una apertura de `Text` (también la de un componente de raíz Text) cuya línea, o la siguiente, no
      es exactamente `textFormat: Text.PlainText`.
    - continua (a): la siguiente línea con código tras esa (saltando vacías) continúa la expresión
      (`? ...`, `|| ...`, `.x`, `+ ...`, una plantilla con comilla invertida, un comentario).
    - prohibido (b): `textFormat`, un formato de texto interpretado (RichText, StyledText, MarkdownText, AutoText) o
      `createQmlObject` / `createComponent` en cualquier otra línea. En la línea de un `textFormat: Text.PlainText`
      válido solo se descarta ese fragmento: lo que haya antes en la misma línea se comprueba igual.
    - tipo (c): un tipo QML (o un `component` declarado) que no está en ALLOWED_TYPES.
    - marcador (d): `placeholderText` que no sea, solo en su línea, una llamada `Words.t(panel.language, "clave")`.
    - tooltip: la palabra `tooltip` (también `ToolTip`, una clave de texto o una asignación), contada con `findall`:
      falla si la línea no es exactamente `tooltip: Words.t(<idioma de la barra>, "clave")`, si está fuera del botón
      de la barra (`bar_button=False`), o si hay más de una aparición en la línea o en el texto.
    - continua: en (a), (d) y tooltip, la siguiente línea con código continúa la expresión (`continuation_line`).
    """
    lines = text.split('\n')
    problems, plain, tooltips = [], set(), 0
    if qml:
        for match in TEXT_OPENING.finditer(text):
            brace = text.count('\n', 0, match.end() - 1)  # línea (desde 0) de la llave
            end = text.find('\n', match.end())
            rest = text[match.end():len(text) if end < 0 else end].strip()
            if rest == PLAIN_LINE:
                row = brace
            elif rest == '' and brace + 1 < len(lines) and lines[brace + 1].strip() == PLAIN_LINE:
                row = brace + 1
            else:
                problems.append(('sin-plain', brace + 1))
                continue
            plain.add(row)
            if (continues := continuation_line(lines, row)):
                problems.append(('continua', continues))
        for pattern in (TYPE_OPENING, COMPONENT_DECLARATION):
            for match in pattern.finditer(text):
                if match.group(1) not in ALLOWED_TYPES:
                    problems.append(('tipo', text.count('\n', 0, match.start()) + 1))
    for number, row in enumerate(lines):
        # En la línea de un textFormat válido (que la termina) solo se descarta ese fragmento, no lo que haya antes.
        checked = row.rstrip()[:-len(PLAIN_LINE)] if number in plain else row
        if BANNED.search(checked):
            problems.append(('prohibido', number + 1))
        if qml and COMMENT.search(row):
            problems.append(('comentario', number + 1))
        found = len(TOOLTIP.findall(row))
        tooltips += found
        # El tooltip propio solo cabe en el botón de la barra y una vez en todo el texto: fuera de él, repetido o dos
        # veces en la misma línea, falla aunque la línea tenga la forma permitida.
        for code, present, valid in (
                ('marcador', PLACEHOLDER.search(row), PLACEHOLDER_LINE.fullmatch(row.strip())),
                ('tooltip', found, bar_button and found == tooltips == 1 and OWN_TOOLTIP.fullmatch(row.strip()))):
            if not present:
                continue
            if not valid:
                problems.append((code, number + 1))
            elif (continues := continuation_line(lines, number)):
                problems.append(('continua', continues))
    return problems


def codes(text, qml=True, bar_button=False):
    return {code for code, _ in plain_text_problems(text, qml, bar_button)}


class PlainTextTests(unittest.TestCase):
    """Nombres de modelo, versiones y mensajes llegan de terceros: ningún texto del módulo los interpreta como HTML."""

    def test_every_qml_and_js_of_the_module_keeps_plain_text(self):
        qml_paths = sorted(ROOT.rglob('*.qml'))
        js_paths = sorted(ROOT.rglob('*.js'))
        self.assertIn('Panel.qml', [path.name for path in qml_paths])
        self.assertIn('Text.js', [path.name for path in js_paths])
        seen = 0
        for path in qml_paths + js_paths:
            text = path.read_text(encoding='utf-8')
            self.assertEqual(plain_text_problems(text, path.suffix == '.qml', bar_button=path == ROOT / 'Widget.qml'), [],
                             f'{path.relative_to(ROOT)}: texto plano incumplido')
            seen += len(TEXT_OPENING.findall(text)) if path.suffix == '.qml' else 0
        self.assertGreaterEqual(seen, 6)  # la comprobación no puede quedarse sin ver los Text del panel

    def test_the_allowed_types_are_exactly_the_ones_in_use(self):
        unreviewed, unused = type_drift([path.read_text(encoding='utf-8') for path in sorted(ROOT.rglob('*.qml'))])
        self.assertEqual(sorted(unreviewed), [], 'tipos QML usados que no están en ALLOWED_TYPES')
        self.assertEqual(sorted(unused), [], 'tipos de ALLOWED_TYPES que el módulo ya no usa')

    def test_the_type_check_notices_drift(self):
        everything = '\n'.join(f'{name} {{\n}}' for name in sorted(ALLOWED_TYPES))
        self.assertEqual(type_drift([everything]), (set(), set()))
        self.assertEqual(type_drift([everything, 'Image {\n}\n']), ({'Image'}, set()))  # un tipo nuevo sin revisar
        self.assertEqual(type_drift([everything.replace('Flow {', 'flow {')]), (set(), {'Flow'}))  # un permitido sin uso
        self.assertEqual(type_drift([everything + '\ncomponent Foo: Rectangle {\n}\n']), ({'Foo'}, set()))

    def test_the_bar_button_has_its_own_tooltip(self):
        # Widget.qml usa BarModule (del shell): su tooltip solo recibe textos del módulo, nunca datos de terceros. Que
        # la palabra solo aparezca en Widget.qml, como esa línea entera y sin que nada la continúe, lo comprueba
        # plain_text_problems; aquí, que en todo el módulo (.qml y .js) aparece una sola vez, en Widget.qml, y es la
        # forma permitida.
        found = {path.relative_to(ROOT).as_posix(): len(TOOLTIP.findall(path.read_text(encoding='utf-8')))
                 for path in sorted(ROOT.rglob('*.qml')) + sorted(ROOT.rglob('*.js'))}
        self.assertEqual({name: count for name, count in found.items() if count}, {'Widget.qml': 1})
        tooltips = re.findall(r'^\s*tooltip\b.*$', source('Widget.qml'), re.MULTILINE)
        self.assertEqual(len(tooltips), 1)
        self.assertTrue(OWN_TOOLTIP.fullmatch(tooltips[0].strip()), tooltips[0])

    def test_the_check_accepts_what_the_module_does(self):
        fine = {
            'Text': 'Item {\n    Text {\n        textFormat: Text.PlainText\n        text: x\n    }\n}\n',
            'misma línea': 'Text { textFormat: Text.PlainText\n    text: x\n}\n',
            'raíz de archivo': 'Text {\n    textFormat: Text.PlainText\n    elide: Text.ElideRight\n}\n',
            'componente': ('Item {\n    component Caption: Text {\n        textFormat: Text.PlainText\n        color: c\n    }\n'
                           '    Caption {\n        text: x\n    }\n}\n'),
            'llave en otra línea': 'Text\n{\n    textFormat: Text.PlainText\n    text: x\n}\n',
            'componente en la misma línea': 'Item {\n    component Caption: Text { textFormat: Text.PlainText\n        color: c\n    }\n}\n',
            'vacías después': 'Text {\n    textFormat: Text.PlainText\n\n    color: c\n}\n',
            'campo': ('Item {\n    Controls.TextField {\n        text: x\n'
                      '        placeholderText: Words.t(panel.language, "model")\n        placeholderTextColor: c\n    }\n}\n'),
            'campo con vacías después': ('Controls.TextField {\n    placeholderText: Words.t(panel.language, "model")\n\n'
                                         '    placeholderTextColor: c\n}\n'),
            'tipos permitidos': ('Item {\n    Rectangle {\n        MouseArea {\n            id: area\n        }\n    }\n'
                                 '    Column {\n        Row {\n        }\n    }\n    component Pill: Rectangle {\n    }\n}\n'),
            'nombres parecidos': 'Item {\n    id: openButton\n    property string textual: "x"\n    onX: { switch (v) { default: break } }\n}\n',
        }
        for name, qml in fine.items():
            with self.subTest(name):
                self.assertEqual(plain_text_problems(qml), [])
        self.assertEqual(plain_text_problems('function f(): string {\n    return "x";\n}\n', qml=False), [])
        # Las reglas (a) y (c) y la de comentarios solo valen para los .qml: el mismo texto en un .js no las activa.
        only_qml = {
            'comentario con Text': ('// Text {\n', {'sin-plain', 'comentario'}),
            'comentario de bloque': ('const x = 1; /* x */\n', {'comentario'}),
            'cadena con un tipo': ('const x = "Image {";\n', {'tipo'}),
        }
        for name, (js, expected) in only_qml.items():
            with self.subTest(name):
                self.assertEqual(plain_text_problems(js, qml=False), [])
                self.assertEqual(codes(js), expected)
        # La línea del tooltip solo se acepta en el botón de la barra (`bar_button=True`), una vez.
        fine_bar = {
            'tooltip': 'BarModule {\n    tooltip: ' + OWN_TOOLTIP_VALUE + '\n    hasPanel: true\n}\n',
            'tooltip con vacías después': ('BarModule {\n    tooltip: ' + OWN_TOOLTIP_VALUE + '\n\n    hasPanel: true\n}\n'),
            'tooltip al final': 'BarModule {\n    tooltip: ' + OWN_TOOLTIP_VALUE + '\n}\n',
        }
        for name, qml in fine_bar.items():
            with self.subTest(name):
                self.assertEqual(plain_text_problems(qml, bar_button=True), [])

    def test_the_check_rejects_what_it_must(self):
        bad = {
            # (a) todo Text lleva textFormat: Text.PlainText en su línea o en la siguiente, y la expresión no sigue
            'Text sin formato': ('Text {\n    text: x\n}\n', {'sin-plain'}),
            'raíz de componente': ('Item {\n    component Caption: Text {\n        color: c\n    }\n}\n', {'sin-plain'}),
            'raíz de archivo': ('Text {\n    color: c\n}\n', {'sin-plain'}),
            'formato dos líneas después': ('Text {\n    text: x\n    textFormat: Text.PlainText\n}\n', {'sin-plain', 'prohibido'}),
            'una sola línea': ('Text { text: x; textFormat: Text.PlainText }\n', {'sin-plain', 'prohibido'}),
            'llave en otra línea': ('Text\n{\n    text: x\n}\n', {'sin-plain'}),
            'Text en un comentario': ('Item {\n    // Text {\n}\n', {'sin-plain', 'comentario'}),
            'comentario entre el nombre y la llave': ('Text /* etiqueta */ {\n    text: x\n}\n', {'comentario'}),
            'comentario de línea antes de la llave': ('Text // x\n{\n    text: x\n}\n', {'comentario'}),
            'tipo con un comentario antes de la llave': ('Image /* x */ {\n}\n', {'comentario'}),
            'comentario suelto': ('Item {\n    // nota\n}\n', {'comentario'}),
            'comentario de bloque': ('Item {\n    /* nota */\n}\n', {'comentario'}),
            'comentario tras código': ('Item {\n    x: 1 // nota\n}\n', {'comentario'}),
            'barras en una cadena': ('Item {\n    x: "http://x"\n}\n', {'comentario'}),
            'formato en un comentario': ('Text {\n    // textFormat: Text.PlainText\n    text: x\n}\n',
                                         {'sin-plain', 'prohibido', 'comentario'}),
            'formato en una cadena': ('Text {\n    text: "textFormat: Text.PlainText"\n}\n', {'sin-plain', 'prohibido'}),
            'formato con comentario': ('Text {\n    textFormat: Text.PlainText // texto\n}\n',
                                       {'sin-plain', 'prohibido', 'comentario'}),
            'formato con punto y coma': ('Text {\n    textFormat: Text.PlainText;\n}\n', {'sin-plain', 'prohibido'}),
            'sigue con operador': ('Text {\n    textFormat: Text.PlainText\n    + x\n}\n', {'continua'}),
            'sigue con una disyunción': ('Text {\n    textFormat: Text.PlainText\n    || y\n}\n', {'continua'}),
            'sigue con un acceso': ('Text {\n    textFormat: Text.PlainText\n    .x\n}\n', {'continua'}),
            'sigue con un ternario': ('Text {\n    textFormat: Text.PlainText\n    ? Text.RichText\n    : Text.PlainText\n}\n',
                                      {'continua', 'prohibido'}),
            'sigue con una palabra': ('Text {\n    textFormat: Text.PlainText\n    instanceof x\n}\n', {'continua'}),
            'sigue con una plantilla': ('Text {\n    textFormat: Text.PlainText\n    `x`\n}\n', {'continua'}),
            'sigue con un comentario de bloque': ('Text {\n    textFormat: Text.PlainText\n    /* x */ || 1\n}\n',
                                                  {'continua', 'comentario'}),
            'sigue tras una línea vacía': ('Text {\n    textFormat: Text.PlainText\n\n    || 1\n}\n', {'continua'}),
            'sigue con un comentario': ('Text {\n    textFormat: Text.PlainText\n    // nota\n    || 1\n}\n', {'continua', 'comentario'}),
            'sigue en la misma línea': ('Text { textFormat: Text.PlainText\n    || 1\n}\n', {'continua'}),
            'sigue en un componente': ('Item {\n    component Caption: Text {\n        textFormat: Text.PlainText\n\n        .x\n    }\n}\n',
                                       {'continua'}),
            # (b) cualquier otra aparición de textFormat, RichText, StyledText, MarkdownText, AutoText, createQmlObject
            # o createComponent falla, en .qml y en .js
            'antes del Text en su línea': ('Caption { textFormat: Text.RichText; Text { textFormat: Text.PlainText\n    text: x\n}\n}\n',
                                           {'prohibido'}),
            'antes del componente en su línea': ('Item { x: Text.RichText; component Caption: Text { textFormat: Text.PlainText\n    }\n}\n',
                                                 {'prohibido'}),
            'un formato igual antes en su línea': ('Item { textFormat: Text.PlainText; Text { textFormat: Text.PlainText\n    }\n}\n',
                                                   {'prohibido'}),
            'formato repetido': ('Text {\n    textFormat: Text.PlainText\n    textFormat: Text.PlainText\n}\n', {'prohibido'}),
            'otro valor': ('Text {\n    textFormat: Text.RichText\n}\n', {'sin-plain', 'prohibido'}),
            'enlace': ('Text {\n    textFormat: x ? Text.PlainText : Text.RichText\n}\n', {'sin-plain', 'prohibido'}),
            'alias': ('Item {\n    property alias textFormat: label.textFormat\n}\n', {'prohibido'}),
            'en un hijo': ('Text {\n    text: x\n    Item {\n        textFormat: Text.PlainText\n    }\n}\n',
                           {'sin-plain', 'prohibido'}),
            'en un manejador': ('Text {\n    textFormat: Text.PlainText\n    onClicked: {\n        textFormat: Text.PlainText\n    }\n}\n',
                                {'prohibido'}),
            'instancia que lo sobrescribe': (('Item {\n    component Caption: Text {\n        textFormat: Text.PlainText\n    }\n'
                                              '    Caption {\n        textFormat: Text.RichText\n    }\n}\n'), {'prohibido'}),
            'instancia que lo repite': (('Item {\n    component Caption: Text {\n        textFormat: Text.PlainText\n    }\n'
                                         '    Caption {\n        textFormat: Text.PlainText\n    }\n}\n'), {'prohibido'}),
            'asignación desde JS': ('Text {\n    textFormat: Text.PlainText\n    onClicked: label.textFormat = Text.RichText\n}\n',
                                    {'prohibido'}),
            'RichText': ('Item {\n    x: Text.RichText\n}\n', {'prohibido'}),
            'StyledText': ('Item {\n    x: Text.StyledText\n}\n', {'prohibido'}),
            'MarkdownText': ('Item {\n    x: Text.MarkdownText\n}\n', {'prohibido'}),
            'AutoText': ('Item {\n    x: Text.AutoText\n}\n', {'prohibido'}),
            'RichText en un comentario': ('Item {\n    // usa RichText\n}\n', {'prohibido', 'comentario'}),
            'createQmlObject': ('Item {\n    onX: Qt.createQmlObject(code, this)\n}\n', {'prohibido'}),
            'createComponent': ('Item {\n    onX: Qt.createComponent(url)\n}\n', {'prohibido'}),
            # (c) solo los tipos que el módulo usa hoy
            'Label': ('Controls.Label {\n    text: x\n}\n', {'tipo'}),
            'TextEdit': ('TextEdit {\n    text: x\n}\n', {'tipo'}),
            'TextArea': ('Controls.TextArea {\n    text: x\n}\n', {'tipo'}),
            'Text cualificado': ('QtQuick.Text {\n    text: x\n}\n', {'tipo'}),
            'ToolTip': ('Controls.ToolTip {\n    text: x\n}\n', {'tipo', 'tooltip'}),
            'Button': ('Controls.Button {\n    text: x\n}\n', {'tipo'}),
            'Loader': ('Loader {\n    source: x\n}\n', {'tipo'}),
            'Component': ('Component {\n    Text {\n        textFormat: Text.PlainText\n    }\n}\n', {'tipo'}),
            'Timer': ('Item {\n    Timer {\n    }\n}\n', {'tipo'}),
            'tipo nuevo en un hijo': ('Item {\n    Rectangle {\n        Image {\n        }\n    }\n}\n', {'tipo'}),
            'tipo en la raíz': ('Image {\n}\n', {'tipo'}),
            'tipo en una propiedad': ('Item {\n    Behavior on x {\n    }\n}\n', {'tipo'}),
            'componente nuevo': ('Item {\n    component Foo: Rectangle {\n    }\n}\n', {'tipo'}),
            # (d) placeholderText solo como una única llamada Words.t(...) completa en su línea
            'marcador ajeno': ('Controls.TextField {\n    placeholderText: x\n}\n', {'marcador'}),
            'marcador literal': ('Controls.TextField {\n    placeholderText: "Modelo"\n}\n', {'marcador'}),
            'marcador con tr': ('Controls.TextField {\n    placeholderText: panel.tr("model")\n}\n', {'marcador'}),
            'marcador concatenado': ('Controls.TextField {\n    placeholderText: Words.t(panel.language, "model") + x\n}\n',
                                     {'marcador'}),
            'marcador con dos llamadas': ('Controls.TextField {\n    placeholderText: Words.t(panel.language, "a") + Words.t(panel.language, "b")\n}\n',
                                          {'marcador'}),
            'marcador con ternario': ('Controls.TextField {\n    placeholderText: x ? Words.t(panel.language, "a") : y\n}\n',
                                      {'marcador'}),
            'marcador en dos líneas': ('Controls.TextField {\n    placeholderText: Words.t(panel.language,\n        "model")\n}\n',
                                       {'marcador'}),
            'marcador desde JS': ('Item {\n    onX: field.placeholderText = Words.t(panel.language, "model")\n}\n', {'marcador'}),
            # (d) y tooltip: la siguiente línea con código tampoco puede continuar la llamada (misma función que (a))
            'marcador seguido de un operador': (('Controls.TextField {\n    placeholderText: Words.t(panel.language, "model")\n'
                                                 '        + roleRow.modelData.name\n}\n'), {'continua'}),
            'marcador seguido de un ternario': (('Controls.TextField {\n    placeholderText: Words.t(panel.language, "model")\n'
                                                 '        ? a : b\n}\n'), {'continua'}),
            'marcador seguido de un acceso': (('Controls.TextField {\n    placeholderText: Words.t(panel.language, "model")\n'
                                               '        .x\n}\n'), {'continua'}),
            'marcador seguido de una plantilla': (('Controls.TextField {\n    placeholderText: Words.t(panel.language, "model")\n'
                                                   '        `x`\n}\n'), {'continua'}),
            'marcador seguido de un comentario de bloque': (('Controls.TextField {\n    placeholderText: Words.t(panel.language, "model")\n'
                                                             '    /* x */ || y\n}\n'), {'continua', 'comentario'}),
            'marcador seguido tras vacías y un operador': (('Controls.TextField {\n    placeholderText: Words.t(panel.language, "model")\n\n'
                                                            '\n    + y\n}\n'), {'continua'}),
            # tooltip: toda aparición de la palabra, en cualquier archivo y forma, es la línea propia y entera, y solo en
            # el botón de la barra (aquí, sin `bar_button`, ni la forma permitida vale)
            'tooltip propio fuera de Widget.qml': ('BarModule {\n    tooltip: ' + OWN_TOOLTIP_VALUE + '\n    hasPanel: true\n}\n',
                                                   {'tooltip'}),
            'tooltip propio en otro componente': ('Item {\n    Rectangle {\n        tooltip: ' + OWN_TOOLTIP_VALUE + '\n    }\n}\n',
                                                  {'tooltip'}),
            'tooltip ajeno': ('BarModule {\n    tooltip: backend.status\n}\n', {'tooltip'}),
            'tooltip literal': ('BarModule {\n    tooltip: "AI Team"\n}\n', {'tooltip'}),
            'tooltip concatenado': ('BarModule {\n    tooltip: ' + OWN_TOOLTIP_VALUE + ' + backend.status\n}\n', {'tooltip'}),
            'tooltip con punto y coma': ('BarModule {\n    tooltip: ' + OWN_TOOLTIP_VALUE + ';\n}\n', {'tooltip'}),
            'tooltip con comentario': ('BarModule {\n    tooltip: ' + OWN_TOOLTIP_VALUE + ' // x\n}\n', {'tooltip', 'comentario'}),
            'tooltip con otro idioma': ('BarModule {\n    tooltip: Words.t(x, "bar_hint")\n}\n', {'tooltip'}),
            'tooltip con clave dinámica': ('BarModule {\n    tooltip: Words.t(I18n.selectedLanguage === "en" ? "en" : "es", key)\n}\n',
                                           {'tooltip'}),
            'tooltip con dos llamadas': ('BarModule {\n    tooltip: ' + OWN_TOOLTIP_VALUE + ' + ' + OWN_TOOLTIP_VALUE + '\n}\n',
                                         {'tooltip'}),
            'tooltip dos veces': ('BarModule {\n    tooltip: ' + OWN_TOOLTIP_VALUE + '; tooltip: x\n}\n', {'tooltip'}),
            'tooltip desde un manejador': ('BarModule {\n    onX: tooltip = backend.status\n}\n', {'tooltip'}),
            'tooltip asignado desde JS': ('Item {\n    onX: bar.tooltip = x\n}\n', {'tooltip'}),
            'tooltip con otras mayúsculas': ('Item {\n    onX: bar.toolTip = x\n}\n', {'tooltip'}),
            'tooltip como clave de texto': ('Item {\n    x: Words.t(panel.language, "tooltip")\n}\n', {'tooltip'}),
            'tooltip en un comentario': ('Item {\n    // el tooltip\n}\n', {'tooltip', 'comentario'}),
            'tooltip en una propiedad': ('Item {\n    property string tooltipText: x\n}\n', {'tooltip'}),
        }
        for name, (qml, expected) in bad.items():
            with self.subTest(name):
                self.assertEqual(codes(qml), expected)

    def test_the_bar_button_tooltip_is_checked(self):
        # Con `bar_button=True` (solo Widget.qml) la forma permitida vale una vez; la siguiente línea con código tampoco
        # puede continuarla, y una segunda aparición falla aunque sea igual.
        own = '    tooltip: ' + OWN_TOOLTIP_VALUE + '\n'
        bad = {
            'tooltip seguido de un operador': ('BarModule {\n' + own + '        + backend.status\n}\n', {'continua'}),
            'tooltip seguido de un ternario': ('BarModule {\n' + own + '        ? a : b\n}\n', {'continua'}),
            'tooltip seguido de una disyunción': ('BarModule {\n' + own + '    || y\n}\n', {'continua'}),
            'tooltip seguido de un acceso': ('BarModule {\n' + own + '    .x\n}\n', {'continua'}),
            'tooltip seguido de un comentario de bloque': ('BarModule {\n' + own + '    /* x */ + y\n}\n', {'continua', 'comentario'}),
            'tooltip seguido tras vacías y un operador': ('BarModule {\n' + own + '\n\n    + y\n}\n', {'continua'}),
            'tooltip repetido': ('BarModule {\n' + own + own + '}\n', {'tooltip'}),
            'tooltip repetido con otra clave': ('BarModule {\n' + own + own.replace('bar_hint', 'otro') + '}\n', {'tooltip'}),
            'tooltip con clave que contiene tooltip': ('BarModule {\n' + own.replace('bar_hint', 'tooltip_x') + '}\n', {'tooltip'}),
            'tooltip y otro ajeno': ('BarModule {\n' + own + '    onX: bar.tooltip = x\n}\n', {'tooltip'}),
        }
        for name, (qml, expected) in bad.items():
            with self.subTest(name):
                self.assertEqual(codes(qml, bar_button=True), expected)
        self.assertEqual(plain_text_problems('BarModule {\n' + own + own + '}\n', bar_button=True), [('tooltip', 3)])

    def test_the_js_files_are_checked_too(self):
        bad = {
            'textFormat': ('function f(label) {\n    label.textFormat = Text.PlainText;\n}\n', {'prohibido'}),
            'RichText': ('const x = "RichText";\n', {'prohibido'}),
            'createQmlObject': ('function f() { return Qt.createQmlObject(code, this); }\n', {'prohibido'}),
            'createComponent': ('function f() { return Qt.createComponent(url); }\n', {'prohibido'}),
            'marcador': ('function f(field) { field.placeholderText = x; }\n', {'marcador'}),
            'tooltip asignado': ('function f(bar) {\n    bar.tooltip = x;\n}\n', {'tooltip'}),
            'tooltip propio en un .js': ('const x = {\n    tooltip: ' + OWN_TOOLTIP_VALUE + '\n};\n', {'tooltip'}),
            'tooltip como clave de una tabla': ('const messages = {\n    "tooltip": "AI Team"\n};\n', {'tooltip'}),
            'tooltip como clave con otro texto': ('const messages = {\n    "ToolTip": "AI Team"\n};\n', {'tooltip'}),
        }
        for name, (js, expected) in bad.items():
            with self.subTest(name):
                self.assertEqual(codes(js, qml=False), expected)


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
        logic = source('core/ui/Text.js').split(';\n\nfunction t', 1)[1]
        used |= set(re.findall(r'\bt\(language, "(\w+)"', logic))
        reply = source('core/ui/Reply.js')
        used |= set(re.findall(r'Words\.t\(language, "(\w+)"', source('core/ui/View.js')))
        used |= set(re.findall(r'\bnotice: "(\w+)"', reply))
        # Los códigos de Reply.js son constantes (también el que va en una rama de un ternario).
        self.assertNotRegex(reply, r'\{error: (?:[^}"]*\? )?"')  # ninguno suelto, ni en una rama: no se vería aquí
        constants = re.findall(r'^const [A-Z]+ = "([a-z-]+)";$', reply, re.MULTILINE)
        self.assertEqual(sorted(constants), ['aborted', 'unreadable'])
        errors = set(constants) | set(re.findall(r'\bfail\("([a-z-]+)"\)', source('swayshell/Backend.qml')))
        backend = backend_sources()
        errors |= set(re.findall(r"Failure\('([a-z-]+)'\)", backend)) | set(re.findall(r"'error': '([a-z-]+)'", backend))
        errors -= {'usage-failed', 'usage-timeout'}  # se convierten en estado de uso, no en error
        used |= {'error_' + code.replace('-', '_') for code in errors}
        used |= {'role_' + role for role in ROLES}
        used |= {'warning_' + code.replace('-', '_') for code in team.WARNINGS}
        used |= {'usage_' + code.replace('-', '_').removeprefix('usage_')
                 for code in re.findall(r"'(needs-credentials|unsupported|usage-failed|usage-timeout)'", backend)}
        table = messages()['es']
        self.assertEqual(sorted(used - set(table)), [], 'textos usados que no existen')
        self.assertEqual(sorted(set(table) - used), [], 'textos que nadie usa')

    def test_text_file_is_valid_for_the_shell_catalogue_rules(self):
        self.assertTrue(source('core/ui/Text.js').startswith('.pragma library'))
        self.assertNotIn('tests/test_i18n.py', source('core/ui/Text.js'))


if __name__ == '__main__':
    unittest.main()
