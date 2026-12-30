"""Papeles guardados: qué agente, modelo y esfuerzo usa cada uno."""

import json

from core.agents import AGENTS, MODEL, ROLES, SECOND_CODER
from core.errors import Failure
from core.system import Missing, SystemFailure

DEFAULT_EFFORT = {'plan': 'xhigh', 'code': 'high', 'review': 'high', 'simple': 'medium'}
DEFAULT_SECOND = {'agent': 'claude', 'model': '', 'effort': 'high'}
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


def read(system):
    """(contenido de roles.json, es ilegible); {} si no existe o no tiene la forma esperada."""
    try:
        data = json.loads(system.read_private(path(system), MAX_FILE))
    except Missing:
        return {}, False
    except (SystemFailure, ValueError, RecursionError):
        return {}, True
    if not (isinstance(data, dict) and isinstance(data.get('roles'), dict)):
        return {}, True
    return data, False


def load(system):
    """(papeles, hay algo inválido); una entrada ausente o inválida vuelve a su valor por defecto."""
    roles = defaults()
    data, invalid = read(system)
    stored = data.get('roles', {})
    for role in ROLES:
        if valid_role(stored.get(role)):
            roles[role] = stored[role]
        elif role in stored:  # una entrada inválida no descarta las válidas que la siguen
            invalid = True
    # Programar 2 está activo solo con la marca; apagado, su entrada se guarda pero no se entrega.
    active = data.get('secondCoder', False)
    usable = valid_role(stored.get(SECOND_CODER))
    if not isinstance(active, bool) or (SECOND_CODER in stored and not usable):
        invalid = True
    if active is True:
        roles[SECOND_CODER] = stored[SECOND_CODER] if usable else dict(DEFAULT_SECOND)
        invalid = invalid or not usable
    return roles, invalid


def kept_second(system):
    """La entrada guardada de Programar 2, activo o no; None si no hay una válida."""
    entry = read(system)[0].get('roles', {}).get(SECOND_CODER)
    return entry if valid_role(entry) else None


def store(system, roles):
    """Guarda los papeles; sin Programar 2 entre ellos, conserva apagado lo que tenía elegido."""
    data = {'schema': 1, 'roles': dict(roles)}
    if SECOND_CODER in roles:
        data['secondCoder'] = True
    else:
        kept = kept_second(system)
        if kept is not None:
            data['roles'][SECOND_CODER] = kept
            data['secondCoder'] = False
    text = json.dumps(data, indent=2, sort_keys=True) + '\n'
    try:
        system.write_private(path(system), text.encode())
    except SystemFailure:
        raise Failure('write-failed') from None


def set_second_coder(system, enabled, entry):
    """Activa o desactiva Programar 2; al activarlo recupera lo elegido antes, o usa `entry`."""
    roles, _ = load(system)
    if enabled == (SECOND_CODER in roles):
        return roles
    if enabled:
        roles[SECOND_CODER] = kept_second(system) or dict(entry)
    else:
        del roles[SECOND_CODER]
    store(system, roles)
    return roles


def set_role(system, role, agent, model, effort):
    for value, code in ((role, 'invalid-role'), (agent, 'invalid-agent'), (model, 'invalid-model'),
                        (effort, 'invalid-effort')):
        if not isinstance(value, str):  # un tipo ajeno no debe llegar a `in AGENTS` (TypeError si no es hashable)
            raise Failure(code)
    roles, _ = load(system)
    if role not in roles:
        raise Failure('invalid-role')
    if agent not in AGENTS:
        raise Failure('invalid-agent')
    if model != '' and not MODEL.fullmatch(model):
        raise Failure('invalid-model')
    if effort not in AGENTS[agent][2]:
        raise Failure('invalid-effort')
    roles[role] = {'agent': agent, 'model': model, 'effort': effort}
    store(system, roles)
    return {'roles': roles}
