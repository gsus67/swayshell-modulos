# SPDX-License-Identifier: GPL-3.0-or-later
"""Órdenes de línea de comandos del módulo rgb (salida: una línea JSON)."""

import argparse
import json
import os
import re
import sys

from . import lighting, sdk, server, usb
from .common import (
    PORT,
    RgbError,
    device_id,
    display_text,
    enabled_identities,
    save_enabled,
)

HID_LOCATION = re.compile(r"HID: (/dev/hidraw[0-9]+)")
ID_RE = re.compile(r"[0-9a-f]{16}")

EXIT_CODES = {"no_devices": 2, "busy": 3}


def emit(value, stream=None):
    stream = stream or sys.stdout
    stream.write(json.dumps(value, ensure_ascii=False, separators=(",", ":")) + "\n")
    stream.flush()


def _executable(path):
    return os.access(path, os.X_OK)


def command_devices(_args):
    enabled = enabled_identities()
    found = usb.scan()
    return {
        "ok": True,
        "requirements": {
            "bwrap": _executable(server.BWRAP),
            "openrgb": _executable(server.OPENRGB),
            "setpriv": _executable(server.relay.SETPRIV),
        },
        "corsair": {
            "present": usb.corsair_present(),
            "rule": usb.corsair_rule_installed(),
        },
        "devices": [
            {
                "id": item["id"],
                "name": item["name"],
                "usb": f"{item['vendor']}:{item['product']}",
                "enabled": item["identity"] in enabled,
                "unique": item["unique"],
            }
            for item in found
        ],
    }


def _change(args, value):
    if args.target != "all" and not ID_RE.fullmatch(args.target):
        raise RgbError("bad_request")
    found = usb.scan()
    enabled = enabled_identities()
    known = [item["identity"] for item in found]
    if args.target == "all":
        chosen = [item["identity"] for item in found if item["unique"]]
    else:
        chosen = [item["identity"] for item in found if item["id"] == args.target]
        if not chosen:
            raise RgbError("unknown_device")
        if not found[known.index(chosen[0])]["unique"]:
            raise RgbError("not_unique")
    for identity in chosen:
        if value:
            enabled.add(identity)
        else:
            enabled.discard(identity)
    save_enabled(enabled, known)
    return command_devices(args)


def command_enable(args):
    return _change(args, True)


def command_disable(args):
    return _change(args, False)


def inventory(controllers, found, enabled):
    """Cruza controladores del SDK con aparatos USB y aplica las puertas.

    Devuelve [(entrada pública, controlador o None)].
    """
    by_node = {}
    for item in found:
        for node in item["nodes"]:
            by_node[node] = item
    counts = {}
    mapped = []
    for controller in controllers:
        match = HID_LOCATION.fullmatch(controller.location)
        item = by_node.get(match.group(1)) if match else None
        mapped.append(item)
        if item is not None:
            counts[item["identity"]] = counts.get(item["identity"], 0) + 1
    result = []
    for controller, item in zip(controllers, mapped):
        if usb.excluded_metadata(*controller.metadata()):
            continue
        # Los textos del SDK no son de fiar: se sanean antes de salir del módulo.
        entry = {"name": display_text(controller.name) or "RGB", "writable": False, "reason": ""}
        if item is None:
            identity = f"sdk:{controller.name}:{controller.vendor}:{controller.location}"
            entry["id"] = device_id(identity)
            entry["reason"] = "unknown_usb"
        else:
            entry["id"] = item["id"]
            if item["identity"] not in enabled:
                entry["reason"] = "not_enabled"
            elif not item["unique"] or counts[item["identity"]] != 1:
                entry["reason"] = "not_unique"
            elif not lighting.writable(controller, controller.protocol):
                entry["reason"] = "no_static"
            else:
                entry["writable"] = True
        entry["vendor"] = display_text(controller.vendor)
        entry["modes"] = lighting.modes(controller)
        entry["state"] = lighting.read(controller)
        result.append((entry, controller))
    return result


def _connect(timeout=8.0):
    endpoint = server.control("touch")
    client = sdk.Client(endpoint, timeout=timeout)
    try:
        client.handshake()
    except BaseException:
        client.close()
        raise
    return client


def command_list(_args):
    found = usb.scan()
    enabled = enabled_identities()
    with _connect() as client:
        controllers = client.read_all()
    entries = inventory(controllers, found, enabled)
    return {"ok": True, "devices": [entry for entry, _ in entries]}


