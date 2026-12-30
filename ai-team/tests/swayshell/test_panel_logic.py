"""El cableado QML de SwayShell (las funciones de Backend.qml y los manejadores de AgentsPanel.qml) ejecutado con node.

node es imprescindible: sin él estas pruebas FALLAN (no se omiten).
"""

import sys

sys.dont_write_bytecode = True

import json
import re
import subprocess
import unittest
from typing import ClassVar

from tests.node import LOADER, NODE, ROOT, UI, NodeCase

MODULE = ROOT / 'swayshell'

# Backend.qml: se ejecutan sus funciones reales (sin Qt) con propiedades, ejecutor y señal simulados.
PRELUDE = LOADER + """
load('Reply', 'var Reply = {interpret, usageLoading, pending};');
load('state', `
    var agents = [], roles = {}, usage = {}, terminal = true, terminalName = "", configInvalid = false, loaded = false,
        error = "", notice = "", queue = [], current = [], script = "/x/ai_team.py", saved = [], hooks = [], endHooks = [],
        warnings = [], replacedHooks = [];
    function rolesReplaced() { replacedHooks.forEach(hook => hook()); }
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
# AgentsPanel.qml (onTextEdited, onEditingFinished, los onClicked de agente y esfuerzo, onRoleSaved, onCommandEnded,
# onRolesReplaced, onActiveChanged, las funciones save, follow, effective y shownModel de la fila y el enlace inicial de `text`),
# extraídos de su texto, con `backend.saving` y `setRole` del Backend.qml real, sobre un modelo mínimo de los enlaces de Qt:
#   - `text` empieza enlazado y se reevalúa cuando cambia aquello de lo que depende: `roles` se reasigna o el ejecutor
#     y la cola cambian (cada reply: `backend.saving` depende de ellos), o el papel envía un guardado (save), que
#     cambia lo vigente;
#   - TECLEAR no rompe el enlace (typeRaw): solo lo rompe una asignación desde JS (`text = valor`);
#   - Qt.binding(fn) vuelve a enlazar.
# Además se ejecutan, extraídas del mismo texto, las EXPRESIONES con que AgentsPanel.qml decide lo que se ve de cada fila
# (EXPRS): agente y esfuerzo seleccionados, agente activable, lista de esfuerzos, aviso del modelo, botón de abrir, fila
# activa, bloqueada y habilitada, botón de Programar 2 y las órdenes pendientes de Backend.qml.
# Es un modelo de esas reglas, no el motor de Qt: la entrega real de señales y de enlaces no se prueba.
PANEL = """
const later = [], revealed = [];
const Qt = {binding: fn => ({binding: fn}), callLater: fn => { if (!later.includes(fn)) later.push(fn); }};
const View = {roleOf, shownModel, agentChoice, changesAgent, effortChoice, modelEdit, effectiveRole, unchangedAction, followsSaved,
              ownsTyped, effortsOf, needsModelNote, canOpen, isActive, toggledRole, opensAfterCommit};
const panel = {openRole: '', reveal: item => revealed.push(item.modelData)};
const backend = {get roles() { return roles; }, get agents() { return agents; }, get terminal() { return terminal; }, setRole, saving,
    openAgent, get recommending() { return evaluate('recommending'); }, get switchingSecond() { return evaluate('switchingSecond'); }};
const BODIES = __BODIES__;
const EXPRS = __EXPRS__;
const compile = (name, ...params) => new Function(...params, BODIES[name]);
const evaluate = (name, roleRow, modelData, selected) =>
    new Function('roleRow', 'backend', 'View', 'modelData', 'selected', 'panel',
                 'return (' + EXPRS[name] + ');')(roleRow, backend, View, modelData, selected, panel);
