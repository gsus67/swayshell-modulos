"""Lógica de la interfaz (Reply.js, Text.js, View.js y las funciones de Backend.qml) ejecutada con node.

node es imprescindible: sin él estas pruebas FALLAN (no se omiten), para que la lógica del panel nunca quede sin
probar sin que se note. En Fedora: `dnf install nodejs`.
"""

import sys

sys.dont_write_bytecode = True

import json  # noqa: E402
import re  # noqa: E402
import shutil  # noqa: E402
import subprocess  # noqa: E402
import unittest  # noqa: E402
from pathlib import Path  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which('node')
# Los .js de QML dependen unos de otros con `.import`: aquí se cargan juntos en un contexto aislado.
DEPENDS = {'View.js': ['Text.js']}
# Carga .js de QML (sin `.pragma library` ni `.import`, que no existen fuera de QML) y llama a una de sus funciones.
LOADER = """
const vm = require('vm'), fs = require('fs');
const context = vm.createContext({});
const strip = text => text.replace(/^\\.pragma library$/m, '').replace(/^\\.import .*$/gm, '');
const load = (name, code) => vm.runInContext(code, context, {filename: name});
for (const file of JSON.parse(process.argv[1]))
    load(file, strip(fs.readFileSync(file, 'utf8')));
load('Words', 'var Words = typeof t === "function" ? {t, code, usageState, usageText} : undefined;');
"""
RUNNER = LOADER + """
const call = JSON.parse(process.argv[2]);
process.stdout.write(JSON.stringify(context[call.fn](...call.args)));
"""
# Backend.qml: se ejecutan sus funciones reales (sin Qt) con propiedades, ejecutor y señal simulados.
PRELUDE = LOADER + """
load('Reply', 'var Reply = {interpret, usageLoading};');
load('state', `
    var agents = [], roles = {}, usage = {}, terminal = true, configInvalid = false, loaded = false,
        error = "", notice = "", queue = [], current = [], script = "/x/ai_team.py", saved = [], hooks = [], endHooks = [];
    var runner = {busy: false, accept: true, calls: [], run(args) {
        this.calls.push(args);
        if (this.accept) this.busy = true;
        return this.accept;
    }};
    function roleSaved(role) { saved.push(role); hooks.forEach(hook => hook(role)); }
    function commandEnded() { endHooks.forEach(hook => hook()); }
`);
load('Backend.qml', process.argv[2]);
const value = code => JSON.parse(vm.runInContext('JSON.stringify(' + code + ')', context));
const run = code => vm.runInContext(code, context);
"""
# El campo de modelo del panel NO se ejecuta con Qt (aquí no hay QML): se ejecutan con node los cuerpos REALES de
# Panel.qml (onTextEdited, onEditingFinished, los onClicked de agente y esfuerzo, onRoleSaved, onCommandEnded, las
# funciones save, follow, effective y shownModel de la fila y el enlace inicial de `text`), extraídos de su texto, con
# `backend.saving` y `setRole` del Backend.qml real, sobre un modelo mínimo de los enlaces de Qt:
#   - `text` empieza enlazado y se reevalúa cuando cambia aquello de lo que depende: `roles` se reasigna o el ejecutor
#     y la cola cambian (cada reply: `backend.saving` depende de ellos), o el papel envía un guardado (save), que
#     cambia lo vigente;
#   - TECLEAR no rompe el enlace (typeRaw): solo lo rompe una asignación desde JS (`text = valor`);
#   - Qt.binding(fn) vuelve a enlazar.
# Además se ejecutan, extraídas del mismo texto, las EXPRESIONES con que Panel.qml decide lo que se ve de cada fila
# (EXPRS): agente y esfuerzo seleccionados, agente activable, lista de esfuerzos, aviso del modelo y botón de abrir.
# Es un modelo de esas reglas, no el motor de Qt: la entrega real de señales y de enlaces no se prueba.
PANEL = """
const Qt = {binding: fn => ({binding: fn})};
const View = {roleOf, shownModel, agentChoice, changesAgent, effortChoice, modelEdit, effectiveRole, unchangedAction, followsSaved,
              ownsTyped, effortsOf, needsModelNote, canOpen};
const backend = {get roles() { return roles; }, get agents() { return agents; }, get terminal() { return terminal; }, setRole, saving};
const BODIES = __BODIES__;
const EXPRS = __EXPRS__;
const compile = (name, ...params) => new Function(...params, BODIES[name]);
const evaluate = (name, roleRow, modelData, selected) =>
    new Function('roleRow', 'backend', 'View', 'modelData', 'selected', 'return (' + EXPRS[name] + ');')(roleRow, backend, View, modelData, selected);
const textEdited = compile('textEdited', 'roleRow', 'modelField', 'backend', 'View', 'Qt');
const editingFinished = compile('editingFinished', 'roleRow', 'modelField', 'backend', 'View', 'Qt');
const roleSavedHandler = compile('roleSaved', 'role', 'roleRow', 'modelField', 'backend', 'View', 'Qt');
const commandEndedHandler = compile('commandEnded', 'roleRow', 'View');
const saveBody = compile('save', 'choice', 'roleRow', 'backend');
const followBody = compile('follow', 'roleRow', 'modelField', 'Qt');
const effectiveBody = compile('effective', 'roleRow', 'backend', 'View');
const shownModelBody = compile('shownModel', 'roleRow', 'View');
const agentClicked = compile('pickAgent', 'modelData', 'roleRow', 'modelField', 'backend', 'View');
const effortClicked = compile('pickEffort', 'modelData', 'roleRow', 'modelField', 'backend', 'View');
const initialBinding = new Function('roleRow', 'backend', 'View', 'return () => ' + EXPRS.text);
const rows = {};
for (const id of ROLE_IDS) {
    const roleRow = {modelData: id, edits: 0, sentEdits: 0, lastChoice: null, typedAgent: '', get role() { return roleOf(roles, id); }};
    // Enviar un guardado cambia lo vigente (y con ello todo lo enlazado a ello): Qt reevalúa los enlaces al momento.
    roleRow.save = choice => { saveBody(choice, roleRow, backend); refreshBound(); };
    roleRow.effective = () => effectiveBody(roleRow, backend, View);
    roleRow.shownModel = () => shownModelBody(roleRow, View);
    const field = {value: '', bound: null};
    const modelField = {
        get text() { return field.value; },
        set text(v) {  // asignar un valor rompe el enlace; asignar Qt.binding(...) lo vuelve a crear
            if (v !== null && typeof v === 'object' && 'binding' in v) { field.bound = v.binding; field.value = v.binding(); }
            else { field.bound = null; field.value = v; }
        },
    };
    roleRow.follow = () => followBody(roleRow, modelField, Qt);
    modelField.text = Qt.binding(initialBinding(roleRow, backend, View));
    rows[id] = {roleRow, field, modelField};
}
function refreshBound() { for (const id of ROLE_IDS) if (rows[id].field.bound) rows[id].field.value = rows[id].field.bound(); }
// Connections { target: backend }: roles ya está reasignado (y sus enlaces reevaluados) cuando llega la señal.
hooks.push(role => {
    refreshBound();
    for (const id of ROLE_IDS) roleSavedHandler(role, rows[id].roleRow, rows[id].modelField, backend, View, Qt);
});
// Connections { onCommandEnded }: también con el estado ya actualizado (un rechazo o un status acaban de cambiar lo vigente).
endHooks.push(() => {
    refreshBound();
    for (const id of ROLE_IDS) commandEndedHandler(rows[id].roleRow, View);
});
function shown(id) { return rows[id].modelField.text; }
function isBound(id) { return rows[id].field.bound !== null; }
// El usuario teclea: el texto cambia, el enlace NO se rompe por ello; después Qt emite textEdited.
function typeRaw(id, text) { rows[id].field.value = text; }
function type(id, text) { typeRaw(id, text); textEdited(rows[id].roleRow, rows[id].modelField, backend, View, Qt); }
function endEditing(id) {
    const row = rows[id];
    editingFinished(row.roleRow, row.modelField, backend, View, Qt);
}
function effective(id) { return rows[id].roleRow.effective(); }
function pickEffort(id, effort) { effortClicked(effort, rows[id].roleRow, rows[id].modelField, backend, View); }
function pickAgent(id, agent) { agentClicked(agents.find(row => row.id === agent), rows[id].roleRow, rows[id].modelField, backend, View); }
// Lo que ve el usuario en la fila de un papel, calculado con las expresiones de Panel.qml (no con las de la prueba):
const agentRow = agent => agents.find(row => row.id === agent);
function agentSelected(id, agent) { return evaluate('agentSelected', rows[id].roleRow, agentRow(agent)); }
function agentEnabled(id, agent) { return evaluate('agentEnabled', rows[id].roleRow, agentRow(agent), agentSelected(id, agent)); }
function effortList(id) { return evaluate('effortList', rows[id].roleRow); }
function effortSelected(id, effort) { return evaluate('effortSelected', rows[id].roleRow, effort); }
function noteShown(id) { return evaluate('note', rows[id].roleRow); }
function openEnabled(id) { return evaluate('openEnabled', rows[id].roleRow); }
function reply(body, code) {
    runner.busy = false;
    finish(code === undefined ? 0 : code, JSON.stringify(body));
    refreshBound();  // `saving` depende del ejecutor y de la cola: también un rechazo cambia lo vigente
}
const AGENTS = [{id: 'claude', installed: true, efforts: ['low', 'high'], effortInModel: false},
                {id: 'codex', installed: true, efforts: ['low', 'medium', 'high'], effortInModel: false},
                {id: 'agy', installed: true, efforts: ['minimal'], effortInModel: true}];
const role = (agent, model, effort) => ({agent, model, effort});
const stateOf = roles => ({ok: true, agents: AGENTS, roles, terminal: true, configInvalid: false});
const ROLES = {plan: role('claude', 'opus', 'high'), code: role('codex', '', 'high'), review: role('claude', '', 'low'), simple: role('codex', 'mini', 'low')};
// Al abrir el panel: status y usage.
refresh(); reply(stateOf(ROLES)); reply({ok: true, usage: []});
"""


