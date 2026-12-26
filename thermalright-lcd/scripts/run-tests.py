# SPDX-License-Identifier: GPL-3.0-or-later
"""Lanza las pruebas del módulo sin dejar bytecode, se invoque como se invoque.

    python3 scripts/run-tests.py [opciones de unittest]

Si no se lanzó ya con `-I`, se vuelve a lanzar a sí mismo con `-I -B` (sin las
variables PYTHON* ni el directorio actual en la ruta de módulos y sin escribir
bytecode); después fija `sys.dont_write_bytecode` antes de importar nada del módulo.
Así no hace falta acordarse de `-B`: `python3 -B -m unittest` sigue valiendo, pero esta
orden no depende de ello. Solo ejecuta las pruebas de `tests/`; no abre ningún
dispositivo ni hace nada al cargarse.
"""

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def main(argv):
    if not sys.flags.isolated:
        # argv fijo: el mismo intérprete y este mismo guion, sin shell.
        os.execv(sys.executable, [sys.executable, "-I", "-B", *argv])  # noqa: S606  # se relanza a sí mismo con el mismo intérprete, sin shell
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(ROOT))
    import unittest  # noqa: PLC0415  # tras fijar dont_write_bytecode

    unittest.main(module=None, argv=[argv[0], "discover", "-s", str(ROOT / "tests"), "-t", str(ROOT), *argv[1:]])


if __name__ == "__main__":
    main([str(Path(__file__).resolve()), *sys.argv[1:]])
