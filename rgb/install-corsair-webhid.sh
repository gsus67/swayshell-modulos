#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Instala una sola vez la regla udev que permite al navegador (WebHID) hablar
# con el teclado Corsair a través del Web Hub de Corsair.
#
# AVISO DE ALCANCE: la regla usa la etiqueta «uaccess», que da acceso directo
# al nodo hidraw del teclado a TODOS los procesos de tu sesión gráfica activa,
# no solo al navegador. Cualquier programa que ejecutes en esa sesión podría
# leer las pulsaciones de teclas del teclado y enviarle órdenes. El script lo
# repite antes de pedir confirmación.
#
# Solo afecta al dispositivo exacto 1b1c:2b0d (no hay opción para cambiarlo).
# Se ejecuta como tu usuario: bash install-corsair-webhid.sh [--yes]
# Usa /usr/bin/sudo -- únicamente para copiar la regla a /etc/udev/rules.d.
# No recarga udev, no instala paquetes y no toca nada más.
#
# SCOPE WARNING: the rule uses the "uaccess" tag, which gives direct access to
# the keyboard's hidraw node to ALL processes of your active graphical
# session, not only the browser. Any program you run in that session could
# read the keyboard's keystrokes and send it commands. The script repeats this
# before asking for confirmation.
#
# It only affects the exact device 1b1c:2b0d (there is no option to change it).
# Run it once as your user: bash install-corsair-webhid.sh [--yes]
# /usr/bin/sudo -- is used only to copy the rule into /etc/udev/rules.d.

set -euo pipefail
umask 077

RULE_NAME="70-swayshell-rgb-corsair.rules"
RULE_DIR="/etc/udev/rules.d"
VENDOR="1b1c"
PRODUCT="2b0d"
assume_yes=0

case "${LANG:-}" in
    es*) lang="es" ;;
    *) lang="en" ;;
esac

say() {
    # say <es> <en>
    if [ "$lang" = "es" ]; then
        printf '%s\n' "$1"
    else
        printf '%s\n' "$2"
    fi
}

fail() {
    say "Error: $1" "Error: $2" >&2
    exit 1
}

while [ "$#" -gt 0 ]; do
    case "$1" in
        --yes)
            assume_yes=1
            shift
            ;;
        *)
            fail "opción desconocida: $1" "unknown option: $1"
            ;;
    esac
done

if [ "$(id -u)" -eq 0 ]; then
    fail "ejecútalo como tu usuario, no como root." "run it as your user, not as root."
fi

if [ ! -x /usr/bin/sudo ]; then
    fail "falta /usr/bin/sudo." "/usr/bin/sudo is missing."
fi

work="$(mktemp -d)"
cleanup() {
    rm -rf -- "$work"
}
trap cleanup EXIT

rule="$work/$RULE_NAME"
{
    printf '# swayshell rgb: WebHID access to a Corsair keyboard (Corsair Web Hub)\n'
    printf 'SUBSYSTEM=="hidraw", ATTRS{idVendor}=="%s", ATTRS{idProduct}=="%s", TAG+="uaccess"\n' \
        "$VENDOR" "$PRODUCT"
} >"$rule"

say "Se copiará esta regla en $RULE_DIR/$RULE_NAME:" \
    "This rule will be copied to $RULE_DIR/$RULE_NAME:"
cat -- "$rule"

say "AVISO: la etiqueta uaccess da acceso directo al teclado (hidraw) a TODOS los procesos de tu sesión gráfica activa, no solo al navegador: cualquier programa que ejecutes podría leer sus pulsaciones de teclas y enviarle órdenes." \
    "WARNING: the uaccess tag gives direct access to the keyboard (hidraw) to ALL processes of your active graphical session, not only the browser: any program you run could read its keystrokes and send it commands."

if [ "$assume_yes" -ne 1 ]; then
    say "¿Continuar? [s/N] " "Continue? [y/N] " | tr -d '\n'
    # Sin entrada (EOF) read falla: se trata como respuesta vacía, es decir, cancelar.
    read -r answer || answer=""
    case "$answer" in
        s | S | y | Y) ;;
        *)
            say "Cancelado." "Cancelled."
            exit 1
            ;;
    esac
fi

/usr/bin/sudo -- /usr/bin/install -m 0644 -o root -g root -- "$rule" "$RULE_DIR/$RULE_NAME"

say "Regla instalada. Desconecta y vuelve a conectar el teclado (o reinicia) para aplicarla." \
    "Rule installed. Unplug and plug the keyboard again (or reboot) to apply it."
say "Para quitarla: /usr/bin/sudo -- /usr/bin/rm -- $RULE_DIR/$RULE_NAME" \
    "To remove it: /usr/bin/sudo -- /usr/bin/rm -- $RULE_DIR/$RULE_NAME"
