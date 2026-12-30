"""Avisos de independencia y reparto recomendado de los papeles."""

import sys

sys.dont_write_bytecode = True

import unittest

from core import roles, team
from core.agents import TEAM_ROLES


def role(agent, model='', effort='high'):
    return {'agent': agent, 'model': model, 'effort': effort}


TEAM = {'plan': role('claude', 'opus'), 'code': role('claude', 'opus'),
        'review': role('codex', 'gpt-6.1-sol'), 'simple': role('codex', 'gpt-6-luna')}
BOTH = ('claude', 'codex')


def row(name, *efforts):
    return {'id': name, 'supportedReasoningEfforts': [{'reasoningEffort': effort} for effort in efforts]}


CATALOG = {'data': [row('gpt-6-sol', 'high'), row('gpt-6.1-sol', 'medium', 'high', 'xhigh'),
                    row('gpt-6-luna', 'medium', 'high'), row('gpt-6-astra', 'high')]}


class WarningTests(unittest.TestCase):
    def found(self, installed=BOTH, **changes):
        rows = team.warnings({**TEAM, **changes}, installed)
        return [(row['role'], row['code'], row['other']) for row in rows]

    def test_an_independent_team_has_no_warnings(self):
        self.assertEqual(self.found(), [])

    def test_reviewing_with_the_model_that_writes(self):
        self.assertEqual(self.found(review=role('claude', 'opus', 'low')),  # otro esfuerzo no es otro modelo
                         [('review', 'same-model', 'code'), ('review', 'same-family', 'plan')])

    def test_two_empty_models_of_one_agent_are_the_same(self):
        self.assertIn(('review', 'same-model', 'code'), self.found(code=role('claude'), review=role('claude')))

    def test_a_model_that_cannot_be_told_apart_is_a_maybe(self):
        for other in ('', 'claude-opus-5-6', 'Opus'):
            with self.subTest(other=other):
                self.assertIn(('review', 'maybe-same-model', 'code'), self.found(review=role('claude', other)))

    def test_the_second_coder_counts_as_a_writer(self):
        self.assertEqual(self.found(code2=role('codex', 'gpt-6.1-sol')), [('review', 'same-model', 'code2')])

    def test_sharing_the_family_only_matters_when_there_is_another(self):
        review = role('claude', 'sonnet')
        self.assertEqual(self.found(review=review), [('review', 'same-family', 'plan')])
        self.assertEqual(self.found(review=review, installed=('claude',)), [])
        self.assertEqual(self.found(review=review, installed=('claude', 'pi')), [])  # Pi puede ser de pago


class RecommendTests(unittest.TestCase):
    def test_the_newest_of_each_family_by_version(self):
        self.assertEqual(team.codex_models(CATALOG)['sol']['model'], 'gpt-6.1-sol')
        newer = {'data': [row('gpt-6.9-sol'), row('gpt-6.10-sol')]}
        self.assertEqual(team.codex_models(newer)['sol']['model'], 'gpt-6.10-sol')

    def test_an_unexpected_catalogue_gives_nothing(self):
        for reply in (None, [], {}, {'data': 5}, {'data': [7, {}, {'id': 5}, {'id': 'gpt-6-sol; x'}]},
                      {'data': [{'id': 'gpt-' + '9' * 5000 + '-sol'}]}):
            with self.subTest(reply=str(reply)[:40]):
                self.assertEqual(team.codex_models(reply), {})

    def test_efforts_with_another_shape_are_ignored(self):
        reply = {'data': [{'id': 'gpt-6-sol', 'supportedReasoningEfforts': 'high'}]}
        self.assertEqual(team.codex_models(reply), {'sol': {'model': 'gpt-6-sol', 'efforts': []}})

    def test_claude_and_codex(self):
        self.assertEqual(team.recommend(BOTH, team.codex_models(CATALOG)), {
            'plan': role('claude', 'opus', 'xhigh'), 'code': role('claude', 'opus'),
            'code2': role('claude', 'sonnet'), 'review': role('codex', 'gpt-6.1-sol'),
            'simple': role('codex', 'gpt-6-luna', 'medium')})

    def test_only_claude(self):
        self.assertEqual(team.recommend(('claude',), {}), {
            'plan': role('claude', 'opus', 'xhigh'), 'code': role('claude', 'opus'),
            'code2': role('claude'), 'review': role('claude', 'sonnet'),
            'simple': role('claude', 'haiku', 'medium')})

    def test_only_codex(self):
        self.assertEqual(team.recommend(('codex',), team.codex_models(CATALOG)), {
            'plan': role('codex', 'gpt-6.1-sol', 'xhigh'), 'code': role('codex', 'gpt-6.1-sol'),
            'code2': role('codex'), 'review': role('codex', 'gpt-6-luna'),
            'simple': role('codex', 'gpt-6-luna', 'medium')})

    def test_without_a_catalogue_codex_uses_its_own_model(self):
        self.assertEqual(team.recommend(BOTH, {})['review'], role('codex', ''))

    def test_an_effort_the_model_does_not_offer_becomes_high(self):
        only_high = team.codex_models({'data': [row('gpt-6-sol', 'high')]})
        self.assertEqual(team.recommend(('codex',), only_high)['plan'], role('codex', 'gpt-6-sol', 'high'))

    def test_antigravity_is_the_second_coder_when_present(self):
        self.assertEqual(team.recommend((*BOTH, 'antigravity'), {})['code2'], role('antigravity', ''))

    def test_nothing_to_recommend_without_claude_or_codex(self):
        self.assertEqual(team.recommend(('pi', 'antigravity'), {}), {})

    def test_every_recommendation_is_valid_independent_and_never_max(self):
        for installed in (BOTH, ('claude',), ('codex',)):
            with self.subTest(installed=installed):
                found = team.recommend(installed, team.codex_models(CATALOG))
                self.assertEqual(set(found), set(TEAM_ROLES))
                self.assertTrue(all(roles.valid_role(entry) for entry in found.values()))
                self.assertNotIn('max', [entry['effort'] for entry in found.values()])
                found.pop('code2')
                self.assertEqual(team.warnings(found, installed), [])


if __name__ == '__main__':
    unittest.main()
