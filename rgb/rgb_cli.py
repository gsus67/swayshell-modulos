# SPDX-License-Identifier: GPL-3.0-or-later
"""Punto de entrada: python3 -I -B rgb_cli.py <orden>.

Con -I el directorio del script no entra en sys.path; se añade a mano y solo
para importar el paquete local `rgblib`.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))

from rgblib.cli import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