const textEdited = compile('textEdited', 'roleRow', 'modelField', 'backend', 'View', 'Qt');
const editingFinished = compile('commit', 'roleRow', 'modelField', 'backend', 'View', 'Qt');
const expandedChanged = compile('expandedChanged', 'roleRow');
const toggleBody = compile('toggle', 'roleRow', 'panel', 'View', 'line');
const openBody = compile('open', 'roleRow', 'modelField', 'backend', 'View');
const heightChanged = compile('heightChanged', 'roleRow', 'Qt');
const showUnfoldedBody = compile('showUnfolded', 'roleRow', 'panel');
const roleSavedHandler = compile('roleSaved', 'role', 'roleRow', 'modelField', 'backend', 'View', 'Qt');
const commandEndedHandler = compile('commandEnded', 'roleRow', 'View');
const rolesReplacedHandler = compile('rolesReplaced', 'roleRow', 'modelField', 'backend', 'View', 'Qt');
const saveBody = compile('save', 'choice', 'roleRow', 'backend');
const followBody = compile('follow', 'roleRow', 'modelField', 'Qt');
const effectiveBody = compile('effective', 'roleRow', 'backend', 'View');
const shownModelBody = compile('shownModel', 'roleRow', 'View');
const agentClicked = compile('pickAgent', 'modelData', 'roleRow', 'modelField', 'backend', 'View');
const effortClicked = compile('pickEffort', 'modelData', 'roleRow', 'modelField', 'backend', 'View');
const activeChanged = compile('activeChanged', 'roleRow');
const initialBinding = new Function('roleRow', 'backend', 'View', 'return () => ' + EXPRS.text);
const rows = {};
for (const id of ROLE_IDS) {
    const roleRow = {modelData: id, edits: 0, sentEdits: 0, lastChoice: null, typedAgent: '', get role() { return roleOf(roles, id); },
        get active() { return evaluate('active', this); }, get locked() { return evaluate('locked', this); },
        get expanded() { return evaluate('expanded', this); }};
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
    roleRow.showUnfolded = () => showUnfoldedBody(roleRow, panel);
    modelField.text = Qt.binding(initialBinding(roleRow, backend, View));
    roleRow.commit = () => editingFinished(roleRow, modelField, backend, View, Qt);
    rows[id] = {roleRow, field, modelField, wasActive: roleRow.active, wasExpanded: false};
}
function refreshBound() {
    for (const id of ROLE_IDS) {
        const row = rows[id];
        if (row.roleRow.active !== row.wasActive) {  // onActiveChanged
            row.wasActive = row.roleRow.active;
            activeChanged(row.roleRow);
        }
        if (row.field.bound) row.field.value = row.field.bound();
    }
}
// Connections { target: backend }: roles ya está reasignado (y sus enlaces reevaluados) cuando llega la señal.
hooks.push(role => {
    refreshBound();
    for (const id of ROLE_IDS) roleSavedHandler(role, rows[id].roleRow, rows[id].modelField, backend, View, Qt);
});
// Connections { onRolesReplaced }: una recomendación acaba de sustituir los papeles.
replacedHooks.push(() => {
    refreshBound();
    for (const id of ROLE_IDS) rolesReplacedHandler(rows[id].roleRow, rows[id].modelField, backend, View, Qt);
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
function endEditing(id) { rows[id].roleRow.commit(); }
// Pulsar la línea de un papel (deshabilitada con la fila, como en Qt) y avisar a las filas que cambian (onExpandedChanged).
function toggle(id) {
    if (!rowEnabled(id)) return;
    toggleBody(rows[id].roleRow, panel, View, {forceActiveFocus: () => { blur(); focused = 'line:' + id; }});
    for (const other of ROLE_IDS) {
        const row = rows[other];
        if (row.roleRow.expanded !== row.wasExpanded) {
            row.wasExpanded = row.roleRow.expanded;
            expandedChanged(row.roleRow);
        }
    }
}
// El foco de Qt: un campo oculto por plegar lo conserva (y sigue recibiendo teclas) hasta que otro elemento lo toma.
let focused = null;
function focusField(id) { focused = id; }
function blur() { if (rows[focused]) endEditing(focused); focused = null; }
function keys(text) { if (rows[focused]) type(focused, shown(focused) + text); }
// Tras desplegar, Qt coloca las opciones (cambia el alto de la fila) y después corre lo aplazado con callLater.
function layOut(id) { heightChanged(rows[id].roleRow, Qt); later.splice(0).forEach(fn => fn()); }
function pressOpen(id) {
    if (rowEnabled(id) && openEnabled(id)) openBody(rows[id].roleRow, rows[id].modelField, backend, View);
}
function unfolded() { return ROLE_IDS.filter(id => rows[id].roleRow.expanded); }
function effective(id) { return rows[id].roleRow.effective(); }
function pickEffort(id, effort) { effortClicked(effort, rows[id].roleRow, rows[id].modelField, backend, View); }
function pickAgent(id, agent) { agentClicked(agents.find(row => row.id === agent), rows[id].roleRow, rows[id].modelField, backend, View); }
// Lo que ve el usuario en la fila de un papel, calculado con las expresiones de AgentsPanel.qml (no con las de la prueba):
const agentRow = agent => agents.find(row => row.id === agent);
function agentSelected(id, agent) { return evaluate('agentSelected', rows[id].roleRow, agentRow(agent)); }
function agentEnabled(id, agent) { return evaluate('agentEnabled', rows[id].roleRow, agentRow(agent), agentSelected(id, agent)); }
function effortList(id) { return evaluate('effortList', rows[id].roleRow); }
function effortSelected(id, effort) { return evaluate('effortSelected', rows[id].roleRow, effort); }
function noteShown(id) { return evaluate('note', rows[id].roleRow); }
function openEnabled(id) { return evaluate('openEnabled', rows[id].roleRow); }
function rowEnabled(id) { return evaluate('rowEnabled', rows[id].roleRow); }
function secondEnabled() { return evaluate('secondEnabled'); }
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
        raise AssertionError(f'AgentsPanel.qml ya no tiene {anchor!r}')
    return block_from(text, text.index('{', found.end()))


def clicked_block(text, word):
    """El `onClicked: { ... }` de AgentsPanel.qml que contiene `word` (hay varios)."""
    for found in re.finditer(r'onClicked: \{', text):
        body = block_from(text, found.end() - 1)
        if word in body:
            return body
    raise AssertionError(f'AgentsPanel.qml ya no tiene un onClicked con {word!r}')


def qml_expression(text, name, word):
    """El valor de la propiedad `name:` de AgentsPanel.qml que contiene `word` (única; puede seguir en líneas con && o ||)."""
    pattern = rf'^[ \t]*{name}: ([^\n]*(?:\n[ \t]*(?:&&|\|\|)[^\n]*)*)$'
    found = [match.group(1) for match in re.finditer(pattern, text, re.MULTILINE) if word in match.group(1)]
    if len(found) != 1:
        raise AssertionError(f'AgentsPanel.qml debería tener una sola propiedad `{name}:` con {word!r} y tiene {len(found)}')
    return found[0]


def panel_wiring():
    """PANEL con los cuerpos y las expresiones leídos de AgentsPanel.qml (si el QML cambia, la prueba lo ejecuta)."""
    panel = (MODULE / 'AgentsPanel.qml').read_text(encoding='utf-8')
    backend = (MODULE / 'Backend.qml').read_text(encoding='utf-8')
    bodies = {
        'textEdited': qml_block(panel, r'onTextEdited: '),
        'commit': qml_block(panel, r'function commit\([^)]*\)[^{]*'),
        'expandedChanged': qml_block(panel, r'onExpandedChanged: '),
        'toggle': qml_block(panel, r'function toggle\([^)]*\)[^{]*'),
        'open': qml_block(panel, r'function open\([^)]*\)[^{]*'),
        'heightChanged': qml_block(panel, r'onHeightChanged: '),
        'showUnfolded': qml_block(panel, r'function showUnfolded\([^)]*\)[^{]*'),
        'roleSaved': qml_block(panel, r'function onRoleSaved\([^)]*\)[^{]*'),
        'save': qml_block(panel, r'function save\([^)]*\)[^{]*'),
        'effective': qml_block(panel, r'function effective\([^)]*\)[^{]*'),
        'shownModel': qml_block(panel, r'function shownModel\([^)]*\)[^{]*'),
        'follow': qml_block(panel, r'function follow\([^)]*\)[^{]*'),
        'commandEnded': qml_block(panel, r'function onCommandEnded\([^)]*\)[^{]*'),
        'rolesReplaced': qml_block(panel, r'function onRolesReplaced\([^)]*\)[^{]*'),
        'pickAgent': clicked_block(panel, 'View.agentChoice'),
        'pickEffort': clicked_block(panel, 'View.effortChoice'),
        'activeChanged': qml_block(panel, r'onActiveChanged: '),
    }
    exprs = {
        'text': qml_expression(panel, 'text', 'shownModel'),  # enlace inicial del campo de modelo
        'agentSelected': qml_expression(panel, 'selected', '.agent'),
        'agentEnabled': qml_expression(panel, 'enabled', 'modelData.installed'),
        'effortSelected': qml_expression(panel, 'selected', '.effort'),
        'effortList': qml_expression(panel, 'model', 'View.effortsOf'),
        'note': qml_expression(panel, 'visible', 'View.needsModelNote'),
        'openEnabled': qml_expression(panel, 'enabled', 'roleRow.effective().agent'),
        'active': qml_expression(panel, 'readonly property bool active', 'View.isActive'),
        'locked': qml_expression(panel, 'readonly property bool locked', 'backend.'),
        'rowEnabled': qml_expression(panel, 'enabled', 'roleRow.locked'),
        'secondEnabled': qml_expression(panel, 'enabled', 'backend.switchingSecond'),
        'expanded': qml_expression(panel, 'readonly property bool expanded', 'panel.openRole'),
        'recommending': qml_expression(backend, 'readonly property bool recommending', 'Reply.'),
        'switchingSecond': qml_expression(backend, 'readonly property bool switchingSecond', 'Reply.'),
    }
    return PANEL.replace('__BODIES__', json.dumps(bodies)).replace('__EXPRS__', json.dumps(exprs))


def backend_functions():
    """Las funciones de Backend.qml como JS corriente (sin tipos), en el orden del archivo."""
    text = (MODULE / 'Backend.qml').read_text(encoding='utf-8')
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
    """Ejecuta `steps` (JS) sobre Backend.qml (y, con panel=True, sobre el cableado de AgentsPanel.qml) y da `result` como JSON."""
    wiring = f"load('panel', {json.dumps(panel_wiring())});\n" if panel else ''
    program = PRELUDE + wiring + f'run({json.dumps(steps)});\nprocess.stdout.write(JSON.stringify(value({json.dumps(result)})));'
    files = [str(UI / name) for name in ('Text.js', 'View.js', 'Reply.js')]
    done = subprocess.run([NODE, '-e', program, json.dumps(files), backend_functions()],  # noqa: S603
                          capture_output=True, text=True, timeout=60, check=False)
    if done.returncode != 0:
        raise AssertionError(done.stderr)
    return json.loads(done.stdout)


class BackendQmlTests(NodeCase):
    """Cola, finish y aviso de papel guardado: el código real de Backend.qml, no su texto."""

    def test_the_functions_are_extracted_whole(self):
        code = backend_functions()
        for name in ('reset', 'refresh', 'fail', 'saving', 'setRole', 'recommend', 'setSecondCoder', 'openAgent', 'send',
                     'next', 'finish'):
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

    def test_the_terminal_name_of_the_status_reaches_the_panel(self):
        steps = ('refresh(); runner.busy = false; finish(0, JSON.stringify('
                 '{ok: true, agents: [], roles: {}, terminal: false, terminalName: "kitty"}));')
        self.assertEqual(scenario(steps, '[terminal, terminalName]'), [False, 'kitty'])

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

    def test_a_successful_recommendation_or_save_clears_the_invalid_config_mark(self):
        ok = 'runner.busy = false; finish(0, JSON.stringify({ok: true, roles: {plan: {}}}));'
        for order in ('recommend();', 'setRole("plan", "pi", "x", "low");'):
            with self.subTest(order=order):
                self.assertFalse(scenario(f'configInvalid = true; {order} {ok}', 'configInvalid'))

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
    """El campo de modelo de cada papel, con la lógica real de View.js y Backend.qml cableada como en AgentsPanel.qml."""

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
        # con las expresiones `selected:`, `model:`, `visible:` y `text:` de AgentsPanel.qml, no con las de esta prueba.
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
    CLAUDE: ClassVar[dict] = {'agent': 'claude', 'model': 'opus', 'effort': 'high'}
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

    SET_ROLES = 'runner.calls.filter(call => call[3] === "set-role").length'

    def test_the_team_commands_are_sent_and_their_warnings_kept(self):
        steps = 'setSecondCoder(true);'
        self.assertEqual(self.check(steps, 'runner.calls.at(-1).slice(3)'), ['second-coder', 'on'])
        steps += ('reply({ok: true, roles: ROLES, warnings: [{role: "review", code: "same-family", other: "plan"}]});'
                  'recommend();')
        self.assertEqual(self.check(steps, '[runner.calls.at(-1).slice(3), warnings.length, '
                                           'Reply.pending("recommend", runner.busy, current, queue)]'),
                         [['recommend'], 1, True])
        steps += 'reply({ok: true, roles: ROLES, warnings: []});'
        state = '[warnings, notice, Reply.pending("recommend", runner.busy, current, queue)]'
        self.assertEqual(self.check(steps, state), [[], 'recommended', False])

    def test_a_recommendation_replaces_what_was_typed(self):
        steps = ('type("plan", "viejo"); recommend();'
                 'reply({ok: true, roles: {...ROLES, plan: role("claude", "sonnet", "high")}, warnings: []});'
                 'endEditing("plan");')
        self.assertEqual(self.check(steps, f'[shown("plan"), isBound("plan"), {self.SET_ROLES}]'), ['sonnet', True, 0])

    def test_a_rejected_recommendation_keeps_what_was_typed(self):
        steps = 'type("plan", "opus-2"); recommend(); reply({ok: false, error: "write-failed"}, 1);'
        self.assertEqual(self.check(steps, '[shown("plan"), isBound("plan")]'), ['opus-2', False])

    def test_turning_the_second_coder_off_drops_its_text_and_saves_nothing(self):
        steps = ('refresh(); reply(stateOf({...ROLES, code2: role("claude", "", "high")})); reply({ok: true, usage: []});'
                 'type("code2", "x"); setSecondCoder(false); reply({ok: true, roles: ROLES, warnings: []});'
                 'endEditing("code2");')
        self.assertEqual(self.check(steps, f'[{self.SET_ROLES}, shown("code2"), error]'), [0, '', ''])

    def test_no_row_saves_or_takes_clicks_while_the_recommendation_is_pending(self):
        state = f'[rowEnabled("plan"), queue.filter(args => args[0] === "set-role"), {self.SET_ROLES}, shown("plan")]'
        for name, before in (('in flight', ''), ('queued', 'refresh(); ')):
            with self.subTest(name):
                steps = f'type("plan", "opus-2"); {before}recommend(); endEditing("plan"); pickEffort("plan", "low");'
                self.assertEqual(self.check(steps, state), [False, [], 0, 'opus-2'])
        steps = 'recommend(); reply({ok: true, roles: ROLES, warnings: []});'
        self.assertTrue(self.check(steps, 'rowEnabled("plan")'))

    def test_the_second_coder_is_not_saved_while_its_switch_is_pending(self):
        steps = ('refresh(); reply(stateOf({...ROLES, code2: role("claude", "", "high")})); reply({ok: true, usage: []});'
                 'type("code2", "x"); setSecondCoder(false); endEditing("code2"); pickEffort("code2", "low");')
        state = f'[queue, {self.SET_ROLES}, rowEnabled("code2"), rowEnabled("plan"), secondEnabled()]'
        self.assertEqual(self.check(steps, state), [[], 0, False, True, False])
        steps += 'reply({ok: true, roles: ROLES, warnings: []});'
        self.assertTrue(self.check(steps, 'secondEnabled()'))

    def test_what_was_typed_for_the_second_coder_does_not_come_back_after_hiding_the_row(self):
        # También lo que llegue al campo con la fila ya oculta (aún no hay agente para el que anotarlo).
        steps = ('const two = {...ROLES, code2: role("claude", "opus", "high")};'
                 'refresh(); reply(stateOf(two)); reply({ok: true, usage: []});'
                 'type("code2", "x"); setSecondCoder(false); reply({ok: true, roles: ROLES, warnings: []});'
                 'type("code2", "y"); setSecondCoder(true); reply({ok: true, roles: two, warnings: []});')
        self.assertEqual(self.check(steps, '[shown("code2"), isBound("code2")]'), ['opus', True])

    def test_every_role_starts_folded_and_only_one_unfolds(self):
        self.assertEqual(self.check('', 'unfolded()'), [])
        self.assertEqual(self.check('toggle("plan");', 'unfolded()'), ['plan'])
        self.assertEqual(self.check('toggle("plan"); toggle("code");', 'unfolded()'), ['code'])
        self.assertEqual(self.check('toggle("plan"); toggle("plan");', 'unfolded()'), [])

    def test_folding_saves_what_was_typed_like_leaving_the_field(self):
        for name, fold in (('same line', 'toggle("plan");'), ('another line', 'toggle("code");')):
            with self.subTest(name):
                steps = f'toggle("plan"); type("plan", "opus-2"); {fold}'
                state = f'[{self.SET_ROLES}, runner.calls.at(-1).slice(3), shown("plan"), isBound("plan")]'
                self.assertEqual(self.check(steps, state), [1, ['set-role', 'plan', 'claude', 'opus-2', 'high'], 'opus-2', True])

    def test_folding_without_changes_saves_nothing(self):
        steps = 'toggle("plan"); toggle("plan");'
        self.assertEqual(self.check(steps, f'[{self.SET_ROLES}, shown("plan"), isBound("plan")]'), [0, 'opus', True])

    def test_the_focus_lost_on_hiding_does_not_save_twice(self):
        for name, fold in (('before', 'endEditing("plan"); toggle("plan");'), ('after', 'toggle("plan"); endEditing("plan");')):
            with self.subTest(name):
                steps = f'toggle("plan"); type("plan", "opus-2"); {fold}'
                self.assertEqual(self.check(steps, f'[{self.SET_ROLES}, queue]'), [1, []])

    def test_a_folded_field_keeps_no_rejected_text(self):
        steps = ('toggle("plan"); type("plan", "mala modelo"); toggle("plan");'
                 'reply({ok: false, error: "invalid-model"}, 1);')
        self.assertEqual(self.check(steps, '[shown("plan"), isBound("plan"), error]'), ['opus', True, 'invalid-model'])

    def test_folding_a_locked_row_saves_nothing_and_keeps_no_text(self):
        steps = ('refresh(); reply(stateOf({...ROLES, code2: role("claude", "", "high")})); reply({ok: true, usage: []});'
                 'toggle("code2"); type("code2", "x"); setSecondCoder(false); toggle("plan");')
        self.assertEqual(self.check(steps, f'[{self.SET_ROLES}, shown("code2"), isBound("code2"), unfolded()]'),
                         [0, '', True, ['plan']])

    def test_no_line_unfolds_while_the_recommendation_is_pending(self):
        self.assertEqual(self.check('recommend(); toggle("plan");', 'unfolded()'), [])

    def test_typing_after_folding_with_the_mouse_saves_nothing(self):
        state = f'[{self.SET_ROLES}, shown("plan"), isBound("plan")]'
        for name, fold in (('same line', 'toggle("plan");'), ('another line', 'toggle("code");')):
            with self.subTest(name):
                steps = f'toggle("plan"); focusField("plan"); {fold} keys("zzz"); blur();'
                self.assertEqual(self.check(steps, state), [0, 'opus', True])
                steps = f'toggle("plan"); focusField("plan"); keys("-2"); {fold} keys("zzz"); blur();'
                self.assertEqual(self.check(steps, f'[{self.SET_ROLES}, runner.calls.at(-1).slice(3), shown("plan")]'),
                                 [1, ['set-role', 'plan', 'claude', 'opus-2', 'high'], 'opus-2'])

    LAUNCHES = 'runner.calls.filter(call => call[3] === "launch").map(call => call.slice(3))'
    LAUNCH_PLAN: ClassVar[list] = ['launch', 'claude', '--role', 'plan']

    def test_open_saves_a_half_typed_model_before_launching(self):
        steps = 'toggle("plan"); focusField("plan"); keys("-2"); pressOpen("plan");'
        self.assertEqual(self.check(steps, '[runner.calls.at(-1).slice(3), queue]'),
                         [['set-role', 'plan', 'claude', 'opus-2', 'high'], [self.LAUNCH_PLAN]])
        steps += 'reply({ok: true, roles: {...ROLES, plan: role("claude", "opus-2", "high")}});'
        self.assertEqual(self.check(steps, f'[{self.LAUNCHES}, {self.SET_ROLES}]'), [[self.LAUNCH_PLAN], 1])

    def test_open_without_changes_launches_at_once(self):
        self.assertEqual(self.check('pressOpen("plan");', f'[{self.LAUNCHES}, {self.SET_ROLES}]'), [[self.LAUNCH_PLAN], 0])

    def test_open_does_not_launch_with_the_old_model_when_the_save_fails(self):
        state = f'[{self.LAUNCHES}, queue, error]'
        typed = 'type("plan", "mala modelo"); pressOpen("plan");'
        steps = typed + 'reply({ok: false, error: "invalid-model"}, 1);'
        self.assertEqual(self.check(steps, state), [[], [], 'invalid-model'])
        steps += 'pressOpen("plan"); reply({ok: false, error: "invalid-model"}, 1);'
        self.assertEqual(self.check(steps, state), [[], [], 'invalid-model'])
        self.assertEqual(self.check('runner.accept = false; ' + typed, state), [[], [], 'not-started'])
        steps = 'refresh(); ' + typed + 'runner.accept = false; reply(stateOf(ROLES));'
        self.assertEqual(self.check(steps, state), [[], [], 'not-started'])

    def test_a_failed_save_only_cancels_the_launch_of_its_role(self):
        steps = ('type("plan", "mala modelo"); pressOpen("plan"); pressOpen("code");'
                 'reply({ok: false, error: "invalid-model"}, 1);')
        self.assertEqual(self.check(steps, self.LAUNCHES), [['launch', 'codex', '--role', 'code']])

    def test_unfolding_scrolls_to_the_options_once_they_are_laid_out(self):
        self.assertEqual(self.check('toggle("plan");', 'revealed'), [])
        steps = 'toggle("plan"); layOut("plan");'
        self.assertEqual(self.check(steps, 'revealed'), ['plan'])
        self.assertEqual(self.check(steps + 'layOut("plan");', 'revealed'), ['plan'])
        self.assertEqual(self.check('toggle("plan"); toggle("plan"); layOut("plan");', 'revealed'), [])


class PanelLineTests(NodeCase):
    """La línea de papel y los botones: teclas mantenidas, opacidad bloqueada y resumen recortado."""

    def setUp(self):
        self.panel = (MODULE / 'AgentsPanel.qml').read_text(encoding='utf-8')

    def node(self, program):
        done = subprocess.run([NODE, '-e', program], capture_output=True, text=True, timeout=60, check=False)  # noqa: S603
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)

    def test_a_held_key_activates_only_once(self):
        handlers = re.findall(r'Keys\.on(?:Return|Enter|Space)Pressed: (.+)', self.panel)
        self.assertEqual(sorted(handlers), ['event => line.press(event)'] * 3 + ['event => pill.press(event)'] * 3)
        bodies = [block_from(self.panel, found.end() - 1) for found in re.finditer(r'function press\(event\)[^{]*\{', self.panel)]
        self.assertEqual(len(bodies), 2)
        for body in bodies:
            program = (f'let count = 0; const act = () => count++; const press = new Function("event", "pill", "line", '
                       f'{json.dumps(body)}); for (const isAutoRepeat of [false, true, true]) '
                       'press({isAutoRepeat}, {activate: act}, {toggle: act}); process.stdout.write(String(count));')
            self.assertEqual(self.node(program), 1)

    def test_a_locked_role_line_is_dimmed_like_a_pill(self):
        pill = qml_expression(self.panel, 'opacity', 'pill.enabled')
        line = qml_expression(self.panel, 'opacity', 'line.enabled')
        self.assertEqual(pill.replace('pill.', 'line.'), line)

    def test_a_long_model_is_cut_and_the_effort_stays_visible(self):
        start = self.panel.index('width: Math.min(implicitWidth')
        expression = self.panel[start + len('width: '):self.panel.index('elide:', start)]
        for implicit, expected in ((60, 60), (500, 148), (0, 0)):
            program = (f'const implicitWidth = {implicit}, x = 100, warningMark = {{x: 300}}, '
                       'summaryEffort = {implicitWidth: 48}, Theme = {spacing: 8}; '
                       f'process.stdout.write(String({expression}));')
            self.assertEqual(self.node(program), expected)
        effort = self.panel[self.panel.index('id: summaryEffort\n'):self.panel.index('id: warningMark\n')]
        self.assertIn('text: View.summaryEffort(roleRow.effective())', effort)
        self.assertNotIn('elide', effort)


if __name__ == '__main__':
    unittest.main()

