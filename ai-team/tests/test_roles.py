"""Papeles guardados, con un sistema simulado."""

import sys

sys.dont_write_bytecode = True

import json
import unittest

from core import roles
from core.errors import Failure

from tests.fakes import FakeSystem


def stored(entries):
    return json.dumps({'schema': 1, 'roles': entries}).encode()


class RolesTests(unittest.TestCase):
    def setUp(self):
        self.system = FakeSystem()
        self.path = roles.path(self.system)

    def test_the_file_is_in_the_config_folder_of_the_module(self):
        self.assertEqual(self.path, self.system.folders().config / 'roles.json')

    def test_a_missing_file_gives_the_defaults_without_complaint(self):
        self.assertEqual(roles.load(self.system), (roles.defaults(), False))

    def test_an_untrusted_or_broken_file_gives_the_defaults_and_says_so(self):
        self.system.untrusted.add(self.path)
        self.assertEqual(roles.load(self.system), (roles.defaults(), True))
        self.system.untrusted.clear()
        for content in (b'{', b'[]', b'{"roles": 5}', b'[' * 20000, b'\xff', b'x' * (roles.MAX_FILE + 1)):
            with self.subTest(content=content[:10]):
                self.system.files[self.path] = content
                self.assertEqual(roles.load(self.system), (roles.defaults(), True))

    def test_a_bad_entry_does_not_discard_the_good_ones(self):
        good = {'agent': 'codex', 'model': '', 'effort': 'high'}
        self.system.files[self.path] = stored({'plan': {'agent': ['x'], 'model': '', 'effort': 'high'}, 'code': good})
        loaded, invalid = roles.load(self.system)
        self.assertTrue(invalid)
        self.assertEqual(loaded['plan'], roles.defaults()['plan'])
        self.assertEqual(loaded['code'], good)

    def test_set_role_saves_and_reloads(self):
        saved = roles.set_role(self.system, 'code', 'codex', 'gpt-6', 'high')
        self.assertEqual(saved['roles']['code'], {'agent': 'codex', 'model': 'gpt-6', 'effort': 'high'})
        self.assertTrue(self.system.files[self.path].endswith(b'\n'))
        self.assertEqual(json.loads(self.system.files[self.path]), {'schema': 1, 'roles': saved['roles']})
        self.assertEqual(roles.load(self.system), (saved['roles'], False))

    def test_refused_values_write_nothing(self):
        cases = ((('otro', 'codex', '', 'high'), 'invalid-role'), (('code', 'otro', '', 'high'), 'invalid-agent'),
                 (('code', 'codex', '-x', 'high'), 'invalid-model'), (('code', 'codex', '', 'max'), 'invalid-effort'),
                 (('code', ['codex'], '', 'high'), 'invalid-agent'))
        for values, code in cases:
            with self.subTest(values=values), self.assertRaisesRegex(Failure, f'^{code}$'):
                roles.set_role(self.system, *values)
        self.assertEqual(self.system.files, {})

    def test_a_failed_write_is_reported(self):
        self.system.broken = True
        with self.assertRaisesRegex(Failure, '^write-failed$'):
            roles.set_role(self.system, 'code', 'codex', '', 'high')


if __name__ == '__main__':
    unittest.main()
