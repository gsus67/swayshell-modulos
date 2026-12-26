# SPDX-License-Identifier: GPL-3.0-or-later
"""Tabla de dispositivos compatibles (espejo de src/devices.hpp).

Para añadir un modelo se añade una fila aquí y otra en src/devices.hpp; una
prueba comprueba que ambas tablas coinciden. La regla udev, el motor y el
panel se derivan de esta tabla.
"""

# id "VID:PID" en minúsculas, nombre, vendor, producto, ancho y alto de lienzo.
DEVICES = (
    {"id": "0416:5302", "name": "Trofeo Vision", "vendor": 0x0416, "product": 0x5302, "width": 1280, "height": 480},
)

UDEV_RULE_FILE = "70-thermalright-lcd.rules"


def find(device_id):
    """Devuelve el modelo con ese id (sin distinguir mayúsculas) o None."""
    wanted = str(device_id).strip().lower()
    return next((device for device in DEVICES if device["id"] == wanted), None)


def udev_rules():
    """Texto de la regla udev: una línea uaccess por modelo de la tabla."""
    lines = ["# thermalright-lcd (swayshell): acceso a la pantalla para el usuario con sesión activa."]
    for device in DEVICES:
        lines.append(f'SUBSYSTEM=="usb", ATTR{{idVendor}}=="{device["vendor"]:04x}", '
                     f'ATTR{{idProduct}}=="{device["product"]:04x}", TAG+="uaccess"')
    return "\n".join(lines) + "\n"
