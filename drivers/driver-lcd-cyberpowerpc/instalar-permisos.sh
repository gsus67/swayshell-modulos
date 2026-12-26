#!/usr/bin/env bash
# Paso de sistema, una sola vez: permiso USB (uaccess) para la pantalla 5131:2007 y,
# solo en la placa ASRock B840M-C, el módulo nct6775 para leer el ventilador de la CPU.
# Ejecútalo como tu usuario en una terminal: usa /usr/bin/sudo solo para esos pasos.
# One-time system step: USB access (uaccess) for the 5131:2007 display and, only on the
# ASRock B840M-C board, the nct6775 module. Run it as your user in a terminal.
# Ejecútalo desde la copia autorizada del módulo (el panel y el README dan la orden exacta), no
# desde la copia editable de la carpeta de configuración: usa sudo. Él mismo lo comprueba antes de
# hacer nada: se niega si no es la copia autorizada por swayshell o si esa copia fue editada.
# Run it from the trusted copy of the module (the panel and the README give the exact command),
# not from the editable copy in the configuration folder: it uses sudo. It checks this itself before
# doing anything: it refuses unless it is the copy swayshell authorized, unedited.
set -euo pipefail

say() {
  if [[ "${LC_ALL:-${LC_MESSAGES:-${LANG:-}}}" == en* ]]; then printf '%s\n' "$2"; else printf '%s\n' "$1"; fi
}

if (( EUID == 0 )); then
  say 'Ejecútalo como tu usuario, no como root: él pedirá sudo solo donde haga falta.' \
      'Run it as your user, not as root: it asks for sudo only where needed.' >&2
  exit 1
fi
#>>> comprobación de la copia autorizada / trusted-copy check (el mismo bloque en los dos scripts; una prueba lo vigila)
# Antes de cualquier python o sudo: esta carpeta debe ser la copia que swayshell autorizó, sin editar.
# Before any python or sudo: this folder must be the copy swayshell authorized, unedited.
unset CDPATH

deny() {
  say "$1" "$2" >&2
  exit 1
}

# be BYTES NUMBER: writes NUMBER as BYTES big-endian bytes (the integers of the fingerprint).
be() {
  local value=$(( $2 )) format='' byte i
  for (( i = $1 - 1; i >= 0; i-- )); do
    printf -v byte '%02x' $(( (value >> (8 * i)) & 255 ))
    format+="\\x$byte"
  done
  # shellcheck disable=SC2059
  printf "$format"
}

# The fingerprint swayshell records (read_tree in pantalla_disipador.py): for every file, in the order
# of its path components, the name length (4 bytes), the name, the size (8 bytes) and the content.
# Anything that is not a plain file or folder makes the copy different.
tree_stream() {
  local directory=$1 name file size length total=0
  /usr/bin/find "$directory" -mindepth 1 -printf '%P\0' | /usr/bin/tr '/' '\001' \
    | LC_ALL=C /usr/bin/sort -z | /usr/bin/tr '\001' '/' \
    | while IFS= read -r -d '' name; do
      case $name in
        .source.json | .source.json/* | .git | .git/* | */.git | */.git/*) continue ;;
      esac
      file=$directory/$name
      if [[ -L $file ]]; then exit 1; fi
      if [[ -d $file ]]; then continue; fi
      if [[ ! -f $file ]]; then exit 1; fi
      size=$(/usr/bin/stat -c '%s' -- "$file")
      length=$(printf '%s' "$name" | /usr/bin/wc -c)
      total=$(( total + size ))
      if (( total > 5242880 )); then exit 1; fi
      be 4 "$length"
      printf '%s' "$name"
      be 8 "$size"
      /usr/bin/cat -- "$file"
    done
}

# "bash <script>" from this very folder has no slash in BASH_SOURCE: use "." then.
source_path=${BASH_SOURCE[0]}
case $source_path in
  */*) script_dir=${source_path%/*} ;;
  *) script_dir=. ;;
esac
here=$(cd -- "${script_dir:-/}" && pwd -P)
script_name=${source_path##*/}

