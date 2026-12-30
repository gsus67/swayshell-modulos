"""Papeles guardados, con un sistema simulado."""

import sys

sys.dont_write_bytecode = True

import json
import unittest

from core import roles
from core.errors import Failure

from tests.fakes import FakeSystem

CODE2 = {'agent': 'codex', 'model': 'gpt-6-luna', 'effort': 'high'}
PLAN = {'agent': 'codex', 'model': 'x', 'effort': 'low'}


def stored(entries, **extra):
    return json.dumps({'schema': 1, 'roles': entries, **extra}).encode()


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

    def test_the_second_coder_is_read_only_when_it_is_on(self):
        for extra in ({}, {'secondCoder': False}):
            with self.subTest(extra=extra):
                self.system.files[self.path] = stored({'plan': PLAN, 'code2': CODE2}, **extra)
                loaded, invalid = roles.load(self.system)
                self.assertEqual((list(loaded), invalid), (['plan', 'code', 'review', 'simple'], False))
        self.system.files[self.path] = stored({'plan': PLAN, 'code2': CODE2}, secondCoder=True)
        self.assertEqual(roles.load(self.system)[0]['code2'], CODE2)

    def test_a_flag_that_is_not_a_boolean_is_off_and_reported(self):
        for flag in (1, 'true', None):
            with self.subTest(flag=flag):
                self.system.files[self.path] = stored({'plan': PLAN, 'code2': CODE2}, secondCoder=flag)
                loaded, invalid = roles.load(self.system)
                self.assertEqual(('code2' in loaded, loaded['plan'], invalid), (False, PLAN, True))

    def test_a_broken_second_coder_keeps_the_other_roles(self):
        for broken in (None, [], {**CODE2, 'effort': 'max'}):
            with self.subTest(broken=broken):
                self.system.files[self.path] = stored({'plan': PLAN, 'code2': broken}, secondCoder=True)
                loaded, invalid = roles.load(self.system)
                self.assertEqual((loaded['plan'], loaded['code2'], invalid), (PLAN, roles.DEFAULT_SECOND, True))

    def test_the_second_coder_cannot_be_set_while_it_is_off(self):
        with self.assertRaisesRegex(Failure, '^invalid-role$'):
            roles.set_role(self.system, 'code2', 'codex', '', 'high')
        self.assertEqual(self.system.files, {})

    def test_saving_another_role_keeps_the_second_coder(self):
        roles.set_second_coder(self.system, True, CODE2)
        self.assertEqual(roles.set_role(self.system, 'plan', 'codex', 'x', 'low')['roles']['code2'], CODE2)

    def test_turning_it_on_twice_keeps_what_was_chosen(self):
        roles.set_second_coder(self.system, True, CODE2)
        self.assertEqual(roles.set_second_coder(self.system, True, roles.DEFAULT_SECOND)['code2'], CODE2)

    def test_turning_it_off_hides_it_and_writes_only_if_needed(self):
        self.assertNotIn('code2', roles.set_second_coder(self.system, False, CODE2))
        self.assertEqual(self.system.files, {})
        roles.set_second_coder(self.system, True, CODE2)
        self.assertNotIn('code2', roles.set_second_coder(self.system, False, CODE2))
        self.assertNotIn('code2', roles.load(self.system)[0])

    def test_turning_it_off_and_on_recovers_what_was_chosen(self):
        roles.set_second_coder(self.system, True, roles.DEFAULT_SECOND)
        roles.set_role(self.system, 'code2', 'codex', 'gpt-6-luna', 'high')
        roles.set_second_coder(self.system, False, roles.DEFAULT_SECOND)
        self.assertEqual(roles.set_second_coder(self.system, True, roles.DEFAULT_SECOND)['code2'], CODE2)

    def test_saving_a_role_while_it_is_off_keeps_what_was_chosen(self):
        roles.set_second_coder(self.system, True, CODE2)
        roles.set_second_coder(self.system, False, CODE2)
        self.assertNotIn('code2', roles.set_role(self.system, 'plan', 'codex', 'x', 'low')['roles'])
        self.assertEqual(roles.set_second_coder(self.system, True, roles.DEFAULT_SECOND)['code2'], CODE2)

    def test_a_failed_write_of_the_second_coder_is_reported(self):
        self.system.broken = True
        with self.assertRaisesRegex(Failure, '^write-failed$'):
            roles.set_second_coder(self.system, True, CODE2)


if __name__ == '__main__':
    unittest.main()
