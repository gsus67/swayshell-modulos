# SPDX-License-Identifier: GPL-3.0-or-later
"""Descubrimiento de aparatos USB sin ejecutar OpenRGB.

Recorre /sys/class/hidraw y cruza vendedor/producto con las reglas udev que
instala el paquete de OpenRGB. Solo lee; no abre ningún nodo del dispositivo.
"""

import os
import re
import stat

from .common import IDENTITY_RE, clean_name, device_id, identity_key, usb_identity

# Teclado Corsair VANGUARD 96 (vendedor, producto): se maneja con el Web Hub de
# Corsair, no con OpenRGB. Es el único aparato Corsair que este módulo trata;
# cualquier otro aparato Corsair sigue el camino normal de OpenRGB.
CORSAIR = ("1b1c", "2b0d")
# Regla udev que instala install-corsair-webhid.sh (el script escribe esta
# misma línea; una prueba lo comprueba).
CORSAIR_RULE_PATH = "/etc/udev/rules.d/70-swayshell-rgb-corsair.rules"
CORSAIR_RULE_LINE = (
    f'SUBSYSTEM=="hidraw", ATTRS{{idVendor}}=="{CORSAIR[0]}", ATTRS{{idProduct}}=="{CORSAIR[1]}", TAG+="uaccess"'
)

# Pantalla LCD USB: nunca se lista, se expone ni se controla desde aquí.
EXCLUDED_USB = frozenset({("0416", "5302"), CORSAIR})
EXCLUDED_TEXT = re.compile(r"0416.{0,32}5302|trofeo|usbdisplay", re.IGNORECASE)

RULE_DIRS = (
    "/usr/lib/udev/rules.d",
    "/lib/udev/rules.d",
    "/etc/udev/rules.d",
)
RULE_FILE = "60-openrgb.rules"
MAX_RULES_BYTES = 4 * 1024 * 1024

_VENDOR = re.compile(r"ATTRS?\{idVendor\}==\"([0-9a-fA-F]{4})\"")
_PRODUCT = re.compile(r"ATTRS?\{idProduct\}==\"([0-9a-fA-F]{4})\"")
_TAG = re.compile(r"TAG\+=\"([^\"]{1,128})\"")


def _read_text(path, limit):
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
    except OSError:
        return None
    try:
        # Se comprueba el tipo sobre el descriptor ya abierto: un directorio
        # se abre sin error con O_RDONLY pero fdopen() lo rechaza.
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            os.close(fd)
            return None
        handle = os.fdopen(fd, "rb")
    except OSError:
        try:
            os.close(fd)
        except OSError:
            pass
        return None
    with handle:
        return handle.read(limit).decode("utf-8", "replace")


def parse_rules(text):
    """Devuelve {(vid, pid): nombre} para las reglas con `uaccess`."""
    result = {}
    comment = ""
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("#"):
            comment = clean_name(line.lstrip("# "))
            continue
        vendor, product = _VENDOR.search(line), _PRODUCT.search(line)
        if not vendor or not product:
            continue
        tags = _TAG.findall(line)
        if "uaccess" not in tags:
            continue
        key = (vendor.group(1).lower(), product.group(1).lower())
        other = [tag for tag in tags if tag != "uaccess"]
        name = clean_name(other[0]) if other else comment
        result.setdefault(key, name or "RGB")
    return result


def load_rules(rule_dirs=RULE_DIRS):
    table = {}
    for directory in rule_dirs:
        text = _read_text(os.path.join(directory, RULE_FILE), MAX_RULES_BYTES)
        if text:
            for key, name in parse_rules(text).items():
                table.setdefault(key, name)
    return table


def _read_attr(path):
    text = _read_text(path, 512)
    return text.strip() if text is not None else ""


def _usb_parent(start):
    """Sube desde el nodo hidraw hasta el dispositivo USB (con idVendor)."""
    path = os.path.realpath(start)
    for _ in range(8):
        if os.path.isfile(os.path.join(path, "idVendor")):
            return path
        parent = os.path.dirname(path)
        if parent == path or not parent.startswith("/"):
            break
        path = parent
    return None


def scan(sys_root="/sys", dev_root="/dev", rules=None):
    """Lista los aparatos compatibles detectados, sin duplicar identidades.

    Cada elemento: id, identity, vendor, product, name, nodes, unique.
    `unique` es falso si dos aparatos USB distintos comparten identidad (por
    ejemplo, dos unidades sin número de serie): esos no se exponen. Varios
    nodos hidraw de un mismo aparato USB sí son aceptables.
    """
    rules = load_rules() if rules is None else rules
    class_dir = os.path.join(sys_root, "class", "hidraw")
    try:
        entries = sorted(os.listdir(class_dir))
    except OSError:
        return []
    found = {}
    parents = {}
    key = None
    for entry in entries:
        if not re.fullmatch(r"hidraw[0-9]{1,4}", entry):
            continue
        parent = _usb_parent(os.path.join(class_dir, entry, "device"))
        if parent is None:
            continue
        vendor = _read_attr(os.path.join(parent, "idVendor")).lower()
        product = _read_attr(os.path.join(parent, "idProduct")).lower()
        if not re.fullmatch(r"[0-9a-f]{4}", vendor) or not re.fullmatch(r"[0-9a-f]{4}", product):
            continue
        if (vendor, product) in EXCLUDED_USB:
            continue
        name = rules.get((vendor, product))
        if name is None:
            continue
        serial = _read_attr(os.path.join(parent, "serial"))
        serial = "".join(ch for ch in serial if 32 <= ord(ch) != 127)[:256]
        if serial and key is None:
            key = identity_key()  # solo si hay algún serie que proteger
        identity = usb_identity(vendor, product, serial, key)
        if not IDENTITY_RE.fullmatch(identity):
            continue
        item = found.setdefault(
            identity,
            {
                "id": device_id(identity),
                "identity": identity,
                "vendor": vendor,
                "product": product,
                "name": name,
                "nodes": [],
            },
        )
        item["nodes"].append(os.path.join(dev_root, entry))
        parents.setdefault(identity, set()).add(parent)
    result = []
    for identity, item in found.items():
        item["unique"] = len(parents[identity]) == 1
        result.append(item)
    result.sort(key=lambda item: (item["name"].lower(), item["id"]))
    return result


def corsair_present(sys_root="/sys"):
    """Está conectado el teclado Corsair concreto de este módulo (vendedor y producto)."""
    class_dir = os.path.join(sys_root, "class", "hidraw")
    try:
        entries = sorted(os.listdir(class_dir))
    except OSError:
        return False
    for entry in entries:
        if not re.fullmatch(r"hidraw[0-9]{1,4}", entry):
            continue
        parent = _usb_parent(os.path.join(class_dir, entry, "device"))
        if not parent:
            continue
        vendor = _read_attr(os.path.join(parent, "idVendor")).lower()
        product = _read_attr(os.path.join(parent, "idProduct")).lower()
        if (vendor, product) == CORSAIR:
            return True
    return False


def corsair_rule_installed(path=CORSAIR_RULE_PATH):
    """El archivo de reglas existe y contiene la regla exacta del teclado.

    No basta con que exista un archivo con ese nombre: se comprueba su
    contenido, sin seguir enlaces simbólicos.
    """
    text = _read_text(path, 4096)
    if text is None:
        return False
    return any(line.strip() == CORSAIR_RULE_LINE for line in text.splitlines())


def excluded_metadata(*texts):
    """Verdadero si los metadatos de un controlador apuntan a la pantalla LCD."""
    return any(EXCLUDED_TEXT.search(text or "") for text in texts)
