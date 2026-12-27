# Driver LCD del disipador CyberPowerPC (cooler LCD, USB 5131:2007)

Módulo externo de swayshell con identificador `driver-lcd-cyberpowerpc`.

Muestra en la barra si el servicio del driver LCD CyberPowerPC está activo y permite
activarlo o desactivarlo desde un panel. El servicio envía a la pantalla USB `5131:2007`
la temperatura y la carga de la CPU y, si están disponibles, datos de la GPU: AMD (`amdgpu`)
e Intel (`i915`, `xe`) por sysfs, y NVIDIA solo si ya existe `/usr/bin/nvidia-smi`.

Solo Sway y los repositorios oficiales de Fedora. Sin red y sin telemetría.

## Requisitos

- Fedora con Sway y swayshell 0.1.122 o posterior. El manifiesto declara `"kind": "driver"` y
  las versiones anteriores de swayshell rechazan esa clave.
- Paquetes de los repositorios oficiales: `python3` y `systemd` (ya vienen instalados).
- Opcional: si existe `/usr/bin/nvidia-smi` se lee la GPU NVIDIA. El módulo no lo necesita,
  no lo declara como paquete y no pide instalar nada de repositorios de terceros.

## Instalación

Desde la raíz del repositorio `swayshell-modulos` (la carpeta del módulo es `drivers/driver-lcd-cyberpowerpc/`):

```
swayshellctl module install ./drivers/driver-lcd-cyberpowerpc
swayshellctl module trust driver-lcd-cyberpowerpc
swayshellctl enable driver-lcd-cyberpowerpc
```

El permiso USB se concede una sola vez, desde una terminal, con un script aparte que pide
`sudo` solo para los pasos de sistema. Ese script se ejecuta desde la **copia autorizada** del
módulo, la que swayshell carga en la barra, y no desde la copia editable de tu carpeta de
configuración:

```
bash "${XDG_STATE_HOME:-$HOME/.local/state}/swayshell/module-trust/code/driver-lcd-cyberpowerpc/<sha256>/instalar-permisos.sh"
```

`<sha256>` es la huella que mostró `swayshellctl module trust` (es también el valor `sha256` del
registro `${XDG_STATE_HOME:-$HOME/.local/state}/swayshell/module-trust/driver-lcd-cyberpowerpc.json`).
El panel muestra esta orden ya con la ruta real cuando falta el permiso; cópiala de ahí.

¿Por qué no la copia de `${XDG_CONFIG_HOME:-$HOME/.config}/swayshell/modules/driver-lcd-cyberpowerpc`?
Porque el script llama a `sudo`, y esa copia se puede editar a mano después de autorizarla: el
lanzador la rechaza (ver «Seguridad»), pero un script de shell que ya estás ejecutando como tú
no pasa por esa comprobación. La copia autorizada es la que swayshell verificó.

Los dos scripts (`instalar-permisos.sh` y `desinstalar-permisos.sh`) lo comprueban ellos mismos
antes de ejecutar nada (antes de cualquier `python3` y de cualquier `sudo`), solo con `bash` y
herramientas del sistema: leen el registro de autorización (archivo normal, no enlace, modo
0600, de hasta 64 KiB), exigen que su carpeta sea
`module-trust/code/driver-lcd-cyberpowerpc/<sha256 del registro>` (sin enlaces simbólicos en
`module-trust`, en `code`, en `code/driver-lcd-cyberpowerpc` ni en la carpeta final) y calculan la
misma huella que swayshell sobre esa carpeta. Si se ejecutan desde la copia editable, desde otra copia o desde la
autorizada con algún archivo editado, se niegan con un mensaje (y, si procede, con la orden
correcta) y no ejecutan nada.

(Aquí y en el resto del documento, `${XDG_CONFIG_HOME:-$HOME/.config}` y
`${XDG_STATE_HOME:-$HOME/.local/state}` son las carpetas que swayshell usa; si no defines esas
variables, se usan `.config` y `.local/state` dentro de tu carpeta personal. El módulo y los
scripts solo aceptan esas variables si son rutas absolutas: con una ruta relativa las ignoran y
usan también `.config` y `.local/state`. Si tu variable fuera relativa, sustituye la expresión por
la ruta real, o corrígela, antes de copiar una orden.)

El script:

- crea la regla udev `/etc/udev/rules.d/70-driver-lcd-cyberpowerpc-5131.rules`, que da acceso
  (`uaccess`) únicamente al dispositivo `5131:2007` para el usuario con sesión activa (la misma
  línea está en el módulo como `70-driver-lcd-cyberpowerpc-5131.rules`, y una prueba vigila que coincidan);
- solo en la placa ASRock B840M-C (comprobada en `/sys/class/dmi/id`), carga `nct6775` y lo
  deja en `/etc/modules-load.d/driver-lcd-cyberpowerpc-5131.conf` para leer el ventilador de la CPU.

