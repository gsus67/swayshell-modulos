"""Las órdenes del módulo. Imprimen una línea JSON sin prosa (la interfaz traduce los códigos)."""

import argparse
import json
from concurrent.futures import ThreadPoolExecutor

from core import roles as saved_roles
from core import usage as agent_usage
from core.agents import AGENTS, ROLES, agent_arguments, inspect
from core.errors import Failure
from core.system import SystemFailure


def status(system):
    with ThreadPoolExecutor(max_workers=len(AGENTS)) as pool:
        agents = list(pool.map(lambda agent: inspect(system, agent), AGENTS))
    roles, invalid = saved_roles.load(system)
    return {'agents': agents, 'roles': roles, 'configInvalid': invalid, 'terminal': system.terminal_ready(),
            'terminalName': system.terminal_name}


def launch(system, agent, role=None):
    """Abre un agente en la terminal, en la carpeta personal."""
    if agent not in AGENTS:
        raise Failure('invalid-agent')
    if role is not None and role not in ROLES:
        raise Failure('invalid-role')
    binary = system.find(AGENTS[agent][0])
    if not binary:
        raise Failure('not-installed')
    if not system.terminal_ready():
        raise Failure('no-terminal')
    arguments = []
    if role is not None:
        roles, _ = saved_roles.load(system)
        if roles[role]['agent'] != agent:
            raise Failure('role-other-agent')
        arguments = agent_arguments(agent, roles[role])
    try:
        system.open_terminal([binary, *arguments], system.folders().home)
    except SystemFailure:
        raise Failure('launch-failed') from None
    return {'launched': agent}


def main(system, argv):
    parser = argparse.ArgumentParser(prog='ai_team')
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('status')
    commands.add_parser('usage')
    commands.add_parser('set-role', usage='ai_team set-role ROLE AGENT MODEL EFFORT')
    opened = commands.add_parser('launch')
    opened.add_argument('agent')
    opened.add_argument('--role')
    # set-role no pasa por argparse: el modelo viene del campo de texto del panel y uno que empieza por "-" (p. ej.
    # "-x" o "--") se leería como opción (código 2 y sin JSON). Sus valores llegan tal cual a set_role, que rechaza el
    # modelo con `invalid-model`; aquí solo se comprueba cuántos son.
    argv = list(argv)
    values = []
    if argv[:1] == ['set-role']:
        values, argv = argv[1:], argv[:1]
    args = parser.parse_args(argv)
    if args.command == 'set-role' and len(values) != 4:
        parser.error('set-role necesita: papel agente modelo esfuerzo')
    try:
        if args.command == 'status':
            result = status(system)
        elif args.command == 'usage':
            result = agent_usage.usage(system)
        elif args.command == 'set-role':
            result = saved_roles.set_role(system, *values)
        else:
            result = launch(system, args.agent, args.role)
        print(json.dumps({'ok': True, **result}, ensure_ascii=False))
        return 0
    except Failure as error:
        print(json.dumps({'ok': False, 'error': str(error)}))
        return 1
    except Exception:  # noqa: BLE001 - la interfaz siempre recibe una línea JSON, nunca una traza
        print(json.dumps({'ok': False, 'error': 'internal'}))
        return 1
