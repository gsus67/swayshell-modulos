"""Uso de cada agente: solo al abrir el panel y sin leer sus archivos de sesión."""

import json
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from core.agents import AGENTS
from core.errors import Failure
from core.system import SystemFailure, TimedOut

USAGE_SECONDS = 15
USAGE_LIMITS = {  # etiquetas de `agy usage` -> límite
    '5h': '5h', '5-hour': '5h', '5 hours': '5h', 'five hour limit remaining': '5h',
    'weekly': '7d', 'weekly (7-day)': '7d', 'weekly limit remaining': '7d',
}
USAGE_GROUPS = ('Gemini Models', 'Claude and GPT models')
NO_USAGE = {'claude': 'needs-credentials', 'pi': 'unsupported'}


def seconds_left(reset):
    """Segundos hasta el reinicio de una época en s/ms, o ISO 8601; None si no se sabe (o no es creíble)."""
    if isinstance(reset, bool):
        return None
    now = datetime.now(timezone.utc).timestamp()
    if isinstance(reset, (int, float)):
        if not 0 < reset < 1e14:  # descarta también NaN, infinitos y enteros que no caben en un float
            return None
        moment = reset / 1000 if reset > 1e12 else reset
        return moment - now if moment < 1e11 else None
    if isinstance(reset, str) and reset:
        try:
            parsed = datetime.fromisoformat(reset.replace('Z', '+00:00'))
            return (parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)).timestamp() - now
        except (ValueError, OverflowError, OSError):
            return None
    return None


def limit_row(label, used, reset):
    left = seconds_left(reset)
    return {'label': label, 'used': round(used), 'resetMinutes': int(left // 60) if left is not None and left > 0 else None}


def codex_limits(response):
    """Límites del servicio de Codex; cualquier forma inesperada de la respuesta da []."""
    if not isinstance(response, dict):
        return []
    buckets = response.get('rateLimitsByLimitId')
    bucket = buckets.get('codex') if isinstance(buckets, dict) else None
    if not isinstance(bucket, dict):
        bucket = response.get('rateLimits')
    if not isinstance(bucket, dict):
        return []
    rows = []
    for key in ('primary', 'secondary'):
        row = bucket.get(key)
        used, minutes = (row.get('usedPercent'), row.get('windowDurationMins')) if isinstance(row, dict) else (None, None)
        if (isinstance(used, (int, float)) and not isinstance(used, bool) and 0 <= used <= 100
                and type(minutes) is int and 0 < minutes <= 10**6):
            label = '5h' if minutes == 300 else '7d' if minutes == 10080 else f'{minutes}m'
            rows.append(limit_row(label, used, row.get('resetsAt')))
    return rows


def ask(talk, identifier, method, params):
    """Envía una petición y devuelve su resultado, saltando lo que no sea su respuesta."""
    talk.send(json.dumps({'id': identifier, 'method': method, 'params': params}))
    while True:  # el plazo lo pone el diálogo: receive() lo comprueba en cada llamada
        try:
            reply = json.loads(talk.receive())
        except (ValueError, RecursionError):
            continue
        if isinstance(reply, dict) and reply.get('id') == identifier:
            if 'error' in reply or 'result' not in reply:
                raise Failure('usage-failed')
            return reply['result']


def codex_request(system, binary, method):
    """Petición al servicio local de Codex (`app-server --stdio`), sin crear hilo ni modelo."""
    try:
        with system.dialogue([binary, 'app-server', '--stdio'], USAGE_SECONDS) as talk:
            ask(talk, 1, 'initialize',
                {'clientInfo': {'name': system.client_name, 'version': '1'}, 'capabilities': {}})
            talk.send('{"method":"initialized"}')
            return ask(talk, 2, method, {})
    except TimedOut:
        raise Failure('usage-timeout') from None
    except SystemFailure:
        raise Failure('usage-failed') from None


def antigravity_limits(text):
    rows = []
    for line in text.splitlines():
        fields = line.split('\t')
        if len(fields) != 4 or fields[0] not in USAGE_GROUPS:
            continue
        group, label, remaining, reset = fields
        name = USAGE_LIMITS.get(label.casefold())
        if not name or not re.fullmatch(r'[0-9]{1,3}(?:\.[0-9]+)?%?', remaining) or float(remaining.rstrip('%')) > 100:
            continue
        rows.append({**limit_row(name, 100 - float(remaining.rstrip('%')), reset), 'group': group})
    return rows


def usage_of(system, agent):
    if agent['id'] in NO_USAGE:
        return {'id': agent['id'], 'state': NO_USAGE[agent['id']], 'limits': []}
    try:
        if agent['id'] == 'codex':
            rows = codex_limits(codex_request(system, agent['binary'], 'account/rateLimits/read'))
        else:
            rows = antigravity_limits(system.capture([agent['binary'], 'usage'], USAGE_SECONDS))
    except Failure as error:
        return {'id': agent['id'], 'state': str(error), 'limits': []}
    except (SystemFailure, OSError, ArithmeticError, ValueError, TypeError):  # dato inesperado: falla solo ese agente
        return {'id': agent['id'], 'state': 'usage-failed', 'limits': []}
    return {'id': agent['id'], 'state': 'ok' if rows else 'usage-failed', 'limits': rows}


def usage(system):
    found = [{'id': agent, 'binary': system.find(AGENTS[agent][0])} for agent in AGENTS]
    with ThreadPoolExecutor(max_workers=len(AGENTS)) as pool:
        return {'usage': list(pool.map(lambda row: usage_of(system, row), [row for row in found if row['binary']]))}
