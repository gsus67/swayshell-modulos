"""Entrada en SwayShell: `/usr/bin/python3 -I -B swayshell/ai_team.py ORDEN`."""

import sys
from pathlib import Path

sys.dont_write_bytecode = True  # escribir aquí cambiaría la huella de confianza
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.cli import main

from swayshell.system import SwayshellSystem

if __name__ == '__main__':
    sys.exit(main(SwayshellSystem(), sys.argv[1:]))
