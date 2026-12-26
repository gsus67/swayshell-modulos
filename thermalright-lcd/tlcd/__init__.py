# SPDX-License-Identifier: GPL-3.0-or-later
"""Backend de usuario del módulo thermalright-lcd de swayshell.

Nada de este paquete se ejecuta al cargarse: cada función se llama solo desde
el panel o desde la línea de órdenes, por una acción explícita.
"""

import sys

# Protege los submódulos que se importen después. Este mismo archivo ya está
# compilado cuando se ejecuta esta línea, así que no puede evitar su propio
# bytecode: quien cargue el paquete como biblioteca debe fijar el valor antes de
# importarlo. Lo hacen `bin/thermalright_lcd.py` (que además se lanza con
# `python3 -I -B`) y `tests/__init__.py`, que Python importa antes que cualquier
# prueba y, con ella, antes que este paquete; `tests/test_hygiene.py` lo comprueba
# cargando de verdad los módulos de prueba de una copia con el descubrimiento de
# `unittest` (sin ejecutarlos), igual que lo hace `scripts/run-tests.py`.
sys.dont_write_bytecode = True

VERSION = "0.1.0"
SERVICE = "swayshell-thermalright-lcd"
