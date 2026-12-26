#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Orden del módulo thermalright-lcd. Se ejecuta con `python3 -I -B`.

Cada subcomando hace una sola cosa, a petición del usuario, y escribe una línea
JSON en la salida estándar. No hay trabajo en segundo plano.
"""

import json
import os
import shlex
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tlcd import VERSION, build, client, devices, paths, service  # noqa: E402
from tlcd.i18n import tr  # noqa: E402

SERVICE_ACTIONS = {"start", "stop", "restart"}


def emit(data):
    sys.stdout.write(json.dumps(data, ensure_ascii=False) + "\n")
    return 0 if data.get("ok", True) else 1


def usage():
    return {"ok": False, "message": tr("Acción o valor no válido")}


def udev_command(root):
    """Orden para la terminal que lanza el script de la regla udev, con la ruta escapada."""
    return "bash " + shlex.quote(str(root / "scripts" / "install-udev.sh"))


def system_state(root):
    return {
        "ok": True,
        "version": VERSION,
        "engine": build.status(root),
        "service": service.state(),
        "udevScript": str(root / "scripts" / "install-udev.sh"),
        "udevCommand": udev_command(root),
        "models": [{"id": m["id"], "name": m["name"]} for m in devices.DEVICES],
    }


def main(argv):
    root = paths.module_dir()
    if not argv:
        return emit(usage())
    action, rest = argv[0], argv[1:]
    if action == "cmd" and rest:
        return emit(client.request(rest[0], rest[1:]))
    if action == "reconnect" and not rest:
        return emit(client.request("reconnect"))
    if action == "system" and not rest:
        return emit(system_state(root))
    if action == "build" and not rest:
        return emit(build.build(root))
    if action == "service-enable" and not rest:
        return emit(service.enable())
    if action == "service-disable" and not rest:
        return emit(service.disable())
    if action.startswith("service-") and action[8:] in SERVICE_ACTIONS and not rest:
        return emit(service.control(action[8:]))
    if action == "udev-rules" and not rest:
        sys.stdout.write(devices.udev_rules())
        return 0
    if action == "udev-ids" and not rest:
        for device in devices.DEVICES:
            sys.stdout.write("%04x %04x\n" % (device["vendor"], device["product"]))
        return 0
    return emit(usage())


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
