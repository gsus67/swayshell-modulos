"""Explicit user actions behind the widget: report, enable and disable the user service.

Nothing here runs by itself: the widget calls it only when the user asks.
It never uses root and never touches the system; the unit lives in the user
profile and points at the installed copy of the module.
"""
import contextlib
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys

import pantalla_disipador as launcher
from pantalla_disipador import REFUSED, ControlError

from .device import send
from .textos import t

# The code check (trust record, fingerprint) lives in the launcher, which runs it with the standard
# library alone before this package is imported; here it is only reused.
MODULE_ID = launcher.MODULE_ID
UNIT = MODULE_ID + ".service"
LAUNCHER = "pantalla_disipador.py"
PERMISSIONS_SCRIPT = "instalar-permisos.sh"
SYSTEMCTL = "/usr/bin/systemctl"
PYTHON = "/usr/bin/python3"
TIMEOUT = 15  # Seconds per systemctl call.
# Most systemctl calls each action can make; the widget's watchdog (Estado.js) must outlast
# MAX_CALLS * TIMEOUT, so the helper always ends on its own before anything cuts it short.
MAX_CALLS = {"estado": 1, "activar": 4, "desactivar": 3}
SERVICE_STATES = ("active", "inactive", "failed", "activating", "deactivating", "reloading")


def module_dir():
    return Path(__file__).resolve().parent.parent


def config_home(environment=None):
    environment = os.environ if environment is None else environment
    configured = environment.get("XDG_CONFIG_HOME", "")
    return Path(configured) if configured.startswith("/") else Path.home() / ".config"


def installed_dir(environment=None):
    return config_home(environment) / "swayshell" / "modules" / MODULE_ID


def unit_file(environment=None):
    return config_home(environment) / "systemd" / "user" / UNIT


def literal_path(path):
    """An absolute path free of control characters and quotes, or ControlError."""
    value = str(path)
    if not value.startswith("/") or any(ord(char) < 32 or ord(char) == 127 or char in '"\\' for char in value):
        raise ControlError("no_instalado")
    try:
        value.encode("utf-8")  # Surrogates (bytes that are not UTF-8) cannot go in a unit file.
    except UnicodeError:
        raise ControlError("no_instalado") from None
    return value


def quoted_path(path):
    """A literal absolute path for ExecStart=: quoted, with % and $ escaped for systemd."""
    return '"' + literal_path(path).replace("%", "%%").replace("$", "$$") + '"'


def unit_content(installed, record=None):
    """Hardened user unit. -I -B: no cwd/PYTHON* lookup and no __pycache__ inside the module.

    ConditionPathExists= on the authorization record: once swayshell revokes the module (update,
    change or removal) the unit no longer starts. The same path is the argument of servicio, so the
    service reads exactly the record systemd tested, even if its own environment (XDG_STATE_HOME)
    differs from the one this unit was written in. The launcher compares the code it is about to
    run with that record before importing any of it, so a hand-edited copy does not run before
    swayshell notices; it then ends with REFUSED, and RestartPreventExitStatus= stops systemd
    retrying it.
    """
    record = launcher.trust_record() if record is None else record
    return "\n".join([
        "[Unit]",
        "Description=Pantalla LCD CyberPowerPC (USB 5131:2007)",
        f"ConditionPathExists={literal_path(record).replace('%', '%%')}",
        "",
        "[Service]",
        "Type=simple",
        f"ExecStart={PYTHON} -I -B {quoted_path(Path(installed) / LAUNCHER)} servicio {quoted_path(record)}",
        "Restart=on-failure",
        "RestartSec=3",
        f"RestartPreventExitStatus={REFUSED}",
        "UMask=0077",
        "NoNewPrivileges=true",
        "ProtectSystem=strict",
        "ProtectHome=read-only",
        "ProtectProc=invisible",
        "PrivateTmp=true",
        "PrivateNetwork=true",
        "RestrictAddressFamilies=AF_UNIX",
        "MemoryDenyWriteExecute=true",
        "SystemCallFilter=@system-service",
        "ProtectKernelTunables=true",
        "ProtectKernelModules=true",
        "ProtectKernelLogs=true",
        "ProtectControlGroups=true",
        "ProtectClock=true",
        "ProtectHostname=true",
        "CapabilityBoundingSet=",
        "RestrictSUIDSGID=true",
        "RestrictRealtime=true",
        "RestrictNamespaces=true",
        "LockPersonality=true",
        "SystemCallArchitectures=native",
        "",
        "[Install]",
        "WantedBy=default.target",
        "",
    ])