def block_from(text, opening):
    """El contenido de las llaves que se abren en `opening` (equilibradas), sin las exteriores."""
    depth, end = 1, opening + 1
    while depth:
        depth += {'{': 1, '}': -1}.get(text[end], 0)
        end += 1
    return text[opening + 1:end - 1]


def qml_block(text, anchor):
    """El cuerpo `{...}` que sigue a `anchor` (regex) en un QML."""
    found = re.search(anchor, text)
    if found is None:
        raise AssertionError(f'Panel.qml ya no tiene {anchor!r}')
    return block_from(text, text.index('{', found.end()))


def clicked_block(text, word):
    """El `onClicked: { ... }` de Panel.qml que contiene `word` (hay varios)."""
    for found in re.finditer(r'onClicked: \{', text):
        body = block_from(text, found.end() - 1)
        if word in body:
            return body
    raise AssertionError(f'Panel.qml ya no tiene un onClicked con {word!r}')


def qml_expression(text, name, word):
    """El valor de la propiedad `name:` de Panel.qml que contiene `word` (única; puede seguir en líneas con && o ||)."""
    pattern = rf'^[ \t]*{name}: ([^\n]*(?:\n[ \t]*(?:&&|\|\|)[^\n]*)*)$'
    found = [match.group(1) for match in re.finditer(pattern, text, re.MULTILINE) if word in match.group(1)]
    if len(found) != 1:
        raise AssertionError(f'Panel.qml debería tener una sola propiedad `{name}:` con {word!r} y tiene {len(found)}')
    return found[0]


def panel_wiring():
    """PANEL con los cuerpos y las expresiones leídos de Panel.qml (si el QML cambia, la prueba lo ejecuta)."""
    panel = (ROOT / 'Panel.qml').read_text(encoding='utf-8')
    bodies = {
        'textEdited': qml_block(panel, r'onTextEdited: '),
        'editingFinished': qml_block(panel, r'onEditingFinished: '),
        'roleSaved': qml_block(panel, r'function onRoleSaved\([^)]*\)[^{]*'),
        'save': qml_block(panel, r'function save\([^)]*\)[^{]*'),
        'effective': qml_block(panel, r'function effective\([^)]*\)[^{]*'),
        'shownModel': qml_block(panel, r'function shownModel\([^)]*\)[^{]*'),
        'follow': qml_block(panel, r'function follow\([^)]*\)[^{]*'),
        'commandEnded': qml_block(panel, r'function onCommandEnded\([^)]*\)[^{]*'),
        'pickAgent': clicked_block(panel, 'View.agentChoice'),
        'pickEffort': clicked_block(panel, 'View.effortChoice'),
    }
    exprs = {
        'text': qml_expression(panel, 'text', 'shownModel'),  # enlace inicial del campo de modelo
        'agentSelected': qml_expression(panel, 'selected', '.agent'),
        'agentEnabled': qml_expression(panel, 'enabled', 'modelData.installed'),
        'effortSelected': qml_expression(panel, 'selected', '.effort'),
        'effortList': qml_expression(panel, 'model', 'View.effortsOf'),
        'note': qml_expression(panel, 'visible', 'View.needsModelNote'),
        'openEnabled': qml_expression(panel, 'enabled', 'roleRow.effective().agent'),
    }
    return PANEL.replace('__BODIES__', json.dumps(bodies)).replace('__EXPRS__', json.dumps(exprs))


def run(file, function, *args):
    files = [*DEPENDS.get(file, []), file]
    done = subprocess.run([NODE, '-e', RUNNER, json.dumps([str(ROOT / name) for name in files]),  # noqa: S603
                           json.dumps({'fn': function, 'args': list(args)})],
                          capture_output=True, text=True, timeout=60, check=False)
    if done.returncode != 0:
        raise AssertionError(done.stderr)
    return json.loads(done.stdout)


def backend_functions():
    """Las funciones de Backend.qml como JS corriente (sin tipos), en el orden del archivo."""
    text = (ROOT / 'Backend.qml').read_text(encoding='utf-8')
    out = []
    for found in re.finditer(r'^    function (\w+)\(([^)]*)\)(?:: \w+)? \{', text, re.MULTILINE):
        depth, end = 1, found.end()
        while depth:
            depth += {'{': 1, '}': -1}.get(text[end], 0)
            end += 1
        params = re.sub(r':\s*\w+', '', found.group(2))  # sin los tipos de QML
        out.append('function ' + found.group(1) + '(' + params + ') {' + text[found.end():end])
    return '\n'.join(out)


def scenario(steps, result, panel=False):
    """Ejecuta `steps` (JS) sobre Backend.qml (y, con panel=True, sobre el cableado de Panel.qml) y da `result` como JSON."""
    wiring = f"load('panel', {json.dumps(panel_wiring())});\n" if panel else ''
    program = PRELUDE + wiring + f'run({json.dumps(steps)});\nprocess.stdout.write(JSON.stringify(value({json.dumps(result)})));'
    files = [str(ROOT / name) for name in ('Text.js', 'View.js', 'Reply.js')]
    done = subprocess.run([NODE, '-e', program, json.dumps(files), backend_functions()],  # noqa: S603
                          capture_output=True, text=True, timeout=60, check=False)
    if done.returncode != 0:
        raise AssertionError(done.stderr)
    return json.loads(done.stdout)


class NodeCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not NODE:
            raise AssertionError('node no está instalado y estas pruebas lo necesitan (Fedora: dnf install nodejs)')


STATUS = {'ok': True, 'agents': [{'id': 'claude'}], 'roles': {'plan': {}}, 'terminal': True, 'configInvalid': False}


class ReplyTests(NodeCase):
    def interpret(self, command, code, data):
        return run('Reply.js', 'interpret', command, code, data if isinstance(data, str) else json.dumps(data))

    def test_status_fills_the_panel_state(self):
        outcome = self.interpret('status', 0, STATUS)
        self.assertEqual(outcome, {'agents': [{'id': 'claude'}], 'roles': {'plan': {}}, 'terminal': True,
                                   'configInvalid': False, 'loaded': True})
        self.assertFalse(self.interpret('status', 0, {**STATUS, 'terminal': 'yes', 'configInvalid': 1})['terminal'])

    def test_usage_is_indexed_by_agent(self):
        rows = [{'id': 'codex', 'state': 'ok', 'windows': []}, {'id': 'claude', 'state': 'needs-credentials', 'windows': []}, 7, {}]
        outcome = self.interpret('usage', 0, {'ok': True, 'usage': rows})
        self.assertEqual(sorted(outcome['usage']), ['claude', 'codex'])

    def test_set_role_and_launch_report_a_notice(self):
        self.assertEqual(self.interpret('set-role', 0, {'ok': True, 'roles': {'plan': {}}}), {'roles': {'plan': {}}, 'notice': 'saved'})
        self.assertEqual(self.interpret('launch', 0, {'ok': True, 'launched': 'claude'}), {'notice': 'opened'})

    def test_backend_error_codes_pass_through(self):
        self.assertEqual(self.interpret('set-role', 1, {'ok': False, 'error': 'invalid-model'}), {'error': 'invalid-model'})
        self.assertEqual(self.interpret('launch', 1, {'ok': False}), {'error': 'unreadable'})
        self.assertEqual(self.interpret('launch', 1, {'ok': False, 'error': 5}), {'error': 'unreadable'})

    def test_cancelled_is_not_called_a_timeout(self):
        # LocalRunner da -1 tanto por plazo como por pasarse del límite de salida y entrega los datos vacíos.
        self.assertEqual(self.interpret('usage', -1, ''), {'error': 'aborted'})
        self.assertEqual(self.interpret('usage', 0, ''), {'error': 'unreadable'})
        self.assertEqual(self.interpret('status', 1, 'Traceback (most recent call last)'), {'error': 'unreadable'})

    def test_malformed_replies_are_unreadable(self):
        for command, data in (('status', '[]'), ('status', 'null'), ('status', '7'), ('status', {'ok': True}),
                              ('status', {**STATUS, 'agents': {}}), ('status', {**STATUS, 'roles': []}),
                              ('usage', {'ok': True}), ('usage', {'ok': True, 'usage': {}}),
                              ('set-role', {'ok': True}), ('set-role', {'ok': True, 'roles': []}),
                              ('', {'ok': True}), ('otra', {'ok': True})):
            with self.subTest(command=command, data=data):
                self.assertEqual(self.interpret(command, 0, data), {'error': 'unreadable'})

    def test_every_error_code_it_can_give_has_its_text_in_both_languages(self):
        for language in ('es', 'en'):
            for code in ('aborted', 'unreadable'):
                text = run('Text.js', 'code', language, 'error_', code)
                self.assertNotEqual(text, 'error_' + code, f'{language}: {code}')  # sin texto, t() devuelve la clave

    def test_usage_loading_counts_the_running_and_the_queued(self):
        loading = lambda busy, current, queue: run('Reply.js', 'usageLoading', busy, current, queue)  # noqa: E731
        self.assertTrue(loading(True, ['usage'], []))
        self.assertFalse(loading(False, ['usage'], []))  # ya terminó: current solo recuerda la última
        self.assertTrue(loading(True, ['status'], [['set-role'], ['usage']]))
        self.assertFalse(loading(True, ['status'], [['set-role']]))
        self.assertFalse(loading(False, [], []))


