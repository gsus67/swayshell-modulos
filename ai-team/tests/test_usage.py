"""Uso de los agentes, con un sistema simulado."""

import sys

sys.dont_write_bytecode = True

import json
import unittest

from core import usage
from core.system import TimedOut, Unavailable

from tests.fakes import FakeSystem

CODEX = {'id': 'codex', 'binary': '/bin/codex'}


def answer(identifier, **body):
    return json.dumps({'id': identifier, **body})


def rate_limits(**rows):
    return answer(2, result={'rateLimits': rows})


class CodexTests(unittest.TestCase):
    def ask(self, *replies):
        self.system = FakeSystem()
        self.system.replies = list(replies)
        return usage.usage_of(self.system, CODEX)

    def test_the_conversation_and_its_limits(self):
        row = self.ask('no es json', answer(1, result={}), answer(9, result={}),
                       rate_limits(primary={'usedPercent': 41.4, 'windowDurationMins': 300}))
        self.assertEqual(row, {'id': 'codex', 'state': 'ok', 'limits': [{'label': '5h', 'used': 41, 'resetMinutes': None}]})
        argv, talk = self.system.dialogues[0]
        self.assertEqual(argv, ['/bin/codex', 'app-server', '--stdio'])
        sent = [json.loads(line) for line in talk.sent]
        self.assertEqual([message['method'] for message in sent], ['initialize', 'initialized', 'account/rateLimits/read'])
        self.assertEqual(sent[0]['params']['clientInfo']['name'], 'cliente-simulado')

    def test_each_way_of_failing(self):
        ok = answer(1, result={})
        cases = {'usage-failed': [(answer(1, error={}),), (ok, answer(2)), (ok, rate_limits()),
                                  (ok, answer(2, result=[])), (Unavailable('fin'),), ()],
                 'usage-timeout': [(TimedOut('plazo'),), (ok, TimedOut('plazo'))]}
        for state, replies in cases.items():
            for index, sequence in enumerate(replies):
                with self.subTest(state=state, case=index):
                    self.assertEqual(self.ask(*sequence), {'id': 'codex', 'state': state, 'limits': []})


class OtherAgentTests(unittest.TestCase):
    def test_the_table_of_the_third_agent(self):
        system = FakeSystem()
        system.outputs[('/bin/agy', 'usage')] = 'Gemini Models\t5h\t80%\t\nOtro\t5h\t1%\t\n'
        row = usage.usage_of(system, {'id': 'antigravity', 'binary': '/bin/agy'})
        self.assertEqual(row['limits'], [{'label': '5h', 'used': 20, 'resetMinutes': None, 'group': 'Gemini Models'}])
        self.assertEqual((row['state'], system.captured[0][1]), ('ok', usage.USAGE_SECONDS))

    def test_agents_whose_usage_is_not_read(self):
        system = FakeSystem()
        for agent, state in (('claude', 'needs-credentials'), ('pi', 'unsupported')):
            with self.subTest(agent=agent):
                self.assertEqual(usage.usage_of(system, {'id': agent, 'binary': '/x'}),
                                 {'id': agent, 'state': state, 'limits': []})
        self.assertEqual((system.captured, system.dialogues), ([], []))

    def test_one_failure_does_not_affect_the_others(self):
        system = FakeSystem({'claude': '/bin/claude', 'codex': '/bin/codex', 'agy': '/bin/agy'})
        system.replies = [Unavailable('fin')]
        system.outputs[('/bin/agy', 'usage')] = 'Gemini Models\tWeekly\t90\t\n'
        rows = {row['id']: row['state'] for row in usage.usage(system)['usage']}
        self.assertEqual(rows, {'claude': 'needs-credentials', 'codex': 'usage-failed', 'antigravity': 'ok'})


if __name__ == '__main__':
    unittest.main()
