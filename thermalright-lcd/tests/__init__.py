"""Pruebas del módulo. Se lanzan con `python3 scripts/run-tests.py` o con
`python3 -B -m unittest` (ver README.md).

Este paquete se importa antes que cualquier prueba y que `tlcd`: fijar aquí
`dont_write_bytecode` hace que ni los módulos de las pruebas ni los del módulo
escriban bytecode. Lo único que este archivo no puede evitar es el suyo propio, que ya está
compilado cuando se ejecuta (como el `__init__.py` de `tlcd`); por eso `-m unittest` se
lanza con `-B`, y `scripts/run-tests.py` se relanza solo con `-I -B`.
`tests/test_hygiene.py` comprueba el lanzador y que no queda ningún `__pycache__` en
el módulo."""

import sys

sys.dont_write_bytecode = True