class BackendQmlTests(NodeCase):
    """Cola, finish y aviso de papel guardado: el código real de Backend.qml, no su texto."""

    def test_the_functions_are_extracted_whole(self):
        code = backend_functions()
        for name in ('reset', 'refresh', 'fail', 'saving', 'setRole', 'openAgent', 'send', 'next', 'finish'):
            self.assertIn(f'function {name}(', code)
        self.assertNotRegex(code, r'\(\s*\w+\s*:\s*(?:string|int|var)')  # tipos QML fuera

    def test_commands_run_one_at_a_time_in_order(self):
        steps = 'refresh();'
        self.assertEqual(scenario(steps, '[runner.calls, queue, current]'),
                         [[['-I', '-B', '/x/ai_team.py', 'status']], [['usage']], ['status']])
        steps += 'runner.busy = false; finish(0, JSON.stringify({ok: true, agents: [], roles: {plan: {}}}));'
        self.assertEqual(scenario(steps, '[runner.calls.length, queue.length, loaded, Reply.usageLoading(runner.busy, current, queue)]'),
                         [2, 0, True, True])
        steps += 'runner.busy = false; finish(0, JSON.stringify({ok: true, usage: [{id: "codex", state: "ok"}]}));'
        self.assertEqual(scenario(steps, '[Object.keys(usage), Reply.usageLoading(runner.busy, current, queue)]'), [['codex'], False])

    def test_refresh_clears_the_old_usage_and_message(self):
        steps = 'usage = {codex: {}}; error = "unreadable"; notice = "saved"; refresh();'
        self.assertEqual(scenario(steps, '[usage, error, notice]'), [{}, '', ''])

    def test_a_rejected_command_is_reported_and_the_rest_of_the_queue_goes_on(self):
        steps = 'runner.accept = false; queue = [["status"], ["usage"], ["launch", "pi"]]; next();'
        self.assertEqual(scenario(steps, '[error, queue, current, runner.calls.length, runner.busy]'),
                         ['not-started', [], [], 3, False])  # cada orden se intentó: nada se pierde ni se queda colgado
        steps += 'runner.accept = true; send(["status"]);'
        self.assertEqual(scenario(steps, '[runner.calls.length, current, runner.busy]'), [4, ['status'], True])

    def test_a_set_role_that_does_not_start_touches_no_field(self):
        steps = 'runner.accept = false; setRole("code", "pi", "x", "low");'
        self.assertEqual(scenario(steps, '[error, saved]'), ['not-started', []])

    def test_a_role_is_saving_from_the_moment_it_is_sent_until_the_command_ends(self):
        saving = '[saving("plan"), saving("code")]'
        self.assertEqual(scenario('', saving), [False, False])
        steps = 'setRole("plan", "pi", "x", "low");'  # en marcha
        self.assertEqual(scenario(steps, saving), [True, False])
        steps += 'setRole("code", "pi", "x", "low");'  # el de otro papel, en cola: solo cuenta para el suyo
        self.assertEqual(scenario(steps, saving), [True, True])
        steps += 'runner.busy = false; finish(0, JSON.stringify({ok: true, roles: {plan: {}}}));'  # termina el de plan; arranca el de code
        self.assertEqual(scenario(steps, saving), [False, True])
        steps += 'runner.busy = false; finish(1, JSON.stringify({ok: false, error: "invalid-model"}));'  # el de code, rechazado
        self.assertEqual(scenario(steps, saving), [False, False])

    def test_only_a_set_role_counts_as_saving_and_a_command_that_does_not_start_does_not(self):
        steps = 'send(["status"]); openAgent("pi", "plan");'
        self.assertEqual(scenario(steps, 'saving("plan")'), False)  # ni en marcha ni en cola
        steps = 'runner.accept = false; setRole("plan", "pi", "x", "low");'
        self.assertEqual(scenario(steps, '[saving("plan"), error]'), [False, 'not-started'])

    def test_a_finished_command_is_not_taken_for_one_in_flight(self):
        # `current` recuerda el último comando: sin ejecutor ocupado no es un guardado en marcha.
        steps = 'setRole("plan", "pi", "x", "low"); runner.busy = false; finish(0, "no es json");'
        self.assertEqual(scenario(steps, '[saving("plan"), current[1], error]'), [False, 'plan', 'unreadable'])

    def test_a_rejected_set_role_touches_no_field(self):
        steps = 'setRole("plan", "pi", "mala modelo", "low"); runner.busy = false;' \
                'finish(1, JSON.stringify({ok: false, error: "invalid-model"}));'
        self.assertEqual(scenario(steps, '[error, saved, roles]'), ['invalid-model', [], {}])

    def test_a_saved_role_is_announced_once_and_only_by_name(self):
        reply = json.dumps({'ok': True, 'roles': {'plan': {'agent': 'pi'}, 'code': {}}})
        steps = f'setRole("plan", "pi", "", "low"); runner.busy = false; finish(0, {json.dumps(reply)});'
        self.assertEqual(scenario(steps, '[error, notice, saved, roles.plan.agent]'), ['', 'saved', ['plan'], 'pi'])

    def test_a_role_with_another_save_still_queued_is_announced_only_by_the_last(self):
        reply = json.dumps({'ok': True, 'roles': {'plan': {'agent': 'pi'}}})
        steps = ('setRole("plan", "pi", "", "low"); setRole("plan", "pi", "x", "low"); setRole("code", "pi", "", "low");'
                 f'runner.busy = false; finish(0, {json.dumps(reply)});')
        self.assertEqual(scenario(steps, '[saved, queue.length, current[1]]'), [[], 1, 'plan'])  # el de otro papel no cuenta
        steps += f'runner.busy = false; finish(0, {json.dumps(reply)});'
        self.assertEqual(scenario(steps, '[saved, queue.length, current[1]]'), [['plan'], 0, 'code'])

    def test_reading_the_state_announces_no_saved_role(self):
        # Actualizar lanza status: antes reiniciaba todos los campos y borraba lo tecleado.
        steps = 'send(["status"]); runner.busy = false; finish(0, JSON.stringify({ok: true, agents: [], roles: {plan: {}}}));'
        self.assertEqual(scenario(steps, '[saved, loaded]'), [[], True])

    def test_every_command_that_ends_is_announced_once_whatever_its_result(self):
        count = 'var ended = 0; endHooks.push(() => { ended++; });'
        ok = 'runner.busy = false; finish(0, JSON.stringify({ok: true, agents: [], roles: {plan: {}}}));'
        cases = {'status': f'send(["status"]); {ok}',
                 'saved': f'setRole("plan", "pi", "x", "low"); {ok}',
                 'rejected': 'setRole("plan", "pi", "x", "low"); runner.busy = false;'
                             'finish(1, JSON.stringify({ok: false, error: "invalid-model"}));',
                 'unreadable': 'send(["status"]); runner.busy = false; finish(0, "no es json");',
                 'not started': 'runner.accept = false; setRole("plan", "pi", "x", "low");',
                 'one of two': f'send(["status"]); send(["usage"]); {ok}'}  # el segundo sigue en marcha: aún no termina
        for name, steps in cases.items():
            with self.subTest(command=name):
                self.assertEqual(scenario(count + steps, 'ended'), 1)

    def test_a_command_is_announced_with_the_state_it_changed_already_in_place(self):
        hook = 'var seen = null; endHooks.push(() => { seen = [roles.plan === undefined, saving("plan"), error]; });'
        steps = hook + 'setRole("plan", "pi", "", "low"); runner.busy = false; finish(0, JSON.stringify({ok: true, roles: {plan: {agent: "pi"}}}));'
        self.assertEqual(scenario(steps, 'seen'), [False, False, ''])  # lo guardado ya está y el guardado ya no cuenta como en vuelo
        steps = hook + 'setRole("plan", "pi", "", "low"); runner.busy = false; finish(1, JSON.stringify({ok: false, error: "invalid-model"}));'
        self.assertEqual(scenario(steps, 'seen'), [True, False, 'invalid-model'])
        steps = hook + 'runner.accept = false; setRole("plan", "pi", "", "low");'
        self.assertEqual(scenario(steps, 'seen'), [True, False, 'not-started'])

    def test_errors_of_other_commands_announce_nothing(self):
        for command in ('["launch", "claude"]', '["usage"]', '["status"]'):
            with self.subTest(command=command):
                steps = f'send({command}); runner.busy = false; finish(1, JSON.stringify({{ok: false, error: "no-terminal"}}));'
                self.assertEqual(scenario(steps, '[error, saved]'), ['no-terminal', []])

    def test_opening_an_agent_reports_it_and_touches_no_field(self):
        steps = 'openAgent("codex", "code"); runner.busy = false; finish(0, JSON.stringify({ok: true, launched: "codex"}));'
        self.assertEqual(scenario(steps, '[runner.calls, notice, saved]'),
                         [[['-I', '-B', '/x/ai_team.py', 'launch', 'codex', '--role', 'code']], 'opened', []])

    def test_unreadable_output_is_an_error_and_the_queue_still_advances(self):
        steps = 'send(["status"]); send(["usage"]); runner.busy = false; finish(0, "no es json");'
        self.assertEqual(scenario(steps, '[error, runner.calls.length, current]'), ['unreadable', 2, ['usage']])


