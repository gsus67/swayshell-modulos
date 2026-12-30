"""El contrato de sistema no admite adaptadores a medias."""

import sys

sys.dont_write_bytecode = True

import unittest

from core.system import Dialogue, Missing, System, SystemFailure, TimedOut, Unavailable, Untrusted

from tests.fakes import FakeSystem


class ContractTests(unittest.TestCase):
    def test_an_incomplete_system_cannot_be_created(self):
        for missing in sorted(System.__abstractmethods__):
            members = {name: getattr(FakeSystem, name) for name in System.__abstractmethods__ - {missing}}
            with self.subTest(missing=missing), self.assertRaises(TypeError):
                type('Incompleto', (System,), members)()

    def test_the_contract_is_exactly_this(self):
        self.assertEqual(System.__abstractmethods__, {
            'client_name', 'terminal_name', 'folders', 'find', 'read_private', 'write_private', 'capture', 'dialogue',
            'terminal_ready', 'open_terminal'})
        self.assertEqual(Dialogue.__abstractmethods__, {'send', 'receive'})

    def test_the_failures_share_a_base(self):
        for failure in (Missing, Untrusted, TimedOut, Unavailable):
            self.assertTrue(issubclass(failure, SystemFailure))

    def test_the_fake_system_is_complete(self):
        self.assertIsInstance(FakeSystem(), System)


if __name__ == '__main__':
    unittest.main()
