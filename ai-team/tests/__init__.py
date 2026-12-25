"""Paquete de pruebas: no deja `__pycache__` en la carpeta del módulo.

`python3 -m unittest` compila este paquete antes de que se ejecute código nuestro, así que no basta con
desactivar el bytecode: se desactiva para lo que se importe después y, al salir, se borra lo ya escrito.
"""

import atexit
import shutil
import sys
from pathlib import Path

sys.dont_write_bytecode = True
_ROOT = Path(__file__).resolve().parents[1]


def _remove_bytecode():
    for cache in _ROOT.rglob('__pycache__'):
        if cache.is_dir() and not cache.is_symlink():
            shutil.rmtree(cache, ignore_errors=True)


atexit.register(_remove_bytecode)