class ModelFieldTests(NodeCase):
    """El campo de modelo de cada papel, con la lógica real de View.js y Backend.qml cableada como en Panel.qml."""

    def check(self, steps, result):
        return scenario(steps, result, panel=True)

    def test_the_fields_follow_what_is_saved_until_someone_types(self):
        self.assertEqual(self.check('', '[shown("plan"), shown("code"), shown("simple")]'), ['opus', '', 'mini'])

    def test_the_model_of_the_bindings_is_the_one_of_qt(self):
        # Teclear por sí solo NO rompe el enlace (por eso Actualizar borraría lo tecleado); asignar desde JS, sí.
        steps = 'typeRaw("plan", "opus-2");'
        self.assertEqual(self.check(steps, '[isBound("plan"), shown("plan")]'), [True, 'opus-2'])
        steps += 'refresh(); reply(stateOf(ROLES)); reply({ok: true, usage: []});'
        self.assertEqual(self.check(steps, '[isBound("plan"), shown("plan")]'), [True, 'opus'])  # el enlace pisa lo tecleado
        self.assertEqual(self.check('rows.plan.modelField.text = "x";', '[isBound("plan"), shown("plan")]'), [False, 'x'])

    def test_typing_breaks_the_binding_through_the_panels_own_handler(self):
        self.assertEqual(self.check('type("plan", "opus-2");', '[isBound("plan"), shown("plan"), isBound("code")]'),
                         [False, 'opus-2', True])
        self.assertEqual(self.check('type("plan", "a"); type("plan", "ab");', 'rows.plan.roleRow.edits'), 2)

    def test_typing_after_sending_keeps_the_new_text_when_the_save_is_confirmed(self):
        steps = ('type("plan", "opus-2"); endEditing("plan"); type("plan", "opus-23");'
                 'reply({ok: true, roles: {...ROLES, plan: role("claude", "opus-2", "high")}});')
        self.assertEqual(self.check(steps, '[shown("plan"), isBound("plan"), saved, roles.plan.model]'),
                         ['opus-23', False, ['plan'], 'opus-2'])
        steps += ('endEditing("plan"); reply({ok: true, roles: {...ROLES, plan: role("claude", "opus-23", "high")}});')
        self.assertEqual(self.check(steps, '[shown("plan"), isBound("plan"), saved]'), ['opus-23', True, ['plan', 'plan']])

    def test_two_saves_of_a_role_in_flight_follow_the_saved_value_only_after_the_last(self):
        steps = 'type("plan", "a"); pickEffort("plan", "low"); pickEffort("plan", "high");'
        self.assertEqual(self.check(steps, '[runner.calls.length, queue.length]'), [3, 1])  # status, usage y el primer guardado; el segundo, en cola
        steps += 'reply({ok: true, roles: {...ROLES, plan: role("claude", "a", "low")}});'
        self.assertEqual(self.check(steps, '[shown("plan"), isBound("plan"), saved, queue.length]'), ['a', False, [], 0])
        steps += 'reply({ok: true, roles: {...ROLES, plan: role("claude", "a", "high")}});'
        self.assertEqual(self.check(steps, '[shown("plan"), isBound("plan"), saved]'), ['a', True, ['plan']])

    def test_a_save_of_another_role_in_flight_does_not_hold_back_the_notice(self):
        steps = 'type("plan", "a"); pickEffort("plan", "low"); pickEffort("code", "low");'
        steps += 'reply({ok: true, roles: {...ROLES, plan: role("claude", "a", "low")}});'
        self.assertEqual(self.check(steps, '[shown("plan"), isBound("plan"), saved]'), ['a', True, ['plan']])

    def test_refresh_keeps_what_was_typed_in_every_row(self):
        steps = 'type("plan", "opus-2"); type("code", "a med"); refresh(); reply(stateOf(ROLES)); reply({ok: true, usage: []});'
        self.assertEqual(self.check(steps, '[shown("plan"), shown("code"), shown("simple"), saved, error, queue]'),
                         ['opus-2', 'a med', 'mini', [], '', []])

    def test_refresh_still_updates_the_rows_nobody_typed_in(self):
        steps = ('type("plan", "opus-2"); refresh(); reply(stateOf({...ROLES, simple: role("codex", "nuevo", "low")}));'
                 'reply({ok: true, usage: []});')
        self.assertEqual(self.check(steps, '[shown("plan"), shown("simple")]'), ['opus-2', 'nuevo'])

    def test_a_rejected_model_stays_typed_so_it_can_be_corrected(self):
        steps = 'type("plan", "mala modelo"); endEditing("plan"); reply({ok: false, error: "invalid-model"}, 1);'
        self.assertEqual(self.check(steps, '[runner.calls.at(-1).slice(3), shown("plan"), error, saved, roles.plan.model]'),
                         [['set-role', 'plan', 'claude', 'mala modelo', 'high'], 'mala modelo', 'invalid-model', [], 'opus'])
        steps += 'type("plan", "opus-2"); endEditing("plan"); reply({ok: true, roles: {...ROLES, plan: role("claude", "opus-2", "high")}});'
        self.assertEqual(self.check(steps, '[shown("plan"), error, notice, saved]'), ['opus-2', '', 'saved', ['plan']])

    def test_a_set_role_that_does_not_start_keeps_what_was_typed(self):
        steps = 'type("plan", "opus-2"); runner.accept = false; endEditing("plan");'
        self.assertEqual(self.check(steps, '[shown("plan"), error, saved]'), ['opus-2', 'not-started', []])

    def test_a_rejected_effort_keeps_what_was_typed_and_a_rejected_agent_change_shows_what_is_saved(self):
        steps = 'type("plan", "opus-2"); pickEffort("plan", "low"); reply({ok: false, error: "write-failed"}, 1);'
        self.assertEqual(self.check(steps, '[shown("plan"), error, saved]'), ['opus-2', 'write-failed', []])
        # Cambiar de agente SÍ descarta lo tecleado (el modelo es de cada proveedor): rechazado el cambio, el campo
        # vuelve a mostrar lo guardado ("opus") y no queda ahí un texto que nadie envió.
        steps = 'type("plan", "opus-2"); pickAgent("plan", "codex"); reply({ok: false, error: "not-installed"}, 1);'
        self.assertEqual(self.check(steps, '[shown("plan"), isBound("plan"), error, saved, effective("plan")]'),
                         ['opus', True, 'not-installed', [], {'agent': 'claude', 'model': 'opus', 'effort': 'high'}])

    def test_saving_one_role_resets_only_its_own_field(self):
        steps = ('type("plan", "opus-2"); type("code", "sin guardar"); pickEffort("plan", "low");'
                 'reply({ok: true, roles: {...ROLES, plan: role("claude", "opus-2", "low")}});')
        self.assertEqual(self.check(steps, '[runner.calls.at(-1).slice(3), shown("plan"), shown("code"), saved]'),
                         [['set-role', 'plan', 'claude', 'opus-2', 'low'], 'opus-2', 'sin guardar', ['plan']])

    def test_after_saving_the_field_follows_the_saved_value_again(self):
        steps = ('type("plan", "opus-2"); endEditing("plan"); reply({ok: true, roles: {...ROLES, plan: role("claude", "opus-2", "high")}});'
                 'refresh(); reply(stateOf({...ROLES, plan: role("claude", "externo", "high")})); reply({ok: true, usage: []});')
        self.assertEqual(self.check(steps, 'shown("plan")'), 'externo')

    def test_changing_the_agent_drops_the_model_of_the_other_one(self):
        steps = ('type("plan", "opus-2"); pickAgent("plan", "codex");')
        self.assertEqual(self.check(steps, 'runner.calls.at(-1).slice(3)'), ['set-role', 'plan', 'codex', '', 'high'])
        steps += 'reply({ok: true, roles: {...ROLES, plan: role("codex", "", "high")}});'
        self.assertEqual(self.check(steps, '[shown("plan"), saved]'), ['', ['plan']])

    def test_picking_the_current_agent_keeps_what_is_typed(self):
        steps = 'type("plan", "opus-2"); pickAgent("plan", "claude");'
        self.assertEqual(self.check(steps, 'runner.calls.at(-1).slice(3)'), ['set-role', 'plan', 'claude', 'opus-2', 'high'])

    def test_leaving_the_field_without_changes_saves_nothing(self):
        steps = 'const before = runner.calls.length; endEditing("plan"); type("plan", "opus"); endEditing("plan");'
        self.assertEqual(self.check(steps, 'runner.calls.length - before'), 0)

    def test_typing_back_the_saved_text_follows_the_saved_value_again(self):
        # Se teclea y se deja exactamente lo guardado: no se guarda nada, pero el enlace se restablece.
        steps = 'const before = runner.calls.length; type("plan", "opus-2"); type("plan", "opus"); endEditing("plan");'
        self.assertEqual(self.check(steps, '[runner.calls.length - before, isBound("plan"), shown("plan"), saved]'),
                         [0, True, 'opus', []])
        # Actualizar muestra entonces lo que cambió fuera del panel...
        steps += 'refresh(); reply(stateOf({...ROLES, plan: role("claude", "externo", "high")})); reply({ok: true, usage: []});'
        self.assertEqual(self.check(steps, '[shown("plan"), isBound("plan")]'), ['externo', True])
        # ...y un clic posterior en el esfuerzo guarda ese modelo, no el viejo.
        steps += 'pickEffort("plan", "low");'
        self.assertEqual(self.check(steps, 'runner.calls.at(-1).slice(3)'), ['set-role', 'plan', 'claude', 'externo', 'low'])

    def test_leaving_the_field_is_what_stops_a_click_from_saving_the_stale_model(self):
        # Mismo caso (se teclea y se vuelve a lo guardado, y luego Actualizar trae otro modelo) con y sin salir del campo.
        refresh = 'refresh(); reply(stateOf({...ROLES, plan: role("claude", "externo", "high")})); reply({ok: true, usage: []});'
        steps = 'type("plan", "opus-2"); type("plan", "opus");'
        # Sin salir del campo (onEditingFinished no se ejecutó) el enlace sigue roto: el clic guardaría "opus" encima de "externo".
        self.assertEqual(self.check(steps + refresh + 'pickEffort("plan", "low");',
                                    '[isBound("plan"), shown("plan"), runner.calls.at(-1).slice(3)]'),
                         [False, 'opus', ['set-role', 'plan', 'claude', 'opus', 'low']])
        # Saliendo del campo (el arreglo) el campo sigue lo guardado y el clic guarda "externo".
        self.assertEqual(self.check(steps + 'endEditing("plan");' + refresh + 'pickEffort("plan", "low");',
                                    '[isBound("plan"), shown("plan"), runner.calls.at(-1).slice(3)]'),
                         [True, 'externo', ['set-role', 'plan', 'claude', 'externo', 'low']])

    def test_going_back_to_the_saved_text_while_another_save_is_in_flight_saves_it(self):
        # "opus-2" sale; antes de la confirmación se teclea "opus" (lo guardado AÚN es "opus") y se sale: es lo último que
        # quiere el usuario y se guarda (en cola), en vez de perderse y que el campo pase a "opus-2".
        steps = 'type("plan", "opus-2"); endEditing("plan"); type("plan", "opus"); endEditing("plan");'
        self.assertEqual(self.check(steps, '[runner.calls.at(-1).slice(3), queue.map(args => args.slice(1)), isBound("plan"), shown("plan")]'),
                         [['set-role', 'plan', 'claude', 'opus-2', 'high'], [['plan', 'claude', 'opus', 'high']], False, 'opus'])
        steps += 'reply({ok: true, roles: {...ROLES, plan: role("claude", "opus-2", "high")}});'
        self.assertEqual(self.check(steps, '[runner.calls.at(-1).slice(3), saved, isBound("plan"), shown("plan")]'),
                         [['set-role', 'plan', 'claude', 'opus', 'high'], [], False, 'opus'])  # la primera confirmación no pisa lo tecleado
        steps += 'reply({ok: true, roles: {...ROLES, plan: role("claude", "opus", "high")}});'
        self.assertEqual(self.check(steps, '[saved, isBound("plan"), shown("plan"), roles.plan.model]'), [['plan'], True, 'opus', 'opus'])

    def test_leaving_the_field_with_what_was_already_sent_saves_nothing_more_and_waits_for_the_confirmation(self):
        steps = ('type("plan", "opus-2"); endEditing("plan"); const before = runner.calls.length + queue.length;'
                 'endEditing("plan");')  # salir otra vez, sin teclear: no se envía de nuevo
        self.assertEqual(self.check(steps, '[runner.calls.length + queue.length - before, isBound("plan")]'), [0, False])
        steps += 'type("plan", "opus-2x"); type("plan", "opus-2"); endEditing("plan");'  # se teclea y se deja lo enviado
        self.assertEqual(self.check(steps, '[runner.calls.length + queue.length - before, isBound("plan"), shown("plan")]'),
                         [0, False, 'opus-2'])  # sin enlazar: lo guardado aún es "opus"
        steps += 'reply({ok: true, roles: {...ROLES, plan: role("claude", "opus-2", "high")}});'
        self.assertEqual(self.check(steps, '[saved, isBound("plan"), shown("plan")]'), [['plan'], True, 'opus-2'])
        steps += 'refresh(); reply(stateOf({...ROLES, plan: role("claude", "externo", "high")})); reply({ok: true, usage: []});'
        self.assertEqual(self.check(steps, 'shown("plan")'), 'externo')  # y Actualizar vuelve a mostrar lo guardado

    def test_a_model_typed_while_another_field_of_the_role_is_in_flight_keeps_its_agent_and_effort(self):
        # El esfuerzo "low" está en vuelo (lo guardado sigue siendo "high"): teclear un modelo no debe devolverlo a "high".
        steps = 'pickEffort("plan", "low"); type("plan", "x"); endEditing("plan");'
        self.assertEqual(self.check(steps, '[runner.calls.at(-1).slice(3), queue.map(args => args.slice(1))]'),
                         [['set-role', 'plan', 'claude', 'opus', 'low'], [['plan', 'claude', 'x', 'low']]])

    def test_an_effort_clicked_after_changing_the_agent_keeps_the_new_agent(self):
        # Caso 1 de N1: plan es claude/opus/high; se pulsa codex (sale {codex, "", high}) y, ANTES de la confirmación, el
        # esfuerzo "low". Parte de lo último enviado: {codex, "", low}, no {claude, "opus", low}, que desharía el cambio.
        steps = 'pickAgent("plan", "codex"); pickEffort("plan", "low");'
        self.assertEqual(self.check(steps, '[runner.calls.at(-1).slice(3), queue.map(args => args.slice(1))]'),
                         [['set-role', 'plan', 'codex', '', 'high'], [['plan', 'codex', '', 'low']]])
        # Lo que se ve mientras tanto es lo vigente, no lo guardado (lo guardado sigue siendo claude/opus/high). Se calcula
        # con las expresiones `selected:`, `model:`, `visible:` y `text:` de Panel.qml, no con las de esta prueba.
        steps = 'pickAgent("plan", "codex");'
        self.assertEqual(self.check(steps, '[effective("plan"), roles.plan]'),
                         [{'agent': 'codex', 'model': '', 'effort': 'high'}, {'agent': 'claude', 'model': 'opus', 'effort': 'high'}])
        self.assertEqual(self.check(steps, '[agentSelected("plan", "codex"), agentSelected("plan", "claude"), agentEnabled("plan", "codex")]'),
                         [True, False, True])
        self.assertEqual(self.check(steps, '[effortList("plan"), effortSelected("plan", "high"), effortSelected("plan", "low")]'),
                         [['low', 'medium', 'high'], True, False])  # los esfuerzos de codex, no los de claude
        self.assertEqual(self.check(steps, '[shown("plan"), noteShown("plan"), openEnabled("plan")]'),
                         ['', False, False])  # el campo no enseña el modelo de claude bajo codex; abrir espera a la confirmación
        steps += 'reply({ok: true, roles: {...ROLES, plan: role("codex", "", "high")}});'
        self.assertEqual(self.check(steps, '[shown("plan"), openEnabled("plan"), agentSelected("plan", "codex"), effortList("plan")]'),
                         ['', True, True, ['low', 'medium', 'high']])
        steps = 'pickAgent("code", "claude");'  # otro papel: su selección no depende del guardado de plan
        self.assertEqual(self.check(steps, '[agentSelected("code", "claude"), agentSelected("plan", "claude"), effortList("code"), shown("code")]'),
                         [True, True, ['low', 'high'], ''])
        # Con las dos confirmaciones queda lo último que se pidió.
        steps = ('pickAgent("plan", "codex"); pickEffort("plan", "low");'
                 'reply({ok: true, roles: {...ROLES, plan: role("codex", "", "high")}});'
                 'reply({ok: true, roles: {...ROLES, plan: role("codex", "", "low")}});')
        self.assertEqual(self.check(steps, '[runner.calls.at(-1).slice(3), roles.plan, shown("plan"), effective("plan"), saved]'),
                         [['set-role', 'plan', 'codex', '', 'low'], {'agent': 'codex', 'model': '', 'effort': 'low'}, '',
                          {'agent': 'codex', 'model': '', 'effort': 'low'}, ['plan']])  # solo avisa la última confirmación

    def test_an_agent_clicked_after_choosing_an_effort_keeps_the_effort(self):
        # Caso 2 de N1: se pulsa "low" (sale {claude, opus, low}) y, antes de la confirmación, codex: el esfuerzo "low"
        # se conserva ({codex, "", low}); partiendo de lo guardado ("high") saldría {codex, "", high}.
        steps = 'pickEffort("plan", "low"); pickAgent("plan", "codex");'
        self.assertEqual(self.check(steps, '[runner.calls.at(-1).slice(3), queue.map(args => args.slice(1))]'),
                         [['set-role', 'plan', 'claude', 'opus', 'low'], [['plan', 'codex', '', 'low']]])
        steps += ('reply({ok: true, roles: {...ROLES, plan: role("claude", "opus", "low")}});'
                  'reply({ok: true, roles: {...ROLES, plan: role("codex", "", "low")}});')
        self.assertEqual(self.check(steps, '[runner.calls.at(-1).slice(3), roles.plan, shown("plan")]'),
                         [['set-role', 'plan', 'codex', '', 'low'], {'agent': 'codex', 'model': '', 'effort': 'low'}, ''])

    def test_leaving_the_field_untouched_after_changing_the_agent_does_not_save_the_old_model_for_the_new_agent(self):
        # E1: plan es claude/opus/high; se pulsa codex (sale {codex, "", high}) y, ANTES de la confirmación, el campo pierde
        # el foco (o se pulsa Enter) sin haber tecleado nada. El campo muestra lo vigente (""), no lo guardado ("opus"), así
        # que no hay cambio: no se encola nada y codex no recibe el modelo "opus" que el usuario nunca tecleó para él.
        steps = 'pickAgent("plan", "codex"); endEditing("plan");'
        self.assertEqual(self.check(steps, '[queue, runner.calls.at(-1).slice(3), shown("plan"), isBound("plan"), effective("plan")]'),
                         [[], ['set-role', 'plan', 'codex', '', 'high'], '', True,
                          {'agent': 'codex', 'model': '', 'effort': 'high'}])
        steps += 'endEditing("plan");'  # y otra vez: sigue sin enviarse nada
        self.assertEqual(self.check(steps, '[queue, runner.calls.length]'), [[], 3])  # status, usage y el único guardado
        steps += 'reply({ok: true, roles: {...ROLES, plan: role("codex", "", "high")}});'
        self.assertEqual(self.check(steps, '[runner.calls.length, queue, shown("plan"), saved, roles.plan]'),
                         [3, [], '', ['plan'], {'agent': 'codex', 'model': '', 'effort': 'high'}])
        # Lo mismo tras pulsar un esfuerzo: el campo sigue mostrando el modelo del último envío y salir de él no guarda nada.
        steps = 'pickEffort("plan", "low"); endEditing("plan");'
        self.assertEqual(self.check(steps, '[queue, runner.calls.at(-1).slice(3), shown("plan")]'),
                         [[], ['set-role', 'plan', 'claude', 'opus', 'low'], 'opus'])

    def test_a_model_typed_before_changing_the_agent_is_dropped_and_never_goes_to_the_new_agent(self):
        # H1/H3: plan es claude/opus/high; se teclea "opus-2" (el campo se desengancha), se pulsa codex (sale {codex, "", high}
        # y lo tecleado se descarta) y, ANTES de la confirmación, se pulsa Enter o el campo pierde el foco.
        steps = 'type("plan", "opus-2"); pickAgent("plan", "codex");'
        self.assertEqual(self.check(steps, '[runner.calls.at(-1).slice(3), shown("plan"), isBound("plan"), effective("plan"), '
                                           'agentSelected("plan", "codex"), agentSelected("plan", "claude")]'),
                         [['set-role', 'plan', 'codex', '', 'high'], '', True, {'agent': 'codex', 'model': '', 'effort': 'high'},
                          True, False])
        steps += 'endEditing("plan");'
        self.assertEqual(self.check(steps, '[queue, runner.calls.length, shown("plan"), isBound("plan"), '
                                           'agentSelected("plan", "codex"), agentSelected("plan", "claude")]'),
                         [[], 3, '', True, True, False])
        steps += 'endEditing("plan");'  # y otra vez: sigue sin enviarse nada
        self.assertEqual(self.check(steps, '[queue, runner.calls.length]'), [[], 3])
        # Con la confirmación, codex se queda sin modelo (no con "opus-2"), el campo sigue enlazado a lo guardado y lo
        # tecleado no reaparece al actualizar ni al salir otra vez del campo.
        steps += 'reply({ok: true, roles: {...ROLES, plan: role("codex", "", "high")}}); endEditing("plan");'
        self.assertEqual(self.check(steps, '[queue, runner.calls.length, shown("plan"), isBound("plan"), saved, roles.plan, '
                                           'agentSelected("plan", "codex"), agentSelected("plan", "claude")]'),
                         [[], 3, '', True, ['plan'], {'agent': 'codex', 'model': '', 'effort': 'high'}, True, False])

    def test_after_dropping_a_typed_model_the_field_and_the_note_of_an_agent_that_needs_one_agree(self):
        steps = 'type("plan", "opus-2"); pickAgent("plan", "agy"); endEditing("plan");'
        self.assertEqual(self.check(steps, '[queue, shown("plan"), noteShown("plan"), isBound("plan")]'), [[], '', True, True])
        steps += 'reply({ok: true, roles: {...ROLES, plan: role("agy", "", "minimal")}}); endEditing("plan");'
        self.assertEqual(self.check(steps, '[queue, runner.calls.length, shown("plan"), noteShown("plan"), roles.plan]'),
                         [[], 3, '', True, {'agent': 'agy', 'model': '', 'effort': 'minimal'}])

    def test_a_rejected_agent_change_leaves_the_field_on_what_is_saved_and_leaving_it_saves_nothing(self):
        steps = ('type("plan", "opus-2"); pickAgent("plan", "codex"); reply({ok: false, error: "not-installed"}, 1);'
                 'endEditing("plan");')
        self.assertEqual(self.check(steps, '[queue, runner.calls.length, shown("plan"), isBound("plan"), error, saved, '
                                           'agentSelected("plan", "claude"), agentSelected("plan", "codex")]'),
                         [[], 3, 'opus', True, 'not-installed', [], True, False])

    # R1/R4: plan es claude/opus/high; se pulsa codex (sale {codex, "", high}), mientras está en vuelo se teclea "g" (es para
    # codex) y el backend termina el guardado sin éxito: en ese mismo momento lo vigente vuelve a claude/opus, se descarta
    # lo tecleado y el campo se vuelve a enlazar (muestra "opus"). Lo que se siga tecleando es de claude y se añade a lo
    # que muestra el campo ("opus" + "pt-5"): nada de "g" llega a claude. Ningún guardado lleva un modelo que empiece por "g".
    TYPING_FOR_CODEX = 'pickAgent("plan", "codex"); type("plan", "g");'
    CLAUDE = {'agent': 'claude', 'model': 'opus', 'effort': 'high'}
    MODELS_STARTING_WITH_G = 'runner.calls.filter(call => call[3] === "set-role" && call[6].startsWith("g")).length'
    # Lo que ve el usuario en la fila de plan: nada enviado, claude seleccionado y codex no, campo enlazado a lo vigente.
    BACK_ON_CLAUDE = ('[queue, runner.calls.length, shown("plan"), isBound("plan"), effective("plan"), '
                      'agentSelected("plan", "claude"), agentSelected("plan", "codex"), rows.plan.roleRow.typedAgent]')

    def test_a_rejected_agent_change_drops_what_was_typed_for_the_other_agent_at_that_moment(self):
        for error in ('not-installed', 'write-failed'):
            with self.subTest(error=error):
                steps = self.TYPING_FOR_CODEX + f'reply({{ok: false, error: "{error}"}}, 1);'
                self.assertEqual(self.check(steps, f'[{self.BACK_ON_CLAUDE}, error, saved]'),
                                 [[[], 3, 'opus', True, self.CLAUDE, True, False, ''], error, []])
                steps += 'endEditing("plan");'  # salir del campo no envía nada: ya no hay nada tecleado para codex
                self.assertEqual(self.check(steps, f'[queue, runner.calls.length, {self.MODELS_STARTING_WITH_G}]'), [[], 3, 0])

    def test_a_save_that_changes_the_agent_and_does_not_start_drops_what_was_typed_when_it_fails(self):
        # El guardado espera en la cola detrás de Actualizar: mientras tanto lo vigente es codex y lo tecleado se conserva;
        # al no arrancar, lo vigente vuelve a claude y se descarta.
        steps = ('refresh(); pickAgent("plan", "codex"); type("plan", "g"); runner.accept = false;'
                 'reply(stateOf(ROLES));')
        self.assertEqual(self.check(steps, f'[{self.BACK_ON_CLAUDE}, error, saved]'),
                         [[[], 5, 'opus', True, self.CLAUDE, True, False, ''], 'not-started', []])
        steps = 'refresh(); pickAgent("plan", "codex"); type("plan", "g"); reply(stateOf(ROLES));'  # aún en cola
        self.assertEqual(self.check(steps, '[shown("plan"), isBound("plan"), rows.plan.roleRow.typedAgent, queue.length, '
                                           'agentSelected("plan", "codex"), agentSelected("plan", "claude")]'),
                         ['g', False, 'codex', 1, True, False])

    def test_what_is_typed_after_a_rejection_is_for_the_current_agent_and_is_never_saved_with_another(self):
        # El campo es el de Qt: tras el rechazo muestra "opus" y teclear añade a ello (shown + "pt-5"). Termine donde termine
        # (Enter, esfuerzo o pulsar de nuevo claude) se guarda con claude lo tecleado después del rechazo, nunca lo tecleado
        # para codex. Sin volver a enlazar el campo (follow en onCommandEnded) seguiría mostrando "g" y se guardaría "gpt-5".
        endings = {'enter': ('endEditing("plan");', ['set-role', 'plan', 'claude', 'opuspt-5', 'high']),
                   'effort': ('pickEffort("plan", "low");', ['set-role', 'plan', 'claude', 'opuspt-5', 'low']),
                   'agent': ('pickAgent("plan", "claude");', ['set-role', 'plan', 'claude', 'opuspt-5', 'high'])}
        for name, (ending, saved) in endings.items():
            with self.subTest(ending=name):
                steps = (self.TYPING_FOR_CODEX + 'reply({ok: false, error: "write-failed"}, 1); type("plan", shown("plan") + "pt-5");'
                         + ending)
                self.assertEqual(self.check(steps, f'[queue, runner.calls.length, runner.calls.at(-1).slice(3), '
                                                   f'{self.MODELS_STARTING_WITH_G}, shown("plan"), agentSelected("plan", "claude"), '
                                                   'agentSelected("plan", "codex")]'),
                                 [[], 4, saved, 0, 'opuspt-5', True, False])
        steps = self.TYPING_FOR_CODEX + 'reply({ok: false, error: "write-failed"}, 1); type("plan", shown("plan") + "-3");'
        self.assertEqual(self.check(steps, '[rows.plan.roleRow.typedAgent, shown("plan")]'),
                         ['claude', 'opus-3'])  # anotado en la primera pulsación

    def test_a_click_after_a_rejected_agent_change_starts_from_what_is_current(self):
        steps = self.TYPING_FOR_CODEX + 'reply({ok: false, error: "not-installed"}, 1); pickEffort("plan", "low");'
        self.assertEqual(self.check(steps, f'[queue, runner.calls.length, runner.calls.at(-1).slice(3), {self.MODELS_STARTING_WITH_G},'
                                           'shown("plan"), isBound("plan"), agentSelected("plan", "claude"), agentSelected("plan", "codex")]'),
                         [[], 4, ['set-role', 'plan', 'claude', 'opus', 'low'], 0, 'opus', True, True, False])  # el campo sigue lo enviado
        steps = self.TYPING_FOR_CODEX + 'reply({ok: false, error: "not-installed"}, 1); pickAgent("plan", "agy");'
        self.assertEqual(self.check(steps, '[queue, runner.calls.at(-1).slice(3), agentSelected("plan", "agy"), agentSelected("plan", "claude")]'),
                         [[], ['set-role', 'plan', 'agy', '', 'minimal'], True, False])

    def test_what_is_typed_while_the_change_is_in_flight_survives_when_the_change_is_accepted(self):
        # Contraste con el rechazo: aceptado el cambio, "gpt" sigue siendo de codex y es lo que se guarda al salir del campo.
        steps = ('pickAgent("plan", "codex"); type("plan", shown("plan") + "gpt");'
                 'reply({ok: true, roles: {...ROLES, plan: role("codex", "", "high")}}); endEditing("plan");')
        self.assertEqual(self.check(steps, '[queue, runner.calls.at(-1).slice(3), shown("plan"), rows.plan.roleRow.typedAgent, '
                                           'agentSelected("plan", "codex"), agentSelected("plan", "claude")]'),
                         [[], ['set-role', 'plan', 'codex', 'gpt', 'high'], 'gpt', 'codex', True, False])

    # R1/R4, variante con Actualizar: se teclea "opus-2" para claude y el estado trae codex guardado desde fuera. Al llegar
    # lo vigente es codex: se descarta lo tecleado y el campo muestra el modelo de codex ya, sin esperar a salir de él.
    TYPED_FOR_CLAUDE_THEN_CODEX_ARRIVES = ('type("plan", "opus-2"); refresh();'
                                           'reply(stateOf({...ROLES, plan: role("codex", "", "high")}));')
    SET_ROLES_WITH_OPUS_2 = 'runner.calls.filter(call => call[3] === "set-role" && call[6].includes("opus-2")).length'

    def test_what_is_typed_for_one_agent_is_dropped_when_refreshing_brings_another_agent(self):
        self.assertEqual(self.check(self.TYPED_FOR_CLAUDE_THEN_CODEX_ARRIVES,
                                    '[shown("plan"), isBound("plan"), rows.plan.roleRow.typedAgent, '
                                    'agentSelected("plan", "codex"), agentSelected("plan", "claude")]'),
                         ['', True, '', True, False])
        steps = self.TYPED_FOR_CLAUDE_THEN_CODEX_ARRIVES + 'reply({ok: true, usage: []}); endEditing("plan");'
        self.assertEqual(self.check(steps, f'[queue, runner.calls.length, {self.SET_ROLES_WITH_OPUS_2}, shown("plan"), isBound("plan")]'),
                         [[], 4, 0, '', True])  # status, usage, y el status y el usage de Actualizar: ningún guardado

    def test_what_is_typed_after_refreshing_brought_another_agent_is_saved_with_that_agent(self):
        endings = {'enter': ('endEditing("plan");', ['set-role', 'plan', 'codex', 'gpt', 'high']),
                   'effort': ('pickEffort("plan", "low");', ['set-role', 'plan', 'codex', 'gpt', 'low']),
                   'agent': ('pickAgent("plan", "codex");', ['set-role', 'plan', 'codex', 'gpt', 'high'])}
        for name, (ending, saved) in endings.items():
            with self.subTest(ending=name):
                # Se añade a lo que muestra el campo (el modelo de codex, vacío): sin el nuevo enlace sería "opus-2gpt".
                steps = (self.TYPED_FOR_CLAUDE_THEN_CODEX_ARRIVES + 'type("plan", shown("plan") + "gpt"); reply({ok: true, usage: []});'
                         + ending)
                self.assertEqual(self.check(steps, f'[queue, runner.calls.length, runner.calls.at(-1).slice(3), '
                                                   f'{self.SET_ROLES_WITH_OPUS_2}, shown("plan"), agentSelected("plan", "codex"), '
                                                   'agentSelected("plan", "claude")]'),
                                 [[], 5, saved, 0, 'gpt', True, False])

    def test_a_model_typed_for_a_rejected_agent_does_not_cross_roles(self):
        steps = (self.TYPING_FOR_CODEX + 'reply({ok: false, error: "not-installed"}, 1);'
                 'type("code", shown("code") + "x"); endEditing("code");')
        self.assertEqual(self.check(steps, f'[queue, runner.calls.length, runner.calls.at(-1).slice(3), {self.MODELS_STARTING_WITH_G}, '
                                           'shown("plan"), agentSelected("plan", "claude"), agentSelected("plan", "codex"), '
                                           'agentSelected("code", "codex")]'),
                         [[], 4, ['set-role', 'code', 'codex', 'x', 'high'], 0, 'opus', True, False, True])

    def test_a_model_typed_after_changing_the_agent_is_saved_with_the_new_agent(self):
        steps = 'type("plan", "opus-2"); pickAgent("plan", "codex"); type("plan", "gpt"); endEditing("plan");'
        self.assertEqual(self.check(steps, '[queue.map(args => args.slice(1)), shown("plan"), isBound("plan")]'),
                         [[['plan', 'codex', 'gpt', 'high']], 'gpt', False])
        steps += 'reply({ok: true, roles: {...ROLES, plan: role("codex", "", "high")}});'  # primera confirmación: no pisa lo tecleado
        self.assertEqual(self.check(steps, '[runner.calls.at(-1).slice(3), shown("plan"), isBound("plan"), saved]'),
                         [['set-role', 'plan', 'codex', 'gpt', 'high'], 'gpt', False, []])
        steps += 'reply({ok: true, roles: {...ROLES, plan: role("codex", "gpt", "high")}});'
        self.assertEqual(self.check(steps, '[shown("plan"), isBound("plan"), saved, roles.plan]'),
                         ['gpt', True, ['plan'], {'agent': 'codex', 'model': 'gpt', 'effort': 'high'}])

    def test_a_model_typed_before_picking_an_effort_goes_with_it_and_leaving_the_field_adds_nothing(self):
        # Pulsar un esfuerzo no cambia de agente: lo tecleado sigue siendo de ese agente y se envía; el campo ya muestra
        # lo enviado, así que salir de él no guarda nada más y la confirmación lo enlaza.
        steps = 'type("plan", "opus-2"); pickEffort("plan", "low"); endEditing("plan");'
        self.assertEqual(self.check(steps, '[runner.calls.at(-1).slice(3), queue, shown("plan"), isBound("plan")]'),
                         [['set-role', 'plan', 'claude', 'opus-2', 'low'], [], 'opus-2', False])
        steps += 'reply({ok: true, roles: {...ROLES, plan: role("claude", "opus-2", "low")}});'
        self.assertEqual(self.check(steps, '[shown("plan"), isBound("plan"), saved]'), ['opus-2', True, ['plan']])

    def test_the_model_field_and_the_note_agree_while_the_agent_change_is_in_flight(self):
        # Antigravity lleva el esfuerzo en el nombre del modelo: el aviso (View.needsModelNote, sobre lo vigente) sale si el
        # modelo está vacío, y el campo tiene que estar vacío con él, no mostrar el "opus" de claude.
        steps = 'pickAgent("plan", "agy");'
        self.assertEqual(self.check(steps, '[shown("plan"), noteShown("plan"), effortList("plan"), effortSelected("plan", "minimal")]'),
                         ['', True, ['minimal'], True])
        # Lo que se teclea a continuación se guarda con el agente nuevo y quita el aviso.
        steps += 'type("plan", "gemini"); endEditing("plan");'
        self.assertEqual(self.check(steps, '[queue.map(args => args.slice(1)), noteShown("plan"), shown("plan")]'),
                         [[['plan', 'agy', 'gemini', 'minimal']], False, 'gemini'])

    def test_clicks_in_a_row_start_from_the_last_one_and_not_from_a_model_that_is_no_longer_current(self):
        # Volver al agente anterior mientras el cambio está en vuelo parte del agente nuevo: sin modelo del viejo.
        steps = 'pickAgent("plan", "codex"); pickAgent("plan", "claude");'
        self.assertEqual(self.check(steps, 'queue.map(args => args.slice(1))'), [['plan', 'claude', '', 'high']])
        # Pulsar otra vez el agente vigente no resucita el modelo guardado ("opus"): el campo ya no lo muestra bajo codex.
        steps = 'pickAgent("plan", "codex"); pickAgent("plan", "codex");'
        self.assertEqual(self.check(steps, '[shown("plan"), queue.map(args => args.slice(1))]'), ['', [['plan', 'codex', '', 'high']]])
        # Lo tecleado después de enviar sí vale (el campo ya no sigue lo guardado) y se guarda con el agente vigente.
        steps = 'pickAgent("plan", "codex"); type("plan", "mini"); pickEffort("plan", "low");'
        self.assertEqual(self.check(steps, 'queue.map(args => args.slice(1))'), [['plan', 'codex', 'mini', 'low']])
        # Sin guardado en vuelo manda lo guardado, también lo tecleado.
        steps = 'type("plan", "opus-2"); pickEffort("plan", "low");'
        self.assertEqual(self.check(steps, 'runner.calls.at(-1).slice(3)'), ['set-role', 'plan', 'claude', 'opus-2', 'low'])

    def test_the_other_roles_are_not_affected_by_a_save_in_flight(self):
        # El guardado de plan (agy) está en vuelo; code (codex) pide su propio esfuerzo: parte de lo suyo, no de lo de plan.
        steps = 'pickAgent("plan", "agy"); pickEffort("code", "low");'
        self.assertEqual(self.check(steps, '[effective("code"), effective("plan"), queue.map(args => args.slice(1)), shown("code"), shown("plan")]'),
                         [{'agent': 'codex', 'model': '', 'effort': 'low'}, {'agent': 'agy', 'model': '', 'effort': 'minimal'},
                          [['code', 'codex', '', 'low']], '', ''])

    def test_a_rejected_save_then_typing_back_the_saved_text_follows_the_saved_value(self):
        # El guardado rechazado deja de estar pendiente: volver a teclear lo guardado y salir enlaza el campo y no guarda.
        steps = ('type("plan", "mala modelo"); endEditing("plan"); reply({ok: false, error: "invalid-model"}, 1);'
                 'const before = runner.calls.length; type("plan", "opus"); endEditing("plan");')
        self.assertEqual(self.check(steps, '[runner.calls.length - before, isBound("plan"), shown("plan"), error, saved]'),
                         [0, True, 'opus', 'invalid-model', []])
        steps += 'refresh(); reply(stateOf({...ROLES, plan: role("claude", "externo", "high")})); reply({ok: true, usage: []});'
        self.assertEqual(self.check(steps, 'shown("plan")'), 'externo')

    def test_a_set_role_that_does_not_start_is_not_pending_so_typing_back_the_saved_text_follows_it(self):
        steps = ('runner.accept = false; type("plan", "opus-2"); endEditing("plan"); runner.accept = true;'
                 'const before = runner.calls.length; type("plan", "opus"); endEditing("plan");')
        self.assertEqual(self.check(steps, '[error, runner.calls.length - before, isBound("plan"), shown("plan")]'),
                         ['not-started', 0, True, 'opus'])

    def test_leaving_the_field_with_a_change_keeps_it_unbound_until_the_save_is_confirmed(self):
        steps = 'type("plan", "opus-2"); endEditing("plan");'
        self.assertEqual(self.check(steps, '[isBound("plan"), shown("plan"), runner.calls.at(-1).slice(3)]'),
                         [False, 'opus-2', ['set-role', 'plan', 'claude', 'opus-2', 'high']])


