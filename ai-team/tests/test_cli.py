"""La línea de órdenes del núcleo, con un sistema simulado."""

import sys

sys.dont_write_bytecode = True

import contextlib
import io
import json
import unittest
from unittest import mock

from core import cli

from tests.fakes import FakeSystem


class CliTests(unittest.TestCase):
    def setUp(self):
        self.system = FakeSystem({'claude': '/bin/claude', 'codex': '/bin/codex'})

    def run_main(self, *args):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = cli.main(self.system, list(args))
        lines = output.getvalue().splitlines()
        self.assertEqual(len(lines), 1)
        return code, json.loads(lines[0])

    def test_status_includes_the_terminal_and_its_name(self):
        code, result = self.run_main('status')
        self.assertEqual((code, result['ok']), (0, True))
        self.assertEqual((result['terminal'], result['terminalName']), (True, 'terminal-simulada'))
        self.assertEqual([row['id'] for row in result['agents']], ['claude', 'codex', 'pi', 'antigravity'])
        self.system.terminal = False
        self.assertFalse(self.run_main('status')[1]['terminal'])

    def test_even_an_unexpected_error_gives_one_line(self):
        with mock.patch.object(self.system, 'find', side_effect=RuntimeError('x')):
            self.assertEqual(self.run_main('status'), (1, {'ok': False, 'error': 'internal'}))

    def test_a_model_that_looks_like_an_option_is_refused_as_a_model(self):
        for model in ('-x', '--'):
            with self.subTest(model=model):
                self.assertEqual(self.run_main('set-role', 'plan', 'claude', model, 'high'),
                                 (1, {'ok': False, 'error': 'invalid-model'}))

    def test_launch_opens_the_agent_at_home(self):
        self.assertEqual(self.run_main('launch', 'claude', '--role', 'plan'), (0, {'ok': True, 'launched': 'claude'}))
        self.assertEqual(self.system.opened, [(['/bin/claude', '--effort', 'xhigh'], self.system.folders().home)])

    def test_launch_refusals_come_in_order(self):
        self.system.terminal = False
        cases = ((('otro', '--role', 'otro'), 'invalid-agent'), (('pi', '--role', 'otro'), 'invalid-role'),
                 (('pi', '--role', 'code'), 'not-installed'), (('codex', '--role', 'code'), 'no-terminal'))
        for args, error in cases:
            with self.subTest(args=args):
                self.assertEqual(self.run_main('launch', *args), (1, {'ok': False, 'error': error}))
        self.system.terminal = True
        self.assertEqual(self.run_main('launch', 'codex', '--role', 'code')[1]['error'], 'role-other-agent')
        self.assertEqual(self.system.opened, [])

    def test_a_terminal_that_fails_to_open_is_reported(self):
        self.system.opens = False
        self.assertEqual(self.run_main('launch', 'claude'), (1, {'ok': False, 'error': 'launch-failed'}))

    def codex_answers(self, result):
        self.system.replies = [json.dumps({'id': 1, 'result': {}}), json.dumps({'id': 2, 'result': result})]

    def test_status_warns_without_starting_anything(self):
        rows = self.run_main('status')[1]['warnings']
        self.assertEqual([row['code'] for row in rows], ['same-model', 'same-family'])  # todo Claude, por defecto
        self.assertEqual(self.system.dialogues, [])

    def test_recommend_reads_the_catalogue_and_saves(self):
        self.codex_answers({'data': [{'id': 'gpt-6.1-sol'}, {'id': 'gpt-6-luna'}]})
        code, result = self.run_main('recommend')
        self.assertEqual((code, result['roles']['review']['model'], result['warnings']), (0, 'gpt-6.1-sol', []))
        argv, talk = self.system.dialogues[0]
        self.assertEqual(argv, ['/bin/codex', 'app-server', '--stdio'])
        self.assertEqual(json.loads(talk.sent[-1])['method'], 'model/list')
        self.assertEqual(self.run_main('status')[1]['roles'], result['roles'])
        self.assertNotIn('code2', result['roles'])

    def test_recommend_works_when_codex_does_not_answer(self):
        code, result = self.run_main('recommend')
        self.assertEqual((code, result['roles']['review']),
                         (0, {'agent': 'codex', 'model': '', 'effort': 'high'}))

    def test_recommend_without_codex_starts_nothing(self):
        self.system.programs = {'claude': '/bin/claude'}
        self.assertEqual(self.run_main('recommend')[0], 0)
        self.assertEqual(self.system.dialogues, [])

    def test_recommend_refuses_without_claude_or_codex(self):
        self.system.programs = {'pi': '/bin/pi'}
        self.assertEqual(self.run_main('recommend'), (1, {'ok': False, 'error': 'nothing-to-recommend'}))
        self.assertEqual(self.system.files, {})

    def test_recommend_replaces_the_second_coder_only_when_it_is_on(self):
        self.run_main('second-coder', 'on')
        self.run_main('set-role', 'code2', 'codex', 'x', 'low')
        self.assertEqual(self.run_main('recommend')[1]['roles']['code2'],
                         {'agent': 'claude', 'model': 'sonnet', 'effort': 'high'})
        self.run_main('set-role', 'code2', 'codex', 'x', 'low')
        self.run_main('second-coder', 'off')
        self.assertNotIn('code2', self.run_main('recommend')[1]['roles'])
        self.assertEqual(self.run_main('second-coder', 'on')[1]['roles']['code2'],
                         {'agent': 'codex', 'model': 'x', 'effort': 'low'})

    def test_the_second_coder_is_turned_on_opened_and_turned_off(self):
        self.assertEqual(self.run_main('launch', 'claude', '--role', 'code2')[1]['error'], 'invalid-role')
        result = self.run_main('second-coder', 'on')[1]
        self.assertEqual(result['roles']['code2'], {'agent': 'claude', 'model': 'sonnet', 'effort': 'high'})
        self.assertEqual(self.system.dialogues, [])
        self.assertEqual(self.run_main('launch', 'claude', '--role', 'code2')[0], 0)
        self.assertNotIn('code2', self.run_main('second-coder', 'off')[1]['roles'])

    def test_set_role_answers_with_the_warnings(self):
        result = self.run_main('set-role', 'review', 'codex', 'x', 'high')[1]
        self.assertEqual(result['warnings'], [])


if __name__ == '__main__':
    unittest.main()