if [[ ${XDG_STATE_HOME:-} == /* ]]; then
  state_home=$XDG_STATE_HOME
elif [[ ${HOME:-} == /* ]]; then
  state_home=$HOME/.local/state
else
  state_home=
fi
trust_root=$state_home/swayshell/module-trust
record=$trust_root/driver-lcd-cyberpowerpc.json
authorized=
if [[ -n $state_home && ! -L $trust_root && ! -L $record && -f $record ]]; then
  mode=$(/usr/bin/stat -c '%a' -- "$record")
  size=$(/usr/bin/stat -c '%s' -- "$record")
  if [[ $mode == 600 && $size =~ ^[0-9]+$ ]] && (( size <= 65536 )); then
    content=$(<"$record")
    without_key=${content//\"sha256\"/}
    pattern='"sha256"[[:space:]]*:[[:space:]]*"([0-9a-f]{64})"'
    if (( ${#content} - ${#without_key} == 8 )) && [[ $content =~ $pattern ]]; then
      authorized=${BASH_REMATCH[1]}
    fi
  fi
fi
trusted=$trust_root/code/driver-lcd-cyberpowerpc/$authorized
if [[ -z $authorized || -L $trust_root/code || -L $trust_root/code/driver-lcd-cyberpowerpc || -L $trusted || ! -d $trusted ]]; then
  deny 'Esta copia del módulo no está autorizada por swayshell (falta el registro o no es válido, o falta la copia autorizada). No se ha ejecutado nada.' \
       'This copy of the module is not authorized by swayshell (the record is missing or invalid, or the trusted copy is missing). Nothing was run.'
fi
trusted=$(cd -P -- "$trusted" && pwd -P) || deny 'No se puede leer la copia autorizada del módulo. No se ha ejecutado nada.' \
                                                 'The trusted copy of the module cannot be read. Nothing was run.'
if [[ $here != "$trusted" ]]; then
  printf -v run_command 'bash %q' "$trusted/$script_name"
  deny "Este script no se ejecuta desde la copia autorizada del módulo (la que carga swayshell). No se ha ejecutado nada; usa: $run_command" \
       "This script is not running from the trusted copy of the module (the one swayshell loads). Nothing was run; use: $run_command"
fi
if ! digest=$(tree_stream "$here" | /usr/bin/sha256sum) || [[ ${digest%% *} != "$authorized" ]]; then
  deny 'La copia autorizada del módulo ha sido modificada: no coincide con el registro de swayshell. No se ha ejecutado nada.' \
       'The trusted copy of the module has been modified: it does not match the swayshell record. Nothing was run.'
fi
#<<< fin de la comprobación / end of the check

if [[ ! -t 0 ]]; then
  say 'Hace falta una terminal para escribir la contraseña de sudo.' \
      'A terminal is needed to type the sudo password.' >&2
  exit 1
fi

rule_file=/etc/udev/rules.d/70-driver-lcd-cyberpowerpc-5131.rules
modules_file=/etc/modules-load.d/driver-lcd-cyberpowerpc-5131.conf
rule='SUBSYSTEM=="hidraw", ATTRS{idVendor}=="5131", ATTRS{idProduct}=="2007", TAG+="uaccess"'

temporary=$(/usr/bin/mktemp)
trap '/usr/bin/rm -f -- "$temporary"' EXIT

printf '%s\n' "$rule" > "$temporary"
/usr/bin/sudo -- /usr/bin/install -o root -g root -m 0644 -- "$temporary" "$rule_file"
/usr/bin/sudo -- /usr/bin/udevadm control --reload-rules
/usr/bin/sudo -- /usr/bin/udevadm trigger --subsystem-match=hidraw

# Only the board whose CPU fan header was measured; keep in sync with CPU_FAN_HEADERS in cooler_lcd/sensors.py.
vendor=
board=
{ read -r vendor < /sys/class/dmi/id/board_vendor; } 2>/dev/null || true
{ read -r board < /sys/class/dmi/id/board_name; } 2>/dev/null || true
if [[ "$vendor" == 'ASRock' && "$board" == 'B840M-C' ]]; then
  printf '%s\n' 'nct6775' > "$temporary"
  /usr/bin/sudo -- /usr/bin/install -o root -g root -m 0644 -- "$temporary" "$modules_file"
  if ! /usr/bin/sudo -- /usr/sbin/modprobe nct6775; then
    say 'No se pudo cargar nct6775 ahora (se reintentará al arrancar). No se instala ningún paquete por su cuenta.' \
        'Could not load nct6775 now (it will be retried at boot). No package is installed on its own.' >&2
  fi
fi

say 'Permiso de la pantalla configurado. Si sigue sin permiso, desconecta y vuelve a conectar el USB.' \
    'Display access configured. If permission is still denied, unplug and replug the USB cable.'
