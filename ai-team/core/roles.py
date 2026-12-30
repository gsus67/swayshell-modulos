"""Papeles guardados: qué agente, modelo y esfuerzo usa cada uno."""

import json

from core.agents import AGENTS, MODEL, ROLES
from core.errors import Failure
from core.system import Missing, SystemFailure

DEFAULT_EFFORT = {'plan': 'xhigh', 'code': 'high', 'review': 'high', 'simple': 'medium'}
MAX_FILE = 64 * 1024


def path(system):
    return system.folders().config / 'roles.json'


def defaults():
    return {role: {'agent': 'claude', 'model': '', 'effort': DEFAULT_EFFORT[role]} for role in ROLES}


def valid_role(entry):
    if not (isinstance(entry, dict) and set(entry) == {'agent', 'model', 'effort'}):
        return False
    agent, model, effort = entry['agent'], entry['model'], entry['effort']
    # Primero el tipo: un valor que no es texto (una lista, un objeto) no debe llegar a `in AGENTS`.
    return (all(isinstance(value, str) for value in (agent, model, effort)) and agent in AGENTS
            and (model == '' or MODEL.fullmatch(model) is not None) and effort in AGENTS[agent][2])


def load(system):
    """(papeles, hay algo inválido); una entrada ausente o inválida vuelve a su valor por defecto."""
    roles = defaults()
    try:
        data = json.loads(system.read_private(path(system), MAX_FILE))
    except Missing:
        return roles, False
    except (SystemFailure, ValueError, RecursionError):
        return roles, True
    stored = data.get('roles') if isinstance(data, dict) else None
    if not isinstance(stored, dict):
        return roles, True
    invalid = False
    for role in ROLES:
        if valid_role(stored.get(role)):
            roles[role] = stored[role]
        elif role in stored:  # una entrada inválida no descarta las válidas que la siguen
            invalid = True
    return roles, invalid


def save(system, roles):
    text = json.dumps({'schema': 1, 'roles': roles}, indent=2, sort_keys=True) + '\n'
    system.write_private(path(system), text.encode())


def set_role(system, role, agent, model, effort):
    for value, code in ((role, 'invalid-role'), (agent, 'invalid-agent'), (model, 'invalid-model'),
                        (effort, 'invalid-effort')):
        if not isinstance(value, str):  # un tipo ajeno no debe llegar a `in AGENTS` (TypeError si no es hashable)
            raise Failure(code)
    if role not in ROLES:
        raise Failure('invalid-role')
    if agent not in AGENTS:
        raise Failure('invalid-agent')
    if model != '' and not MODEL.fullmatch(model):
        raise Failure('invalid-model')
    if effort not in AGENTS[agent][2]:
        raise Failure('invalid-effort')
    roles, _ = load(system)
    roles[role] = {'agent': agent, 'model': model, 'effort': effort}
    try:
        save(system, roles)
    except SystemFailure:
        raise Failure('write-failed') from None
    return {'roles': roles}