class ViewTests(NodeCase):
    ROLE = {'agent': 'claude', 'model': 'opus', 'effort': 'high'}
    AGENTS = [{'id': 'claude', 'installed': True, 'efforts': ['low', 'high'], 'effortInModel': False},
              {'id': 'codex', 'installed': True, 'efforts': ['low', 'medium'], 'effortInModel': False},
              {'id': 'agy', 'installed': False, 'efforts': ['minimal'], 'effortInModel': True},
              {'id': 'pi', 'installed': True, 'efforts': []}]

    def view(self, function, *args):
        return run('View.js', function, *args)

    def test_the_banner_has_an_order_of_importance(self):
        banner = lambda *args: self.view('banner', *args)  # noqa: E731
        self.assertEqual(banner('es', '', '', True, False), {'visible': False, 'isError': False, 'text': ''})
        self.assertEqual(banner('es', 'invalid-model', 'saved', False, True),
                         {'visible': True, 'isError': True, 'text': 'Modelo no válido: usa letras, números y . _ : / -'})
        self.assertEqual(banner('en', '', 'saved', False, True), {'visible': True, 'isError': False, 'text': 'Saved.'})
        self.assertEqual(banner('en', '', '', False, True)['text'], 'foot is missing: install it from the Fedora repositories to open agents.')
        self.assertEqual(banner('en', '', '', True, True)['text'], 'The saved roles were not valid; defaults are shown.')
        self.assertEqual(banner('es', 'not-started', '', True, False)['text'], 'No se pudo iniciar la operación; inténtalo de nuevo.')

    def test_the_usage_line(self):
        line = lambda language, usage, loading: self.view('usageLine', language, usage, 'codex', loading)  # noqa: E731
        self.assertEqual(line('es', {}, True), 'Leyendo uso…')
        self.assertEqual(line('es', {}, False), '')
        self.assertEqual(line('en', {'codex': {'state': 'usage-failed', 'windows': []}}, False), 'Usage could not be read.')
        rows = [{'label': '5h', 'used': 41, 'resetMinutes': None}]
        self.assertEqual(line('es', {'codex': {'state': 'ok', 'windows': rows}}, True), '5 h: 41 % usado')

    def test_the_kept_effort_is_the_nearest_the_new_agent_accepts(self):
        kept = lambda agent, effort: self.view('keptEffort', self.AGENTS, agent, effort)  # noqa: E731
        self.assertEqual(kept('codex', 'low'), 'low')
        self.assertEqual(kept('claude', 'medium'), 'high')  # no lo admite: high si lo hay
        self.assertEqual(kept('agy', 'high'), 'minimal')  # si no, el primero
        self.assertEqual(kept('pi', 'high'), 'high')  # sin lista, el que había
        self.assertEqual(kept('nadie', 'low'), 'low')

    def test_which_agents_can_be_opened(self):
        can = lambda agent, terminal: self.view('canOpen', self.AGENTS, agent, terminal)  # noqa: E731
        self.assertTrue(can('claude', True))
        self.assertFalse(can('claude', False))
        self.assertFalse(can('agy', True))
        self.assertFalse(can('nadie', True))

    def test_the_effort_note_only_shows_for_agents_that_need_a_model(self):
        note = lambda agent, model: self.view('needsModelNote', self.AGENTS, {'agent': agent, 'model': model})  # noqa: E731
        self.assertTrue(note('agy', ''))
        self.assertFalse(note('agy', 'gemini'))
        self.assertFalse(note('claude', ''))
        self.assertFalse(note('nadie', ''))

    def test_missing_or_odd_roles_do_not_break_the_panel(self):
        self.assertEqual(self.view('roleOf', {}, 'plan'), {'agent': '', 'model': '', 'effort': ''})
        self.assertEqual(self.view('roleOf', {'plan': 5}, 'plan'), {'agent': '', 'model': '', 'effort': ''})
        self.assertEqual(self.view('roleOf', {'plan': self.ROLE}, 'plan'), self.ROLE)
        self.assertEqual(self.view('shownModel', self.ROLE), 'opus')
        self.assertEqual(self.view('shownModel', {'model': 7}), '')
        self.assertEqual(self.view('shownModel', self.view('roleOf', {}, 'plan')), '')
        # El campo enseña el modelo de lo vigente: con un guardado en vuelo, el del último envío y no el guardado.
        sent = {'role': 'plan', 'agent': 'codex', 'model': '', 'effort': 'high'}
        self.assertEqual(self.view('shownModel', self.view('effectiveRole', self.ROLE, True, sent)), '')
        self.assertEqual(self.view('shownModel', self.view('effectiveRole', self.ROLE, False, sent)), 'opus')
        self.assertEqual(self.view('effortsOf', self.AGENTS, 'nadie'), [])
        self.assertEqual(self.view('effortsOf', self.AGENTS, 'codex'), ['low', 'medium'])

    def test_choosing_an_agent_keeps_the_model_only_for_the_same_agent(self):
        choice = lambda agent, typed: self.view('agentChoice', self.AGENTS, self.ROLE, 'plan', agent, typed)  # noqa: E731
        self.assertEqual(choice('claude', 'tecleado'), {'role': 'plan', 'agent': 'claude', 'model': 'tecleado', 'effort': 'high'})
        self.assertEqual(choice('codex', 'tecleado'), {'role': 'plan', 'agent': 'codex', 'model': '', 'effort': 'low'})  # high no existe en codex

    def test_choosing_an_effort_saves_what_the_field_shows(self):
        self.assertEqual(self.view('effortChoice', self.ROLE, 'plan', 'sin guardar', 'low'),
                         {'role': 'plan', 'agent': 'claude', 'model': 'sin guardar', 'effort': 'low'})

    def test_finishing_the_edit_saves_only_a_change(self):
        self.assertIsNone(self.view('modelEdit', self.ROLE, 'plan', 'opus'))
        self.assertEqual(self.view('modelEdit', self.ROLE, 'plan', 'otro'),
                         {'role': 'plan', 'agent': 'claude', 'model': 'otro', 'effort': 'high'})
        self.assertEqual(self.view('modelEdit', self.ROLE, 'plan', '')['model'], '')  # vaciarlo es un cambio

    def test_the_current_value_of_a_role_is_the_last_one_sent_while_its_save_is_pending(self):
        sent = {'role': 'plan', 'agent': 'codex', 'model': 'opus-2', 'effort': 'low'}
        self.assertEqual(self.view('effectiveRole', self.ROLE, True, sent), {'agent': 'codex', 'model': 'opus-2', 'effort': 'low'})
        self.assertEqual(self.view('effectiveRole', self.ROLE, False, sent), self.ROLE)  # terminado: manda lo guardado
        self.assertEqual(self.view('effectiveRole', self.ROLE, True, None), self.ROLE)  # nada enviado desde el panel
        self.assertEqual(self.view('effectiveRole', self.ROLE, True, 'x'), self.ROLE)
        # modelEdit contra lo vigente: volver al modelo guardado mientras otro está en vuelo SÍ es un cambio.
        pending = self.view('effectiveRole', self.ROLE, True, sent)
        self.assertEqual(self.view('modelEdit', pending, 'plan', 'opus'),
                         {'role': 'plan', 'agent': 'codex', 'model': 'opus', 'effort': 'low'})
        self.assertIsNone(self.view('modelEdit', pending, 'plan', 'opus-2'))  # lo ya enviado no se envía otra vez

    def test_only_a_choice_that_changes_the_agent_drops_what_was_typed(self):
        choice = lambda agent: self.view('agentChoice', self.AGENTS, self.ROLE, 'plan', agent, 'tecleado')  # noqa: E731
        changes = lambda agent: self.view('changesAgent', self.ROLE, choice(agent))  # noqa: E731
        self.assertTrue(changes('codex'))
        self.assertEqual(choice('codex')['model'], '')  # y lo enviado es vacío: lo que el campo pasa a mostrar
        self.assertFalse(changes('claude'))  # el mismo agente: se guarda lo que muestra el campo
        self.assertEqual(choice('claude')['model'], 'tecleado')
        # Las elecciones parten de lo vigente: agente nuevo + esfuerzo, y esfuerzo + agente nuevo.
        sent = {'agent': 'codex', 'model': '', 'effort': 'high'}
        self.assertEqual(self.view('effortChoice', sent, 'plan', '', 'low'),
                         {'role': 'plan', 'agent': 'codex', 'model': '', 'effort': 'low'})
        low = {'agent': 'claude', 'model': 'opus', 'effort': 'low'}
        self.assertEqual(self.view('agentChoice', self.AGENTS, low, 'plan', 'codex', 'opus')['effort'], 'low')

    def test_leaving_the_field_unchanged_follows_the_saved_value_only_without_a_pending_save(self):
        self.assertEqual(self.view('unchangedAction', False), 'follow')
        self.assertEqual(self.view('unchangedAction', True), 'adopt')

    def test_only_the_named_role_is_saved(self):
        self.assertTrue(self.view('followsSaved', 'plan', 'plan', 0, 0))
        self.assertTrue(self.view('followsSaved', 'plan', 'plan', 3, 3))
        self.assertFalse(self.view('followsSaved', 'plan', 'code', 0, 0))
        self.assertFalse(self.view('followsSaved', '', 'plan', 0, 0))  # el aviso vacío no reinicia ningún campo
        self.assertFalse(self.view('followsSaved', '', '', 0, 0))

    def test_what_was_typed_is_only_for_the_agent_it_was_typed_for(self):
        self.assertTrue(self.view('ownsTyped', self.ROLE, ''))  # nadie tecleó: el campo sigue lo vigente
        self.assertTrue(self.view('ownsTyped', self.ROLE, 'claude'))  # tecleado para el agente vigente
        self.assertFalse(self.view('ownsTyped', self.ROLE, 'codex'))  # tecleado para otro: no vale para este

    def test_typing_after_sending_the_save_keeps_the_new_text(self):
        self.assertFalse(self.view('followsSaved', 'plan', 'plan', 4, 3))  # se tecleó tras enviar: lo guardado es lo anterior


