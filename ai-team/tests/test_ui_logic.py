"""Lógica común de la interfaz (Reply.js, Text.js y View.js de core/ui) ejecutada con node."""

import sys

sys.dont_write_bytecode = True

import json
import unittest
from typing import ClassVar

from core import team

from tests.node import ROOT, STATUS, NodeCase, run


class ReplyTests(NodeCase):
    def interpret(self, command, code, data):
        return run('Reply.js', 'interpret', command, code, data if isinstance(data, str) else json.dumps(data))

    def test_status_fills_the_panel_state(self):
        outcome = self.interpret('status', 0, STATUS)
        self.assertEqual(outcome, {'agents': [{'id': 'claude'}], 'roles': {'plan': {}}, 'terminal': True,
                                   'terminalName': '', 'configInvalid': False, 'loaded': True, 'warnings': []})
        self.assertFalse(self.interpret('status', 0, {**STATUS, 'terminal': 'yes', 'configInvalid': 1})['terminal'])

    def test_status_delivers_the_terminal_name(self):
        self.assertEqual(self.interpret('status', 0, {**STATUS, 'terminalName': 'kitty'})['terminalName'], 'kitty')
        self.assertEqual(self.interpret('status', 0, {**STATUS, 'terminalName': 5})['terminalName'], '')

    def test_usage_is_indexed_by_agent(self):
        rows = [{'id': 'codex', 'state': 'ok', 'limits': []}, {'id': 'claude', 'state': 'needs-credentials', 'limits': []}, 7, {}]
        outcome = self.interpret('usage', 0, {'ok': True, 'usage': rows})
        self.assertEqual(sorted(outcome['usage']), ['claude', 'codex'])

    def test_set_role_and_launch_report_a_notice(self):
        self.assertEqual(self.interpret('set-role', 0, {'ok': True, 'roles': {'plan': {}}}),
                         {'roles': {'plan': {}}, 'warnings': [], 'notice': 'saved', 'configInvalid': False})
        self.assertEqual(self.interpret('launch', 0, {'ok': True, 'launched': 'claude'}), {'notice': 'opened'})

    def test_the_team_commands_deliver_roles_and_warnings(self):
        row = {'role': 'review', 'code': 'same-model', 'other': 'code'}
        body = {'ok': True, 'roles': {'plan': {}}, 'warnings': [row, 7]}
        for command, notice in (('set-role', 'saved'), ('second-coder', 'saved'), ('recommend', 'recommended')):
            with self.subTest(command=command):
                rewritten = {} if command == 'second-coder' else {'configInvalid': False}
                self.assertEqual(self.interpret(command, 0, body),
                                 {'roles': {'plan': {}}, 'warnings': [row], 'notice': notice, **rewritten})
                self.assertEqual(self.interpret(command, 0, {'ok': True}), {'error': 'unreadable'})

    def test_the_readme_compares_the_family_warning_with_the_role_the_panel_names(self):
        roles = {'plan': {'agent': 'claude', 'model': 'opus'}, 'code': {'agent': 'codex', 'model': 'x'},
                 'review': {'agent': 'claude', 'model': 'sonnet'}}
        [warning] = team.warnings(roles, ('claude', 'codex'))
        label = run('Text.js', 'code', 'es', 'role_', warning['other'])
        self.assertIn(f'misma familia que {label}', (ROOT / 'README.md').read_text(encoding='utf-8'))

    def test_a_command_is_pending_while_it_runs_or_waits(self):
        def pending(busy, current, queue):
            return run('Reply.js', 'pending', 'recommend', busy, current, queue)

        self.assertTrue(pending(True, ['recommend'], []))
        self.assertFalse(pending(False, ['recommend'], []))
        self.assertTrue(pending(True, ['status'], [['recommend']]))
        self.assertFalse(pending(True, ['usage'], [['set-role']]))

    def test_backend_error_codes_pass_through(self):
        self.assertEqual(self.interpret('set-role', 1, {'ok': False, 'error': 'invalid-model'}), {'error': 'invalid-model'})
        self.assertEqual(self.interpret('launch', 1, {'ok': False}), {'error': 'unreadable'})
        self.assertEqual(self.interpret('launch', 1, {'ok': False, 'error': 5}), {'error': 'unreadable'})

    def test_cancelled_is_not_called_a_timeout(self):
        # El ejecutor da -1 tanto por plazo como por pasarse del límite de salida y entrega los datos vacíos.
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
        loading = lambda busy, current, queue: run('Reply.js', 'usageLoading', busy, current, queue)
        self.assertTrue(loading(True, ['usage'], []))
        self.assertFalse(loading(False, ['usage'], []))  # ya terminó: current solo recuerda la última
        self.assertTrue(loading(True, ['status'], [['set-role'], ['usage']]))
        self.assertFalse(loading(True, ['status'], [['set-role']]))
        self.assertFalse(loading(False, [], []))