def command_set(args):
    if not ID_RE.fullmatch(args.target):
        raise RgbError("bad_request")
    params = {}
    if args.mode is not None:
        params["mode"] = args.mode
    if args.color is not None:
        params["color"] = args.color
    if args.brightness is not None:
        params["brightness"] = args.brightness
    if args.speed is not None:
        params["speed"] = args.speed
    if args.random is not None:
        params["random"] = bool(args.random)
    if not params:
        raise RgbError("bad_request")
    found = usb.scan()
    enabled = enabled_identities()
    with _connect() as client:
        entries = inventory(client.read_all(), found, enabled)
        chosen = [(e, c) for e, c in entries if e["id"] == args.target]
        if len(chosen) != 1:
            raise RgbError("unknown_device")
        entry, controller = chosen[0]
        if not entry["writable"]:
            raise RgbError("blocked", entry["reason"])
        plan = lighting.plan_write(controller, client.version, params)
        client.acks.clear()
        expected = []
        for command, payload in lighting.commands(plan):
            client.send(controller.index, command, payload)
            expected.append((controller.index, command))
        if not client.collect_acks(expected):
            raise RgbError("write_failed")
        after = client.read_controller(controller.index)
        if (after.name, after.serial) != (controller.name, controller.serial):
            raise RgbError("protocol")
        if not lighting.verify(plan, after):
            raise RgbError("write_failed")
    fresh = inventory([after], found, enabled)[0][0]
    return {"ok": True, "device": fresh}


def command_stop(_args):
    try:
        server.control("stop")
    except RgbError:
        pass
    return {"ok": True}


def command_serve(args):
    server.serve(port=args.port, idle=args.idle)


def _percent(value):
    number = int(value)
    if not 0 <= number <= 100:
        raise argparse.ArgumentTypeError("0-100")
    return number


class UsageError(Exception):
    """Argumentos que la línea de órdenes no acepta."""


class _Parser(argparse.ArgumentParser):
    """argparse sin salida propia: un argumento malo es un `bad_request` en JSON.

    Por defecto argparse escribe el uso en stderr y sale con 2 sin dejar JSON
    en stdout; el panel lo tomaría por un fallo al lanzar el proceso. Los
    subanalizadores heredan esta clase.
    """

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("add_help", False)
        super().__init__(*args, **kwargs)

    def error(self, message):
        raise UsageError(message)


def parser():
    top = _Parser(prog="rgb_cli.py", description="Control RGB de swayshell")
    sub = top.add_subparsers(dest="command", required=True)
    sub.add_parser("devices").set_defaults(run=command_devices)
    for name, run in (("enable", command_enable), ("disable", command_disable)):
        item = sub.add_parser(name)
        item.add_argument("target")
        item.set_defaults(run=run)
    sub.add_parser("list").set_defaults(run=command_list)
    item = sub.add_parser("set")
    item.add_argument("target")
    item.add_argument("--mode")
    item.add_argument("--color")
    item.add_argument("--brightness", type=_percent)
    item.add_argument("--speed", type=_percent)
    item.add_argument("--random", type=int, choices=(0, 1))
    item.set_defaults(run=command_set)
    sub.add_parser("stop").set_defaults(run=command_stop)
    item = sub.add_parser("serve")
    item.add_argument("--port", type=int, default=PORT)
    item.add_argument("--idle", type=int, default=server.IDLE_SECONDS)
    item.set_defaults(run=command_serve)
    return top


def main(argv=None):
    try:
        args = parser().parse_args(argv)
    except UsageError:
        # Código 1: el 2 es `no_devices` (EXIT_CODES) y el 3 `busy`.
        emit({"ok": False, "error": "bad_request"})
        return 1
    if args.command == "serve" and not (
        1024 <= args.port <= 65535 and 5 <= args.idle <= 3600
    ):
        emit({"ok": False, "error": "bad_request"})
        return 1
    try:
        result = args.run(args)
    except RgbError as error:
        emit({"ok": False, "error": error.code, "detail": error.detail})
        return EXIT_CODES.get(error.code, 1)
    except OSError:
        emit({"ok": False, "error": "io_error", "detail": ""})
        return 1
    except Exception:  # noqa: BLE001 - un fallo inesperado nunca debe salir como traza; capturarlo en bloque es el propósito
        emit({"ok": False, "error": "internal", "detail": ""})
        return 1
    if result is not None:
        emit(result)
    return 0
