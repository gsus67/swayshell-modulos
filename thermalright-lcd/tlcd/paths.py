# SPDX-License-Identifier: GPL-3.0-or-later
"""Rutas de usuario (XDG). Todo vive bajo el HOME del usuario y nunca dentro de
la copia instalada del módulo, que es de solo lectura para la confianza."""

import os
from pathlib import Path

from . import SERVICE

NAME = "thermalright-lcd"


def _base(variable, fallback):
    value = os.environ.get(variable, "")
    if value and os.path.isabs(value):
        return Path(value)
    return Path.home() / fallback


def state_dir():
    return _base("XDG_STATE_HOME", ".local/state") / NAME


def cache_dir():
    return _base("XDG_CACHE_HOME", ".cache") / "swayshell" / NAME


def unit_dir():
    return _base("XDG_CONFIG_HOME", ".config") / "systemd" / "user"


def unit_path():
    return unit_dir() / (SERVICE + ".service")


def engine_path():
    return cache_dir() / "thermalright-lcd-engine"


def socket_path():
    runtime = os.environ.get("XDG_RUNTIME_DIR", "")
    if runtime and os.path.isabs(runtime):
        return Path(runtime) / (NAME + ".sock")
    return Path("/run/user/%d" % os.getuid()) / (NAME + ".sock")


def module_dir():
    return Path(__file__).resolve().parent.parent