class ViewTests(NodeCase):
    ROLE: ClassVar[dict] = {'agent': 'claude', 'model': 'opus', 'effort': 'high'}
    AGENTS: ClassVar[list] = [{'id': 'claude', 'installed': True, 'efforts': ['low', 'high'], 'effortInModel': False},
              {'id': 'codex', 'installed': True, 'efforts': ['low', 'medium'], 'effortInModel': False},
              {'id': 'agy', 'installed': False, 'efforts': ['minimal'], 'effortInModel': True},
              {'id': 'pi', 'installed': True, 'efforts': []}]

    def view(self, function, *args):
        return run('View.js', function, *args)

    def test_the_banner_has_an_order_of_importance(self):
        banner = lambda *args: self.view('banner', *args)
        self.assertEqual(banner('es', '', '', True, False), {'visible': False, 'isError': False, 'text': ''})
        self.assertEqual(banner('es', 'invalid-model', 'saved', False, True),
                         {'visible': True, 'isError': True, 'text': 'Modelo no válido: usa letras, números y . _ : / -'})
        self.assertEqual(banner('en', '', 'saved', False, True), {'visible': True, 'isError': False, 'text': 'Saved.'})
        self.assertEqual(banner('en', '', '', False, True, 'kitty')['text'],
                         'kitty is missing: install it to open agents.')
        self.assertEqual(banner('en', '', '', True, True)['text'], 'The saved roles were not valid; defaults are shown.')
        self.assertEqual(banner('es', 'not-started', '', True, False)['text'], 'No se pudo iniciar la operación; inténtalo de nuevo.')

    def test_the_banner_shows_the_received_terminal_name(self):
        text = lambda *args: self.view('banner', *args)['text']
        self.assertEqual(text('es', '', '', False, False, 'otra'), 'Falta otra: instálalo para abrir agentes.')
        self.assertEqual(text('es', 'no-terminal', '', True, False, 'kitty'), 'Falta kitty para abrir la terminal.')
        self.assertEqual(text('en', 'no-terminal', '', True, False, 'kitty'),
                         'kitty is missing, so the terminal cannot be opened.')

    def test_the_usage_line(self):
        line = lambda language, usage, loading: self.view('usageLine', language, usage, 'codex', loading)
        self.assertEqual(line('es', {}, True), 'Leyendo uso…')
        self.assertEqual(line('es', {}, False), '')
        self.assertEqual(line('en', {'codex': {'state': 'usage-failed', 'limits': []}}, False), 'Usage could not be read.')
        rows = [{'label': '5h', 'used': 41, 'resetMinutes': None}]
        self.assertEqual(line('es', {'codex': {'state': 'ok', 'limits': rows}}, True), '5 h: 41 % usado')

    def test_the_kept_effort_is_the_nearest_the_new_agent_accepts(self):
        kept = lambda agent, effort: self.view('keptEffort', self.AGENTS, agent, effort)
        self.assertEqual(kept('codex', 'low'), 'low')
        self.assertEqual(kept('claude', 'medium'), 'high')  # no lo admite: high si lo hay
        self.assertEqual(kept('agy', 'high'), 'minimal')  # si no, el primero
        self.assertEqual(kept('pi', 'high'), 'high')  # sin lista, el que había
        self.assertEqual(kept('nadie', 'low'), 'low')

    def test_which_agents_can_be_opened(self):
        can = lambda agent, terminal: self.view('canOpen', self.AGENTS, agent, terminal)
        self.assertTrue(can('claude', True))
        self.assertFalse(can('claude', False))
        self.assertFalse(can('agy', True))
        self.assertFalse(can('nadie', True))

    def test_the_effort_note_only_shows_for_agents_that_need_a_model(self):
        note = lambda agent, model: self.view('needsModelNote', self.AGENTS, {'agent': agent, 'model': model})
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
        choice = lambda agent, typed: self.view('agentChoice', self.AGENTS, self.ROLE, 'plan', agent, typed)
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
        choice = lambda agent: self.view('agentChoice', self.AGENTS, self.ROLE, 'plan', agent, 'tecleado')
        changes = lambda agent: self.view('changesAgent', self.ROLE, choice(agent))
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

    def test_each_role_shows_its_own_warnings(self):
        rows = [{'role': 'review', 'code': 'same-model', 'other': 'code'},
                {'role': 'review', 'code': 'same-family', 'other': 'plan'}]
        self.assertEqual(self.view('roleWarnings', 'es', rows[:1], 'review'),
                         'Programar usa el mismo modelo: la revisión no es independiente.')
        self.assertEqual(len(self.view('roleWarnings', 'en', rows, 'review').split('\n')), 2)
        self.assertEqual(self.view('roleWarnings', 'es', rows, 'plan'), '')

    def test_the_second_coder_shows_only_when_it_is_on(self):
        self.assertFalse(self.view('isActive', {}, 'code2'))
        self.assertTrue(self.view('isActive', {'code2': {}}, 'code2'))
        self.assertTrue(self.view('isActive', {}, 'plan'))

    def test_a_role_that_is_gone_saves_nothing(self):
        gone = self.view('roleOf', {}, 'code2')
        self.assertIsNone(self.view('modelEdit', gone, 'code2', 'x'))

    def test_typing_after_sending_the_save_keeps_the_new_text(self):
        self.assertFalse(self.view('followsSaved', 'plan', 'plan', 4, 3))  # se tecleó tras enviar: lo guardado es lo anterior

    def test_only_one_role_is_unfolded_at_a_time(self):
        self.assertEqual(self.view('toggledRole', '', 'plan'), 'plan')
        self.assertEqual(self.view('toggledRole', 'plan', 'code'), 'code')
        self.assertEqual(self.view('toggledRole', 'plan', 'plan'), '')

    def test_the_folded_line_sums_up_agent_model_and_effort(self):
        named = [{'id': 'claude', 'name': 'Claude Code'}]
        self.assertEqual(self.view('roleSummary', 'es', named, self.ROLE), 'Claude Code · opus · high')
        empty = {**self.ROLE, 'model': ''}
        self.assertEqual(self.view('roleSummary', 'es', named, empty), 'Claude Code · por defecto · high')
        self.assertEqual(self.view('roleSummary', 'en', [], empty), 'claude · default · high')  # sin la lista, el id
        self.assertEqual(self.view('roleSummary', 'es', named, {'agent': '', 'model': '', 'effort': ''}), '')

    def test_the_line_is_marked_by_a_warning_or_a_missing_model(self):
        warnings = [{'role': 'review', 'code': 'same-model', 'other': 'code'}]
        self.assertTrue(self.view('roleMarked', self.AGENTS, warnings, self.ROLE, 'review'))
        self.assertFalse(self.view('roleMarked', self.AGENTS, warnings, self.ROLE, 'plan'))
        needs = [{'id': 'agy', 'effortInModel': True}]
        self.assertTrue(self.view('roleMarked', needs, [], {'agent': 'agy', 'model': '', 'effort': 'low'}, 'plan'))
        self.assertFalse(self.view('roleMarked', needs, [], {'agent': 'agy', 'model': 'x', 'effort': 'low'}, 'plan'))

    def test_the_line_and_the_field_name_their_role(self):
        self.assertEqual(self.view('roleAccessibleName', 'es', 'plan', 'a · b · c', False), 'Planificar, a · b · c')
        self.assertEqual(self.view('roleAccessibleName', 'en', 'review', 'x', True), 'Review, x, has warnings')
        self.assertEqual(self.view('modelLabel', 'es', 'code2'), 'Modelo para Segundo programador')
        self.assertEqual(self.view('modelLabel', 'en', 'simple'), 'Model for Simple tasks')

    def test_the_second_coder_switch_shows_it_is_on_without_colour(self):
        self.assertEqual(self.view('secondCoderLabel', 'es', False), 'Segundo programador')
        self.assertEqual(self.view('secondCoderLabel', 'es', True), '✓ Segundo programador')
        self.assertEqual(self.view('secondCoderLabel', 'en', True), '✓ Second coder')

    def test_the_view_scrolls_just_enough_to_show_what_is_focused(self):
        reveal = lambda y, top, height, content=500: self.view('revealedY', y, 100, content, top, height)
        self.assertEqual(reveal(0, 20, 30), 0)  # ya se ve: no se mueve
        self.assertEqual(reveal(0, 200, 30), 130)  # por debajo: sube lo justo
        self.assertEqual(reveal(300, 200, 30), 200)  # por encima: hasta su borde superior
        self.assertEqual(reveal(0, 200, 150), 200)  # más alto que la vista: manda su comienzo
        self.assertEqual(reveal(0, 490, 30), 400)  # nunca más allá del final
        self.assertEqual(reveal(0, 0, 30, content=50), 0)  # todo cabe


class TextLogicTests(NodeCase):
    def test_the_model_placeholder_ends_with_an_ellipsis(self):
        for language in ('es', 'en'):
            self.assertTrue(run('Text.js', 't', language, 'model', None).endswith('…'), language)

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

    def test_ungrouped_limits_share_a_line(self):
        rows = [{'label': '5h', 'used': 41, 'resetMinutes': None}, {'label': '7d', 'used': 7, 'resetMinutes': 2880}]
        self.assertEqual(run('Text.js', 'usageText', 'es', rows), '5 h: 41 % usado · 7 d: 7 % usado (reinicia en 2 d 0 h)')


if __name__ == '__main__':
    unittest.main()