class TextLogicTests(NodeCase):
    def test_placeholders_and_missing_keys(self):
        self.assertEqual(run('Text.js', 't', 'en', 'used', {'label': '5 h', 'used': 41}), '5 h: 41 % used')
        self.assertEqual(run('Text.js', 't', 'xx', 'saved', None), 'Guardado.')  # idioma desconocido: español
        self.assertEqual(run('Text.js', 't', 'en', 'no_such_key', None), 'no_such_key')
        self.assertEqual(run('Text.js', 't', 'en', 'used', {'label': '$&'}), '$&: {used} % used')

    def test_backend_codes_become_texts(self):
        self.assertEqual(run('Text.js', 'code', 'en', 'error_', 'not-started'), 'The operation could not be started; try again.')
        self.assertEqual(run('Text.js', 'code', 'es', 'error_', 'aborted'),
                         'La operación se canceló: tardó demasiado o devolvió demasiada salida.')
        self.assertEqual(run('Text.js', 'usageState', 'en', 'needs-credentials'),
                         'Usage unavailable: it would need reading the access token, which this module does not do.')
        self.assertEqual(run('Text.js', 'usageState', 'es', 'usage-failed'), 'No se pudo leer el uso.')

    def test_durations(self):
        self.assertEqual([run('Text.js', 'duration', value) for value in (0, 59, 90, 1500, 2880)],
                         ['1 min', '59 min', '1 h 30 min', '1 d 1 h', '2 d 0 h'])

    def test_antigravity_groups_are_told_apart(self):
        rows = [{'label': '5h', 'used': 20, 'resetMinutes': 90, 'group': 'Gemini Models'},
                {'label': '5h', 'used': 5, 'resetMinutes': None, 'group': 'Claude and GPT models'}]
        text = run('Text.js', 'usageText', 'en', rows)
        self.assertEqual(text, 'Gemini Models 5 h: 20 % used (resets in 1 h 30 min)\nClaude and GPT models 5 h: 5 % used')
        self.assertEqual(len(set(text.splitlines())), 2)

    def test_ungrouped_windows_share_a_line(self):
        rows = [{'label': '5h', 'used': 41, 'resetMinutes': None}, {'label': '7d', 'used': 7, 'resetMinutes': 2880}]
        self.assertEqual(run('Text.js', 'usageText', 'es', rows), '5 h: 41 % usado · 7 d: 7 % usado (reinicia en 2 d 0 h)')


if __name__ == '__main__':
    unittest.main()