No instala paquetes ni toca SELinux, firewalld ni Polkit, y se niega a ejecutarse como root
o sin terminal.

## Uso

Al cargarse, el widget no ejecuta nada ni consulta nada: muestra «sin comprobar». Al abrir el
panel (clic en el widget) se comprueba una vez el estado del servicio y de la pantalla. Desde
el panel:

- **Activar servicio**: instala y arranca el servicio de usuario `driver-lcd-cyberpowerpc.service`.
- **Desactivar servicio**: lo para y elimina su unidad.
- **Comprobar de nuevo**: repite la comprobación.

Nada se activa ni se consulta por su cuenta. El widget refleja la última comprobación hecha.
Los textos están en español e inglés según el idioma de swayshell.

## Desinstalación

Hazlo **antes** de quitar o actualizar el módulo: swayshell revoca la autorización al
actualizarlo, pero un servicio ya en marcha no se detiene solo.

1. Desactiva el servicio desde el panel (o deja que lo haga el script del paso siguiente).
2. Quita el permiso y la carga de `nct6775`, también desde la **copia autorizada** (ver
   «Instalación»):

   ```
   bash "${XDG_STATE_HOME:-$HOME/.local/state}/swayshell/module-trust/code/driver-lcd-cyberpowerpc/<sha256>/desinstalar-permisos.sh"
   ```

   El script también desactiva el servicio de usuario (con la orden `desactivar`, que importa el
   paquete desde el disco sin comprobarlo para poder funcionar tras una revocación; por eso no
   debe lanzarse desde una copia editable) y llama a `sudo` solo si hay algo que quitar.
   `nct6775` sigue cargado hasta el siguiente reinicio, y el acceso a la pantalla ya concedido
   puede durar hasta que desconectes el USB o reinicies. Si no puede quitar el servicio de
   usuario, quita igualmente la regla udev y la carga de `nct6775`, pero termina con código 1 y
   el mensaje «Desinstalación incompleta»: en ese caso sigue los pasos manuales de la sección
   siguiente («Si ya quitaste el módulo sin desinstalar antes») para retirar el servicio.
3. Deshabilita y quita el módulo con `swayshellctl`:

   ```
   swayshellctl disable driver-lcd-cyberpowerpc
   swayshellctl module remove driver-lcd-cyberpowerpc
   ```

### Si ya quitaste el módulo sin desinstalar antes

`swayshellctl module remove` borra el registro de autorización, así que después
`desinstalar-permisos.sh` se niega a ejecutarse (no hay copia autorizada que verificar) y no
quita nada. Lo que el módulo dejó en tu sistema se quita a mano, con estas órdenes (el primer
bloque como tu usuario; el segundo, con `sudo`):

```
systemctl --user disable --now driver-lcd-cyberpowerpc.service
case "$XDG_CONFIG_HOME" in /*) base=$XDG_CONFIG_HOME ;; *) base=$HOME/.config ;; esac
rm -f "$base/systemd/user/driver-lcd-cyberpowerpc.service"
systemctl --user daemon-reload
```

La carpeta de configuración sigue la misma regla que el módulo: `XDG_CONFIG_HOME` solo vale si es una
ruta absoluta; si está vacía o es relativa se usa `.config` dentro de tu carpeta personal.

```
sudo rm -f /etc/udev/rules.d/70-driver-lcd-cyberpowerpc-5131.rules /etc/modules-load.d/driver-lcd-cyberpowerpc-5131.conf
sudo udevadm control --reload-rules
sudo udevadm trigger --subsystem-match=hidraw
```

Son los mismos archivos que quita el script. Si no existen, no pasa nada (`rm -f`). `nct6775`
sigue cargado hasta el siguiente reinicio.

### Actualizar

Desactiva el servicio (paso 1) y actualiza el módulo con
`swayshellctl module update driver-lcd-cyberpowerpc` (o ejecuta `swayshellctl module install` con la
versión nueva). Después vuelve a autorizarlo con `swayshellctl module trust driver-lcd-cyberpowerpc`,
actívalo con `swayshellctl enable driver-lcd-cyberpowerpc` y pulsa de nuevo «Activar servicio».

## Seguridad

- El servicio nunca corre como root: el programa se niega a arrancar con `euid` 0.
- La unidad se genera solo al activar, con `ExecStart=/usr/bin/python3 -I -B …` apuntando a
  `${XDG_CONFIG_HOME:-$HOME/.config}/swayshell/modules/driver-lcd-cyberpowerpc` y con
  endurecimiento (`NoNewPrivileges`,
  `ProtectSystem=strict`, `ProtectHome=read-only`, `ProtectProc=invisible`, `PrivateTmp`,
  `PrivateNetwork`, solo sockets `AF_UNIX`, `MemoryDenyWriteExecute`,
  `SystemCallFilter=@system-service`, `CapabilityBoundingSet=` vacío, etc.).