def systemctl(*arguments, check=True):
    try:
        # Fixed absolute executable, argv list and no shell: the only variable part is a fixed verb.
        reply = subprocess.run([SYSTEMCTL, "--user", *arguments], capture_output=True, text=True,  # noqa: S603
                               timeout=TIMEOUT)
    except subprocess.TimeoutExpired:
        raise ControlError("tiempo_agotado") from None
    except OSError:
        raise ControlError("systemctl_fallo") from None
    if check and reply.returncode:
        raise ControlError("systemctl_fallo")
    return reply


def estado():
    """One report, only when asked: unit state plus a no-write permission probe of the display."""
    reply = systemctl("show", UNIT, "--property=LoadState,ActiveState,UnitFileState")
    values = dict(line.split("=", 1) for line in reply.stdout.splitlines() if "=" in line)
    if values.get("LoadState") == "not-found":
        service = "not-installed"
    else:
        # Only states the widget has texts for; anything else systemd may report is "unknown".
        state = values.get("ActiveState", "")
        service = state if state in SERVICE_STATES else "unknown"
    return {"ok": True, "servicio": service, "habilitado": values.get("UnitFileState", ""),
            "dispositivo": send(None), "orden_permisos": permissions_command()}


def permissions_command():
    """The command that grants the USB permission, quoted for a shell; None if the path has control characters.

    It names the script of the copy this code runs from (module_dir), which is the one swayshell
    authorized and hands to the widget, never the editable copy in XDG_CONFIG_HOME: that script asks
    for administrator rights, so a hand-edited copy must not be the one the user is told to run.
    """
    path = str(module_dir() / PERMISSIONS_SCRIPT)
    if any(ord(char) < 32 or ord(char) == 127 for char in path):
        return None
    return "bash " + shlex.quote(path)


def check_installed(installed):
    if (installed.is_symlink() or not installed.is_dir()
            or not (installed / LAUNCHER).is_file() or not (installed / "cooler_lcd/__main__.py").is_file()):
        raise ControlError("no_instalado")
    # The service refuses code that differs from swayshell's record, so enable only what it accepts.
    digest = launcher.verify_authorized(installed)
    source = module_dir()
    # The code this helper was authorized with must be the code the service will run.
    if source != installed.resolve() and launcher.fingerprint(source) != digest:
        raise ControlError("copia_distinta")


def write_unit(path, content):
    """Atomic, without following links. Returns whether the content changed.

    The bytes are UTF-8 whatever the environment's encoding is, and the hidden temporary never
    stays in the user's folder, whichever exception interrupts the write.
    """
    if path.is_symlink():
        raise ControlError("unidad_enlace")
    try:
        data = content.encode("utf-8")
        if path.exists() and path.read_bytes() == data:
            return False
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name("." + path.name + ".tmp")
        temporary.unlink(missing_ok=True)
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644)
    except (OSError, UnicodeError):
        raise ControlError("entrada") from None
    written = False
    try:
        # The temporary exists from here on: whatever fails, it must not stay in the user's folder.
        try:
            os.fchmod(descriptor, 0o644)  # Independent of the umask.
            stream = os.fdopen(descriptor, "wb")
        except BaseException:
            os.close(descriptor)
            raise
        with stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        written = True
    except OSError:
        raise ControlError("entrada") from None
    finally:
        if not written:
            with contextlib.suppress(OSError):
                temporary.unlink(missing_ok=True)
    return True


def activar():
    if os.geteuid() == 0:
        raise ControlError("root")
    installed = installed_dir()
    check_installed(installed)
    changed = write_unit(unit_file(), unit_content(installed.resolve()))
    if changed:
        systemctl("daemon-reload")
    systemctl("enable", "--now", UNIT)
    if changed:
        systemctl("restart", UNIT)  # Pick up a new unit on an already running service.
    return estado()


def desactivar():
    if os.geteuid() == 0:
        raise ControlError("root")
    path = unit_file()
    if path.is_symlink():
        raise ControlError("unidad_enlace")
    if path.exists():
        systemctl("disable", "--now", UNIT)
        try:
            path.unlink()
        except OSError:
            raise ControlError("entrada") from None
        systemctl("daemon-reload")
    return estado()


def main(arguments):
    """Prints one JSON line for the widget; exit status 0 only on success.

    servicio runs the service. The launcher (pantalla_disipador.py) has already checked the code
    against swayshell's record before importing this package; nothing here repeats that check, so
    call this only through the launcher.
    """
    command = arguments[0] if len(arguments) == 1 else ""
    if command == "servicio":
        from .__main__ import main as service
        service()
        return 0
    actions = {"estado": estado, "activar": activar, "desactivar": desactivar}
    if command not in actions:
        print(t("uso"), file=sys.stderr)
        return 2
    try:
        result = actions[command]()
    except ControlError as error:
        print(json.dumps({"ok": False, "error": error.code}))
        print(t("error." + error.code), file=sys.stderr)
        return 1
    print(json.dumps(result))
    return 0
