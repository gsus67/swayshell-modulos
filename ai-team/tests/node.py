"""Ejecuta con node los .js de la interfaz (sin Qt).

node es imprescindible: sin él estas pruebas FALLAN (no se omiten), para que la lógica de la interfaz nunca quede sin
probar sin que se note.
"""

import json
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
UI = ROOT / 'core' / 'ui'
NODE = shutil.which('node')
# Los .js de QML dependen unos de otros con `.import`: aquí se cargan juntos en un contexto aislado.
DEPENDS = {'View.js': ['Text.js']}
# Carga .js de QML (sin `.pragma library` ni `.import`, que no existen fuera de QML) y llama a una de sus funciones.
LOADER = """
const vm = require('vm'), fs = require('fs');
const context = vm.createContext({});
const strip = text => text.replace(/^\\.pragma library$/m, '').replace(/^\\.import .*$/gm, '');
const load = (name, code) => vm.runInContext(code, context, {filename: name});
for (const file of JSON.parse(process.argv[1]))
    load(file, strip(fs.readFileSync(file, 'utf8')));
load('Words', 'var Words = typeof t === "function" ? {t, code, usageState, usageText} : undefined;');
"""
RUNNER = LOADER + """
const call = JSON.parse(process.argv[2]);
process.stdout.write(JSON.stringify(context[call.fn](...call.args)));
"""
STATUS = {'ok': True, 'agents': [{'id': 'claude'}], 'roles': {'plan': {}}, 'terminal': True, 'configInvalid': False}


def run(file, function, *args):
    files = [*DEPENDS.get(file, []), file]
    done = subprocess.run([NODE, '-e', RUNNER, json.dumps([str(UI / name) for name in files]),  # noqa: S603
                           json.dumps({'fn': function, 'args': list(args)})],
                          capture_output=True, text=True, timeout=60, check=False)
    if done.returncode != 0:
        raise AssertionError(done.stderr)
    return json.loads(done.stdout)


class NodeCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not NODE:
            raise AssertionError('node no está instalado y estas pruebas lo necesitan')
