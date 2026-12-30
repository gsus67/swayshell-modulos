"""Catálogo de agentes: cómo se reconocen y con qué argumentos se abren."""

import json
import re
import unicodedata

ROLES = ('plan', 'code', 'review', 'simple')
SECOND_CODER = 'code2'  # opcional: solo existe mientras está activo
TEAM_ROLES = ('plan', 'code', SECOND_CODER, 'review', 'simple')
# id -> (binario, nombre visible, esfuerzos admitidos)
AGENTS = {
    'claude': ('claude', 'Claude', ('low', 'medium', 'high', 'xhigh', 'max')),
    'codex': ('codex', 'Codex', ('low', 'medium', 'high', 'xhigh')),
    'pi': ('pi', 'Pi', ('low', 'medium', 'high')),
    'antigravity': ('agy', 'Antigravity', ('low', 'medium', 'high', 'xhigh')),
}
EFFORT_IN_MODEL = ('antigravity',)  # su esfuerzo forma parte del identificador del modelo
MODEL = re.compile(r'[A-Za-z0-9][A-Za-z0-9._:/-]{0,63}')
ANSI = re.compile(r'\x1b\[[0-?]*[ -/]*[@-~]|\x9b[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)?|\x1b[@-Z\\-_]')
VERSION_SECONDS = 5


def clean(text, limit):
    """Quita las secuencias de escape ANSI enteras y los caracteres de control."""
    kept = ''.join(c for c in ANSI.sub('', text) if unicodedata.category(c) not in {'Cc', 'Cf', 'Cs', 'Zl', 'Zp'})
    return kept.strip()[:limit]


def inspect(system, agent):
    binary = system.find(AGENTS[agent][0])
    version = clean(system.capture([binary, '--version'], VERSION_SECONDS).split('\n', 1)[0], 60) if binary else ''
    return {'id': agent, 'name': AGENTS[agent][1], 'installed': bool(binary), 'binary': binary, 'version': version,
            'efforts': list(AGENTS[agent][2]), 'effortInModel': agent in EFFORT_IN_MODEL}


def agent_arguments(agent, role):
    model, effort = role['model'], role['effort']
    if agent == 'claude':
        return [*(['--model', model] if model else []), '--effort', effort]
    if agent == 'codex':
        return [*(['-m', model] if model else []), '-c', 'model_reasoning_effort=' + json.dumps(effort)]
    if agent == 'pi':
        return [*(['--model', model] if model else []), '--thinking', effort]
    return ['--model', f'{model}-{effort}'] if model else []  # antigravity: sin modelo, el esfuerzo no se aplica