- La comprobación de la autorización la hace el lanzador (`driver_lcd.py`), que usa solo
  la biblioteca estándar y la hace **antes de importar nada del paquete** `cooler_lcd`. Lee el
  registro de autorización de swayshell (archivo regular con modo 0600, sin enlaces) y compara
  su huella SHA-256 con la de toda la copia instalada. Lo hace en las dos órdenes que ponen el
  servicio en marcha: `servicio` (cada vez que arranca) y `activar` (antes de escribir la
  unidad). Si el registro falta, no es válido o la copia de
  `${XDG_CONFIG_HOME:-$HOME/.config}` ha sido editada a mano (cualquier archivo, también los del
  paquete), se niega sin ejecutar una sola línea de la copia editada: `servicio` termina con
  estado 3 y systemd no lo reintenta (`RestartPreventExitStatus=3`); `activar` no escribe la
  unidad.
- Lo que se comprueba es lo que se ejecuta: el lanzador lee cada archivo del módulo una sola
  vez, calcula la huella con esos bytes y, en `servicio` y `activar`, importa el paquete
  `cooler_lcd` desde esos mismos bytes (un importador propio, sin volver a abrir los archivos y
  sin escribir bytecode). Así no hay hueco entre comprobar y cargar: una edición hecha en el
  disco después de la comprobación no se ejecuta, y un archivo añadido después no se puede
  importar.
- `estado` y `desactivar` no exigen autorización (tienen que funcionar después de que swayshell
  la revoque, p. ej. para desactivar el servicio) y por eso importan el paquete desde el disco
  sin comprobarlo. Una copia editable puede ejecutarse con ellas; por eso los scripts con
  `sudo` se ejecutan desde la copia autorizada (ver «Instalación»), no desde la de
  `${XDG_CONFIG_HOME:-$HOME/.config}`, y se niegan a ejecutarse desde cualquier otra (la
  comprobación está en los propios scripts). No existe una orden que importe el paquete sin
  comprobarlo salvo esas dos.
- La unidad lleva `ConditionPathExists=` sobre el registro de autorización de swayshell
  (`${XDG_STATE_HOME:-$HOME/.local/state}/swayshell/module-trust/driver-lcd-cyberpowerpc.json`): si
  actualizas, cambias o quitas el módulo, swayshell lo revoca y el servicio ya no arranca en el
  siguiente inicio de sesión. Esa misma ruta, calculada al activar, va fijada en la unidad como
  argumento de `servicio`, de modo que el servicio lee exactamente el registro que systemd
  comprobó aunque su propio entorno tenga otro `XDG_STATE_HOME`. Un servicio que ya está en
  marcha no se detiene solo: desactívalo antes (ver «Desinstalación»).
- Límite conocido: el propio lanzador forma parte de la copia, así que esta comprobación no
  protege de quien pueda reescribir el lanzador y el registro a la vez; sí protege de ediciones
  accidentales, parciales o de cualquier otro archivo del módulo. Tampoco protege a `estado` ni
  a `desactivar` (ver arriba).
- No hay enlaces simbólicos ni `__pycache__` en el módulo (`-B` evita crearlos al ejecutarlo).
- El panel solo pide la acción; la ejecuta el widget con una ruta fija, sin shell, de modo que
  cerrar el panel no corta una acción en curso. Todos los textos se pintan como texto plano.

## Pruebas

Desde esta carpeta, sin tocar hardware ni el perfil real (usan un HOME temporal y subprocesos
simulados):

```
python3 -B -m unittest
```

Usa `-B`: un `__pycache__` dentro del módulo cambiaría su huella, y la copia instalada dejaría
de coincidir con la autorizada. Borra también `__pycache__` y cachés de herramientas (por
ejemplo `.ruff_cache`) antes de ejecutar `swayshellctl module install`.

Requisito de las pruebas: Node.js (`/usr/bin/node`, paquete `nodejs` de Fedora). Las pruebas
del comportamiento de los textos, del estado del panel y del ciclo de vida del ayudante
(`Textos.js`, `Estado.js`, `Lanzador.js`) se ejecutan con él y **fallan si falta**; nunca se saltan.
Es un requisito solo de las pruebas: el módulo no lo necesita para funcionar y no figura en
`module.json`.

## Licencia

GPL-3.0-or-later (`LICENSE`). Atribuciones en `NOTICE.md`. Los nombres de productos y
fabricantes citados (por ejemplo ASRock o NVIDIA) pertenecen a sus propietarios y se usan solo
para identificar hardware compatible; este módulo no está afiliado a ellos.
