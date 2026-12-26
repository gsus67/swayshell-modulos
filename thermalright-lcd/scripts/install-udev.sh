#!/usr/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Instala UNA VEZ la regla udev que da acceso USB a las pantallas Thermalright
# al usuario con sesión activa (etiqueta uaccess). Es lo único del módulo que
# necesita privilegios; se ejecuta como usuario y solo las órdenes marcadas
# elevan privilegios (con la ruta absoluta de sudo). Para quitar la regla: install-udev.sh --remove
set -euo pipefail

language="${LC_ALL:-${LC_MESSAGES:-${LANG:-}}}"
say() {
    if [[ "$language" == es* ]]; then printf '%s\n' "$1"; else printf '%s\n' "$2"; fi
}

root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
rule="/etc/udev/rules.d/70-thermalright-lcd.rules"

if [[ "$(id -u)" -eq 0 ]]; then
    say "Ejecuta este script como usuario normal; pedirá sudo solo para lo necesario." \
        "Run this script as a regular user; it asks for sudo only where needed."
    exit 1
fi

if [[ $# -eq 1 && "$1" == "--remove" ]]; then
    /usr/bin/sudo -- /usr/bin/rm -f -- "$rule"
    /usr/bin/sudo -- /usr/bin/udevadm control --reload-rules
    say "Regla udev eliminada." "udev rule removed."
    exit 0
fi

if [[ $# -ne 0 ]]; then
    say "Uso: install-udev.sh [--remove]" "Usage: install-udev.sh [--remove]"
    exit 2
fi

work="$(mktemp -d)"
trap 'rm -rf -- "$work"' EXIT
/usr/bin/python3 -I -B "$root/bin/thermalright_lcd.py" udev-rules >"$work/rules"
/usr/bin/python3 -I -B "$root/bin/thermalright_lcd.py" udev-ids >"$work/ids"

say "Se instalará $rule con este contenido:" "This will install $rule with:"
cat -- "$work/rules"

/usr/bin/sudo -- /usr/bin/install -m 0644 -o root -g root -- "$work/rules" "$rule"
/usr/bin/sudo -- /usr/bin/udevadm control --reload-rules
while read -r vendor product; do
    /usr/bin/sudo -- /usr/bin/udevadm trigger --subsystem-match=usb \
        --attr-match=idVendor="$vendor" --attr-match=idProduct="$product" --action=add
done <"$work/ids"

say "Listo. Si la pantalla ya estaba conectada, desconéctala y vuelve a conectarla." \
    "Done. If the screen was already plugged in, unplug it and plug it back in."
