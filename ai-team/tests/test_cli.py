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


if __name__ == '__main__':
    unittest.main()
