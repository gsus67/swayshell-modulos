# rgb — iluminación RGB para swayshell

Módulo externo de swayshell para controlar la iluminación RGB de los aparatos
del usuario: lista de dispositivos, modo, color y brillo mediante
[OpenRGB](https://openrgb.org) dentro de una caja de arena, sin red expuesta. El teclado Corsair se maneja con
el Web Hub de Corsair desde un botón del panel.

El módulo se ejecuta como tu usuario; solo el script opcional de la regla udev
de Corsair usa `sudo`, y únicamente si lo lanzas tú. Al cargar el módulo no
se arranca ni se consulta nada: el widget solo es un icono. El trabajo empieza
al abrir el panel o al pulsar un botón, y el módulo no tiene temporizadores
propios con el panel cerrado (el servidor, que lo detiene el panel al cerrarse,
tiene su propio plazo de inactividad, ver «Cómo funciona»).

## Requisitos

Solo paquetes de los repositorios oficiales de Fedora (el módulo **no instala
nada**; swayshell te avisa si faltan):

- `openrgb`
- `bubblewrap`
- `python3`
- `util-linux` (aporta `setpriv`)

## Instalación

```sh
swayshellctl module install ./rgb
swayshellctl module trust rgb
swayshellctl enable rgb
```

El módulo declara los permisos `files`, `process`, `network` y `admin` (el
servidor OpenRGB solo escucha en el `127.0.0.1` privado de su caja de arena; el
módulo lo alcanza por un socket Unix, ver «Seguridad y privacidad»; `admin`
es porque el instalador opcional de la regla del teclado Corsair usa `sudo`,
solo si lo lanzas tú) y viene desactivado por defecto.

## Cómo funciona

1. **Al abrir el panel** se buscan los aparatos leyendo `/sys/class/hidraw` y
   las reglas udev de OpenRGB. No se ejecuta OpenRGB para descubrir.
2. Cada aparato es **opt-in**: hasta que lo activas con su interruptor, el
   módulo no le da acceso. La selección se guarda en
   `~/.config/swayshell-rgb/devices.json`. El número de serie **nunca** se
   guarda en claro: solo su HMAC-SHA-256 con una clave aleatoria propia de tu
   usuario (`~/.config/swayshell-rgb/identity.key`, modo 0600, creada la
   primera vez que se lista un aparato con número de serie). Sin esa clave no
   se puede recuperar el serie probando valores. Si borras la clave, los
   aparatos activados dejan de reconocerse y hay que volver a activarlos. En
   la interfaz cada aparato se identifica con un identificador opaco.
3. Con al menos un aparato activado se arranca el servidor OpenRGB
   (`openrgb --server`) dentro de una caja de arena de bubblewrap con **su
   propio espacio de red**, sin acceso al perfil y con **solo** los nodos
   `hidraw` de los aparatos activados.
4. El servidor se para al cerrar el panel o pulsar «Rescan»; si esa petición
   no llegase, se **para solo tras 120 s de inactividad**. Mientras el panel
   está abierto el plazo se renueva con cada acción.
5. Para escribir, el aparato debe ofrecer un modo **Static** con color y el
   protocolo SDK debe ser ≥ 3. Con esa condición se puede elegir cualquier
   modo salvo «Direct» (que no se ofrece nunca); los ajustes (color, brillo,
   velocidad…) solo se aplican si el modo elegido los admite. No se guarda
   nada en la memoria del aparato. Tras cada escritura se vuelve a leer el
   aparato y se verifica el resultado.

Los aparatos que no ofrecen «Static» con color (por ejemplo, los que solo
exponen «Direct») aparecen en la lista pero sin controles (el motivo se
muestra en el panel).

### Exclusiones

- La pantalla LCD USB `0416:5302` (USBDISPLAY / Trofeo) **nunca** se lista, ni
  se activa ni se controla, ni siquiera si OpenRGB la detectase.
- El teclado Corsair `1b1c:2b0d` (exactamente ese vendedor y producto) no se
  ofrece a OpenRGB: se gestiona con el Web Hub. Otros aparatos Corsair no se
  ven afectados.

## Teclado Corsair (Web Hub)

El panel tiene un botón que abre `https://webhub.corsair.com/` en el navegador
**solo cuando se pulsa**. El navegador necesita permiso WebHID sobre el
dispositivo `hidraw`; se instala una vez con un script aparte:

```sh
bash install-corsair-webhid.sh
```

(en la carpeta instalada del módulo, normalmente
`${XDG_CONFIG_HOME:-$HOME/.config}/swayshell/modules/rgb/`; usa `bash`
porque el instalador no conserva el bit de ejecución.)

> **Aviso de alcance.** La regla usa la etiqueta `uaccess`, que da acceso
> directo al nodo `hidraw` del teclado a **todos los procesos de tu sesión
> gráfica activa**, no solo al navegador: cualquier programa que ejecutes en esa
> sesión podría leer las pulsaciones de teclas de ese teclado y enviarle
> órdenes. Instálala solo si lo aceptas; el script lo repite antes de pedir
> confirmación. Solo afecta al teclado `1b1c:2b0d`.

El script se ejecuta como usuario, muestra la regla y pide confirmación. Usa
`/usr/bin/sudo --` **únicamente** para copiar el archivo
`/etc/udev/rules.d/70-swayshell-rgb-corsair.rules`:

```
SUBSYSTEM=="hidraw", ATTRS{idVendor}=="1b1c", ATTRS{idProduct}=="2b0d", TAG+="uaccess"
```

No recarga udev ni instala paquetes: desconecta y vuelve a conectar el teclado
(o reinicia) para aplicarla. Opción: `--yes` (sin pregunta). La regla solo
cubre el dispositivo exacto `1b1c:2b0d`; el módulo la da por instalada solo
si el archivo contiene esa línea exacta.

Para quitar la regla:

```sh
/usr/bin/sudo -- /usr/bin/rm -- /etc/udev/rules.d/70-swayshell-rgb-corsair.rules
```

## Aparatos sin soporte confirmado

Ningún aparato se ha probado físicamente; las pruebas usan un servidor OpenRGB
simulado. En concreto **no está confirmado**:

- Placa con MSI Mystic Light USB (`1462:7d98`): reconocida por las reglas de
  OpenRGB; el modo «Static» no está verificado y OpenRGB advierte de riesgo
  en algunas placas MSI.
- Teclado Corsair VANGUARD 96 (`1b1c:2b0d`): sin soporte en OpenRGB; solo vía
  Web Hub (la dirección del Web Hub no se ha podido comprobar sin internet).
- Ratón Glorious Model O 2 Wireless (`093a:822a`): solo se reconoce su
  identidad; sin soporte de iluminación confirmado.
- GPU AMD Navi 32 / Sapphire y RAM RGB: no se acceden (RAM exige SMBus, que
  este módulo no usa a propósito).
- Cualquier otro aparato USB o concentrador: solo si OpenRGB lo detecta, expone
  «Static» y lo activas tú.

## Seguridad y privacidad

- Sin telemetría ni conexiones salientes. El servidor OpenRGB (sin
  autenticación) escucha en el `127.0.0.1` de la red privada de su caja de
  arena, que no es alcanzable desde el equipo ni por otros usuarios locales.
  Un pequeño relé dentro de la caja lo publica únicamente por un socket Unix
  (`$XDG_RUNTIME_DIR/swayshell-rgb/sdk/sdk.sock`, modo 0600, carpeta 0700),
  con un máximo de conexiones simultáneas; además el relé comprueba las
  credenciales del cliente (`SO_PEERCRED`) y solo atiende a procesos de tu
  mismo usuario. No se abre ningún puerto TCP en el equipo.
- Los textos que llegan de terceros (nombres de aparatos y de modos que
  informa OpenRGB) se pintan siempre como texto plano
  (`textFormat: Text.PlainText`) y, además, el módulo les quita los caracteres
  de control e invisibles y los acota a 80 caracteres antes de mostrarlos; un
  nombre con marcado, como una etiqueta de imagen con una dirección, se ve
  tal cual y no abre ninguna conexión.
- Al parar, el supervisor solo borra el socket del servidor si es el mismo
  (dispositivo e inodo) que vio aceptar conexiones tras el lanzamiento; un
  archivo que ya estaba ahí o que otro proceso puso después en su lugar se
  conserva. No puede probar que lo creara el hijo (otro proceso de tu usuario
  podría haber publicado ese socket justo entonces) y queda la ventana
  mínima entre la comprobación y el borrado.
- El relé de la caja tampoco borra nada ajeno: en la ruta de su socket solo
  retira un socket Unix huérfano (nadie lo atiende) de una ejecución
  anterior; un archivo cualquiera, un enlace o un socket que alguien atiende
  se dejan intactos y el relé termina con error. Al salir solo borra el
  socket que él mismo creó (mismo dispositivo e inodo), con la misma ventana
  mínima entre la comprobación y el borrado.
- Las señales de parada a los grupos de procesos se envían antes de recoger
  al hijo que los lidera: una vez recogido, su número de grupo podría
  haberse reutilizado por un grupo ajeno de tu usuario.
- Los modos cuyo nombre queda igual tras quitar caracteres invisibles o
  acotarlo a 80 caracteres se distinguen con « (2)», « (3)»…; el nombre
  auténtico conserva su texto, y «Static» y «Direct» se reconocen por el
  nombre saneado, no por esa etiqueta.
- Se ejecuta con `python3 -I -B` (no escribe `__pycache__` en la copia
  instalada).
- Sin enlaces simbólicos; los archivos de configuración se leen sin seguir
  enlaces, sin bloquearse con tuberías (FIFO) ni otros archivos especiales, y
  con límite de tamaño.
- La clave de identidad se crea bajo un bloqueo (`identity.key.lock`, modo
  0600, `flock`): si dos procesos coinciden, ambos terminan usando la misma
  clave, y si el bloqueo no se obtiene en unos segundos el error es explícito.
  No se usan enlaces duros.
- Alcance de la limpieza al morir el supervisor (o el relé), incluso por
  SIGKILL: un guardián propio vigila una tubería cuyo único extremo de
  escritura tiene el supervisor (o el relé); al cerrarse, la sondea cada 0,1 s
  y mata el grupo del hijo (el hijo y los nietos que sigan en ese grupo). Si
  es el propio guardián quien muere de golpe (SIGKILL, falta de memoria), el
  hijo se lanza con `setpriv --pdeathsig KILL` y el núcleo lo mata a él, pero
  no a sus descendientes: de esos se encarga, en producción, la caja de arena
  (`--unshare-pid` y `--die-with-parent`), que además cubre a los que creen su
  propia sesión o grupo. Sin la caja de arena, esos descendientes pueden
  sobrevivir. Queda sin cubrir el instante entre el `fork` con el que el
  guardián lanza al hijo y el `prctl` de `setpriv`. Las señales de parada (SIGTERM, SIGINT, SIGHUP) solo levantan
  una bandera y no interrumpen la limpieza, por muchas que lleguen; SIGKILL no
  se puede manejar y sí la interrumpe.
- El panel lanza el supervisor con `setpriv --pdeathsig TERM`: PDEATHSIG se
  activa antes de que arranque el intérprete y se conserva en el exec, así que
  si muere el panel durante el arranque de Python, los imports o el escaneo
  USB, el supervisor recibe SIGTERM y no deja OpenRGB en marcha (si la señal
  llega justo al lanzarlo, el supervisor lo detecta y lo para). PDEATHSIG está
  ligado al hilo que hizo el `fork`, no al proceso entero: se asume que
  Quickshell lanza el supervisor desde su hilo principal. Queda sin cubrir el
  instante entre el `fork` del panel y el `prctl` de `setpriv`; si el panel
  muriese justo ahí, el supervisor seguiría hasta vencer la inactividad
  (120 s).
- El supervisor usa un bloqueo y un socket de control privados en
  `$XDG_RUNTIME_DIR/swayshell-rgb/` (modo 0600, comprobación de usuario).
  Al parar, el supervisor conserva el bloqueo hasta haber parado a OpenRGB
  (unos 5 s como mucho); un supervisor lanzado justo después, por ejemplo al
  reabrir el panel, espera ese tiempo (hasta 7 s) en lugar de fallar con
  «busy».
- No se copian números de serie ni datos personales: ni en la interfaz ni en
  `devices.json` (solo su HMAC con la clave privada de tu usuario); los
  identificadores mostrados son un hash corto.

## Limitaciones

- No hay detección en caliente: tras conectar o desconectar un aparato pulsa
  «Rescan».
- Solo un color uniforme por aparato (sin efectos por LED).
- Fuera de alcance: sensores, ventiladores, perfiles de energía, instalador de
  paquetes.

## Pruebas

Desde esta carpeta, sin tocar hardware ni el perfil real (usan un `HOME`
temporal y procesos simulados):

```sh
python3 -m unittest
```

Las pruebas de `Job.qml`, `Panel.qml` y `Strings.js` (`tests/test_module.py`)
son una comprobación de forma del código fuente, no de comportamiento: no
ejecutan QML ni JavaScript. Que un lanzamiento fallido se detecte sin esperar
al plazo solo se ve ejecutando el módulo en swayshell.

## Licencia

GPL-3.0-or-later (ver `LICENSE`). Atribuciones en `NOTICE.md`.
