"""Catálogo de agentes, versión y argumentos, con un sistema simulado."""

import sys

sys.dont_write_bytecode = True

import unittest

from core import agents

from tests.fakes import FakeSystem


class InspectTests(unittest.TestCase):
    def test_an_installed_agent_reports_a_clean_first_line(self):
        system = FakeSystem({'claude': '/bin/claude'})
        system.outputs[('/bin/claude', '--version')] = '2.5.0 \x1b[31mok\x1b[0m\x07\nmás\n'
        row = agents.inspect(system, 'claude')
        self.assertEqual(row, {'id': 'claude', 'name': 'Claude', 'installed': True, 'binary': '/bin/claude',
                               'version': '2.5.0 ok', 'efforts': ['low', 'medium', 'high', 'xhigh', 'max'],
                               'effortInModel': False})
        self.assertEqual(system.captured, [(['/bin/claude', '--version'], agents.VERSION_SECONDS)])

    def test_a_missing_agent_runs_nothing(self):
        system = FakeSystem()
        row = agents.inspect(system, 'antigravity')
        self.assertEqual((row['installed'], row['binary'], row['version'], row['effortInModel']), (False, '', '', True))
        self.assertEqual(system.captured, [])


class ArgumentTests(unittest.TestCase):
    def arguments(self, agent, model, effort='high'):
        return agents.agent_arguments(agent, {'agent': agent, 'model': model, 'effort': effort})

    def test_each_agent_with_and_without_model(self):
        cases = {
            ('claude', ''): ['--effort', 'high'],
            ('claude', 'opus'): ['--model', 'opus', '--effort', 'high'],
            ('codex', ''): ['-c', 'model_reasoning_effort="high"'],
            ('codex', 'gpt-6'): ['-m', 'gpt-6', '-c', 'model_reasoning_effort="high"'],
            ('pi', ''): ['--thinking', 'high'],
            ('pi', 'm'): ['--model', 'm', '--thinking', 'high'],
            ('antigravity', ''): [],
            ('antigravity', 'gemini'): ['--model', 'gemini-high'],
        }
        for (agent, model), expected in cases.items():
            with self.subTest(agent=agent, model=model):
                self.assertEqual(self.arguments(agent, model), expected)


if __name__ == '__main__':
    unittest.main()
