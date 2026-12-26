# SPDX-License-Identifier: GPL-3.0-or-later
"""Servicio de usuario de systemd. Nada se activa sin una orden explícita."""

import os
import subprocess
import tempfile

from . import SERVICE, paths
from .i18n import tr

# Ruta absoluta de Fedora: nunca se resuelve por PATH.
SYSTEMCTL = "/usr/bin/systemctl"
TIMEOUT = 20


def _safe_path(value):
    path = str(value)
    if not os.path.isabs(path) or any(c in path for c in "\n\r\"\\%$"):
        raise ValueError(tr("Acción o valor no válido"))
    return path


def unit_text(binary, state=None):
    """Texto de la unidad. El motor solo escribe en su carpeta de estado y en el
    directorio de ejecución del usuario (%t, donde vive su socket); el resto del
    sistema y el HOME quedan en solo lectura. AF_NETLINK se deja porque libusb lo
    usa para el aviso de conexión de dispositivos; no se abre ninguna red."""
    path = _safe_path(binary)
    state_path = _safe_path(state if state is not None else paths.state_dir())
    return (
        "[Unit]\n"
        "Description=Swayshell: motor de pantallas Thermalright\n"
        "\n"
        "[Service]\n"
        "Type=simple\n"
        'ExecStart="%s"\n' % path
        + "Environment=QT_QPA_PLATFORM=offscreen\n"
        "Restart=on-failure\n"
        "RestartSec=3\n"
        "UMask=0077\n"
        "NoNewPrivileges=true\n"
        "PrivateTmp=true\n"
        "ProtectSystem=strict\n"
        "ProtectHome=read-only\n"
        'ReadWritePaths=%%t "%s"\n' % state_path
        + "RestrictAddressFamilies=AF_UNIX AF_NETLINK\n"
        "LockPersonality=true\n"
        "\n"
        "[Install]\n"
        "WantedBy=default.target\n"
    )


def _systemctl(*arguments):
    try:
        result = subprocess.run([SYSTEMCTL, "--user", *arguments], capture_output=True, text=True,  # noqa: S603  # argv fijo sin shell; la herramienta es una ruta absoluta fija y las acciones están validadas
                                timeout=TIMEOUT, check=False, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired) as error:
        return False, tr("Falló la orden: %1", str(error))
    detail = (result.stderr or result.stdout or "").strip()
    return result.returncode == 0, detail


def write_unit():
    binary = paths.engine_path()
    if not binary.is_file():
        raise FileNotFoundError(tr("Compila el motor antes de activar el servicio."))
    directory = paths.unit_dir()
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    # La unidad deja el HOME en solo lectura salvo esta carpeta, que debe existir.
    paths.state_dir().mkdir(mode=0o700, parents=True, exist_ok=True)
    target = paths.unit_path()
    handle, temporary = tempfile.mkstemp(prefix=".unit-", dir=directory)
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            stream.write(unit_text(binary))
        os.chmod(temporary, 0o600)
        os.replace(temporary, target)
    except BaseException:
        if os.path.exists(temporary):
            os.unlink(temporary)
        raise
    return target


def _reply(done, detail, success_text):
    return {"ok": bool(done), "message": success_text if done else (detail or tr("Acción o valor no válido"))}


def enable():
    try:
        write_unit()
    except (OSError, ValueError) as error:
        return {"ok": False, "message": str(error)}
    done, detail = _systemctl("daemon-reload")
    if not done:
        return _reply(False, detail, "")
    done, detail = _systemctl("enable", "--now", SERVICE + ".service")
    return _reply(done, detail, tr("Servicio activado."))


def disable():
    unit = paths.unit_path()
    if not unit.is_file():
        return _reply(True, "", tr("Servicio desactivado."))
    done, detail = _systemctl("disable", "--now", SERVICE + ".service")
    if not done:
        # Si systemctl no pudo desactivarla, la unidad se queda: borrarla dejaría un enlace colgante.
        return _reply(False, detail, "")
    try:
        unit.unlink()
    except FileNotFoundError:
        pass
    except OSError as error:
        return _reply(False, str(error), "")
    _systemctl("daemon-reload")
    return _reply(True, "", tr("Servicio desactivado."))


def control(action):
    if action not in ("start", "stop", "restart"):
        return {"ok": False, "message": tr("Acción o valor no válido")}
    done, detail = _systemctl(action, SERVICE + ".service")
    return _reply(done, detail, tr("Cambio aplicado"))


def state():
    """Estado del servicio, consultado solo cuando el panel lo pide."""
    installed = paths.unit_path().is_file()
    enabled, _ = _systemctl("is-enabled", SERVICE + ".service") if installed else (False, "")
    active, _ = _systemctl("is-active", SERVICE + ".service") if installed else (False, "")
    return {"ok": True, "installed": installed, "enabled": enabled, "active": active}
