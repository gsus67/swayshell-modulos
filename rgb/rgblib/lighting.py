# SPDX-License-Identifier: GPL-3.0-or-later
"""Lectura y escritura de iluminación sobre controladores del SDK.

La escritura sigue una regla estricta: solo parámetros que el modo admite,
nunca el modo «Direct» y nunca la orden de guardar en el aparato.
"""

import re

from .common import RgbError
from .sdk import (
    CMD_UPDATE_LEDS,
    CMD_UPDATE_MODE,
    FLAG_BRIGHTNESS,
    FLAG_MODE_COLOR,
    FLAG_PER_LED,
    FLAG_RANDOM,
    FLAG_SPEED,
    half,
    word,
)

COLOR_RE = re.compile(r"#[0-9a-fA-F]{6}")


def mode_range(percent, minimum, maximum):
    return (minimum * (100 - percent) + maximum * percent + 50) // 100


def mode_percent(value, minimum, maximum):
    if minimum == maximum:
        return 100
    value = max(min(minimum, maximum), min(max(minimum, maximum), value))
    distance = abs(value - minimum)
    span = abs(maximum - minimum)
    return (distance * 100 + span // 2) // span


def hex_color(packed):
    return "#%02x%02x%02x" % (packed & 255, (packed >> 8) & 255, (packed >> 16) & 255)


def modes(controller):
    return [mode.describe() for mode in controller.modes if not mode.is_direct]


def read(controller):
    """Estado actual del modo activo, o None si no hay un color uniforme."""
    if controller.active >= len(controller.modes):
        return None
    mode = controller.modes[controller.active]
    values = mode.colors if mode.color_mode == 2 else controller.colors
    uniform = bool(values) and all(value == values[0] for value in values)
    if mode.single_color and mode.color_mode != 3 and not uniform:
        return None
    first = values[0] if uniform else 0
    native = bool(mode.flags & FLAG_BRIGHTNESS)
    return {
        "mode": mode.label,
        "color": hex_color(first),
        "brightness": mode_percent(mode.brightness, mode.brightness_min, mode.brightness_max)
        if native
        else 100,
        "brightness_emulated": not native,
        "speed": mode_percent(mode.speed, mode.speed_min, mode.speed_max)
        if mode.flags & FLAG_SPEED
        else None,
        "random": mode.color_mode == 3,
    }


def writable(controller, protocol):
    return protocol >= 3 and controller.static_mode() >= 0


def _percent(params, key):
    value = params.get(key)
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 100:
        raise RgbError("bad_request")
    return value


class Plan:
    def __init__(self, index, mode, mode_payload, led_payload, color):
        self.index = index
        self.mode = mode
        self.mode_payload = mode_payload
        self.led_payload = led_payload
        self.color = color
        self.native_brightness = None


def plan_write(controller, protocol, params):
    """Prepara los paquetes de escritura o lanza RgbError sin enviar nada."""
    allowed = {"mode", "color", "brightness", "speed", "random"}
    if not set(params) <= allowed:
        raise RgbError("bad_request")
    if not writable(controller, protocol):
        raise RgbError("blocked")
    current = read(controller) or {}
    index = controller.active
    if "mode" in params:
        wanted = params["mode"]
        index = -1
        if isinstance(wanted, str):
            for position, mode in enumerate(controller.modes):
                if not mode.is_direct and mode.label == wanted:
                    index = position
                    break
    elif controller.modes[index].is_direct:
        index = controller.static_mode()
    if index < 0:
        raise RgbError("bad_mode")
    mode = controller.modes[index].copy()
    if (
        ("color" in params and not mode.single_color)
        or ("speed" in params and not mode.flags & FLAG_SPEED)
        or ("random" in params and not mode.flags & FLAG_RANDOM)
    ):
        raise RgbError("unsupported_parameter")
    native = bool(mode.flags & FLAG_BRIGHTNESS)
    changed = index != controller.active
    brightness = _percent(params, "brightness") if "brightness" in params else current.get(
        "brightness", 100
    )
    if "brightness" in params and not native and not mode.single_color:
        raise RgbError("unsupported_parameter")
    if "brightness" in params and not native and "color" not in params:
        raise RgbError("color_required")
    if native and ("brightness" in params or changed):
        mode.brightness = mode_range(brightness, mode.brightness_min, mode.brightness_max)
    if mode.flags & FLAG_SPEED and ("speed" in params or changed):
        if "speed" in params:
            speed = _percent(params, "speed")
        else:
            # `read` da None cuando el modo activo no tiene velocidad (por
            # ejemplo «Direct»): entonces se conserva la velocidad del modo nuevo.
            speed = current.get("speed")
            if speed is None:
                speed = mode_percent(mode.speed, mode.speed_min, mode.speed_max)
        mode.speed = mode_range(speed, mode.speed_min, mode.speed_max)
    random = False
    if mode.flags & FLAG_RANDOM:
        value = params.get("random", current.get("random", False))
        if not isinstance(value, bool):
            raise RgbError("bad_request")
        random = value
    mode.color_mode = (
        3
        if random
        else 1
        if mode.flags & FLAG_PER_LED
        else 2
        if mode.flags & FLAG_MODE_COLOR
        else 0
    )
    color = params.get("color")
    if color is None and mode.color_mode == 2 and changed:
        color = current.get("color")
    leds = b""
    written = ""
    if color is not None:
        if not isinstance(color, str) or not COLOR_RE.fullmatch(color):
            raise RgbError("bad_request")
        rgb = int(color[1:], 16)

        def component(shift):
            value = (rgb >> shift) & 255
            return value if native else (value * brightness + 50) // 100

        packed = component(16) | (component(8) << 8) | (component(0) << 16)
        if mode.color_mode == 1:
            if not controller.colors:
                raise RgbError("unsupported_parameter")
            mode.colors = []
            body = half(len(controller.colors)) + b"".join(
                word(packed) for _ in controller.colors
            )
            leds = word(len(body) + 4) + body
        elif mode.color_mode == 2:
            count = max(1, mode.colors_min)
            if count > mode.colors_max:
                raise RgbError("unsupported_parameter")
            mode.colors = [packed] * count
        if not random:
            written = hex_color(packed)
    body = word(index) + mode.encode(protocol)
    plan = Plan(index, mode, word(len(body) + 4) + body, leds, written)
    plan.native_brightness = mode.brightness if native else None
    return plan


def commands(plan):
    """Paquetes (orden, carga) que componen la escritura."""
    result = [(CMD_UPDATE_MODE, plan.mode_payload)]
    if plan.led_payload:
        result.append((CMD_UPDATE_LEDS, plan.led_payload))
    return result


def verify(plan, controller):
    """Comprueba que el aparato aplicó lo pedido."""
    if controller.active >= len(controller.modes) or controller.active != plan.index:
        return False
    actual = controller.modes[controller.active]
    wanted = plan.mode
    state = read(controller)
    if state is None and not wanted.color_mode == 3:
        return False
    if plan.color and (state is None or state["color"] != plan.color):
        return False
    if plan.native_brightness is not None and actual.brightness != plan.native_brightness:
        return False
    return (
        actual.speed == wanted.speed
        and actual.color_mode == wanted.color_mode
        and actual.colors == wanted.colors
    )
