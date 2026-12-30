"""Reglas puras del equipo: avisos de independencia, catálogo de Codex y reparto recomendado."""

import re

from core.agents import MODEL, SECOND_CODER

WARNINGS = ('same-model', 'maybe-same-model', 'same-family')
FAMILIES = ('claude', 'codex', 'antigravity')  # Pi no cuenta: puede ser de pago
CLAUDE_NAMES = ('fable', 'opus', 'sonnet', 'haiku')
CODEX_MODEL = re.compile(r'gpt-(\d+(?:\.\d+)*)-(sol|luna)')


def same_model(left, right):
    return left['agent'] == right['agent'] and left['model'] == right['model']


def maybe_same_model(left, right):
    """Textos distintos que pueden nombrar el mismo modelo: uno vacío o, en Claude, el mismo nombre de familia."""
    if left['agent'] != right['agent'] or left['model'] == right['model']:
        return False
    if not (left['model'] and right['model']):
        return True
    return left['agent'] == 'claude' and any(
        name in left['model'].lower() and name in right['model'].lower() for name in CLAUDE_NAMES)


def warnings(roles, installed):
    review = roles['review']
    rows = []
    for other in ('code', SECOND_CODER):
        if other not in roles:
            continue
        if same_model(review, roles[other]):
            rows.append({'role': 'review', 'code': 'same-model', 'other': other})
        elif maybe_same_model(review, roles[other]):
            rows.append({'role': 'review', 'code': 'maybe-same-model', 'other': other})
    family = review['agent']
    if family == roles['plan']['agent'] and any(name in installed for name in FAMILIES if name != family):
        rows.append({'role': 'review', 'code': 'same-family', 'other': 'plan'})
    return rows


def codex_models(reply):
    """El sol y el luna más nuevos del catálogo, con sus esfuerzos; lo que no tenga la forma esperada se ignora."""
    data = reply.get('data') if isinstance(reply, dict) else None
    newest = {}
    for entry in data if isinstance(data, list) else []:
        name = entry.get('id') if isinstance(entry, dict) else None
        # Primero MODEL: limita la longitud antes de convertir la versión a enteros.
        if not (isinstance(name, str) and MODEL.fullmatch(name)):
            continue
        found = CODEX_MODEL.fullmatch(name)
        if found is None:
            continue
        version = tuple(int(part) for part in found.group(1).split('.'))
        family = found.group(2)
        if family in newest and newest[family][0] >= version:
            continue
        offered = entry.get('supportedReasoningEfforts')
        efforts = [row['reasoningEffort'] for row in offered if isinstance(row, dict)
                   and isinstance(row.get('reasoningEffort'), str)] if isinstance(offered, list) else []
        newest[family] = (version, {'model': name, 'efforts': efforts})
    return {family: found for family, (_, found) in newest.items()}


def recommend(installed, codex):
    """Los cinco papeles según lo instalado; {} sin Claude ni Codex. Nunca Pi ni el esfuerzo max."""
    def claude(model, effort='high'):
        return {'agent': 'claude', 'model': model, 'effort': effort}

    def gpt(family, effort='high'):
        found = codex.get(family, {'model': '', 'efforts': []})
        if found['efforts'] and effort not in found['efforts']:
            effort = 'high'
        return {'agent': 'codex', 'model': found['model'], 'effort': effort}

    if 'claude' in installed and 'codex' in installed:
        roles = {'plan': claude('opus', 'xhigh'), 'code': claude('opus'), SECOND_CODER: claude('sonnet'),
                 'review': gpt('sol'), 'simple': gpt('luna', 'medium')}
    elif 'claude' in installed:
        roles = {'plan': claude('opus', 'xhigh'), 'code': claude('opus'), SECOND_CODER: claude(''),
                 'review': claude('sonnet'), 'simple': claude('haiku', 'medium')}
    elif 'codex' in installed:
        roles = {'plan': gpt('sol', 'xhigh'), 'code': gpt('sol'),
                 SECOND_CODER: {'agent': 'codex', 'model': '', 'effort': 'high'},
                 'review': gpt('luna'), 'simple': gpt('luna', 'medium')}
    else:
        return {}
    if 'antigravity' in installed:
        roles[SECOND_CODER] = {'agent': 'antigravity', 'model': '', 'effort': 'high'}
    return roles
