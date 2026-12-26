# Thermalright LCD (módulo externo de swayshell)

Controla pantallas LCD USB de Thermalright desde el panel de swayshell. Hoy
admite el **Trofeo Vision** (USB `0416:5302`, 1280×480). Otro modelo con el
mismo protocolo se añade con una fila en una tabla de dispositivos; los diseños
siguen dibujándose en un lienzo fijo de 1280×480 (ver «Añadir un modelo»).

Licencia GPL-3.0-or-later (ver `LICENSE` y `NOTICE.md`).

## Qué hace

- Dibuja en la pantalla diez diseños: Focus, Terminal, Rings, Dots, Gauges,
  Clock, Matrix, swayshell, Métricas FX y Picture FX. Además admite temas
  propios en JSON (ver `examples/mi-tema.json`).
- Cuatro visualizadores de audio: barras, onda, anillos y partículas
  (necesitan `parec` de PulseAudio/PipeWire).
- Brillo, giro (0/90/180/270°), fotogramas por segundo (automático o fijo),
  reloj de 12 o 24 h, superposición de métricas y modo juego.
- Reconexión automática del motor si se desconecta la pantalla, y botón de
  reconexión manual en el panel.
- Colores: el panel envía a la pantalla los colores del tema de swayshell.
- Imagen en bloques (Picture FX): convierte una imagen en arte de puntos
  braille con código propio del módulo. El logotipo de «swayshell» puede
  sustituirse con tu propio arte en `~/.local/state/thermalright-lcd/logo.txt`.

## Instalación

```sh
swayshellctl module install ./thermalright-lcd
swayshellctl module trust thermalright-lcd
swayshellctl enable thermalright-lcd
```

Al cargarse, el módulo **no arranca ni consulta nada**. Todo ocurre al abrir el
panel o por una acción explícita tuya, y con el panel cerrado no hay
temporizadores. Todo corre como tu usuario; nada como root.

## Acciones explícitas (pestaña «Sistema» del panel)

1. **Compilar el motor.** Necesita `gcc-c++`, `pkgconf-pkg-config`,
   `qt6-qtbase-devel` y `libusb1-devel` de los repositorios de Fedora. El
   módulo no instala paquetes. Los visualizadores de audio usan `/usr/bin/parec` y
   `/usr/bin/pactl` (paquete `pulseaudio-utils`, opcional; el servicio no los
   busca en el PATH, igual que `/usr/bin/systemctl`). Para elegir imágenes WebP o SVG como tema o en
   Picture FX hacen falta además `qt6-qtimageformats` y `qt6-qtsvg`
   (opcionales; sin ellos esos formatos se rechazan con un aviso). El binario se deja en
   `~/.cache/swayshell/thermalright-lcd/`, fuera de la copia instalada.
2. **Activar el servicio de usuario** `swayshell-thermalright-lcd`
   (`~/.config/systemd/user/`). Solo se activa cuando lo pides; «Desactivar»
   lo quita.
3. **Regla udev (una sola vez).** Da acceso USB al usuario con sesión activa
   (etiqueta `uaccess`). Es lo único que usa privilegios, mediante
   `/usr/bin/sudo --`:

   ```sh
   bash scripts/install-udev.sh            # instalar
   bash scripts/install-udev.sh --remove   # quitar
   ```

   (la ruta completa del script aparece en el panel).

También puede usarse desde la terminal:
`python3 -I -B bin/thermalright_lcd.py system` (estado), `build`,
`service-enable`, `service-disable`, `reconnect`, `cmd <orden> [args]`.

## Métricas

Funcionan sin root: temperatura y carga de CPU (`coretemp`, `k10temp`,
`/proc`), memoria, frecuencia, GPU con `amdgpu`, `nouveau`, `i915` o `xe`
(hwmon), temperatura de módulos DDR5 (`spd5118`/`jc42`), fuentes Corsair
(`corsairpsu`), batería y la estimación de consumo configurable.

Quedan **fuera** porque exigen root o paquetes que no están en los
repositorios oficiales de Fedora:

- Consumo de CPU por RAPL cuando el contador es solo de root: solo se muestra
  si el núcleo deja leerlo como usuario.
- Métricas de GPU NVIDIA (temperatura, carga, consumo, VRAM): la biblioteca de
  gestión que los expone la aporta el controlador propietario, que no está en
  los repositorios oficiales.
- Vigilancia de suspensión/reanudación: el motor reintenta la conexión cada
  pocos segundos y existe el botón de reconexión.

## Pruebas

Desde esta carpeta, sin necesitar el panel ni tocar tu perfil (usan un HOME
temporal y subprocesos simulados):

```sh
python3 scripts/run-tests.py
```

El lanzador se relanza solo con `-I -B` y fija `sys.dont_write_bytecode` antes de
importar nada, así que no hay que acordarse de ninguna opción (acepta las de
`unittest discover`, por ejemplo `-p test_manifest.py`). También vale
`python3 -B -m unittest`, pero entonces `-B` es obligatorio: sin él el `__init__.py`
de `tests` deja su bytecode dentro del módulo. Lo exige
`test_suite_runs_without_bytecode` (falla si `sys.dont_write_bytecode` no está
activo o si queda cualquier `__pycache__`); `test_the_test_launcher_leaves_no_bytecode`
ejecuta el lanzador sobre una copia limpia, con y sin `-I`, y
`test_python_never_writes_bytecode` comprueba, sobre copias, que la orden del módulo
y la carga real de todos los módulos de prueba (con el descubrimiento de `unittest`,
sin ejecutarlos) no dejan bytecode (salvo ese único archivo cuando falta `-B`).
Las pruebas de higiene revisan también los archivos sin sufijo (`LICENSE`, los
`qmldir`), y una de ellas falla si alguno del módulo queda sin revisar.

El motor tiene además una autocomprobación (`--self-test`) que se lanza tras
compilarlo; incluye el reintento de conexión USB (cada 5 s, y al instante tras
la orden de reconexión; cuenta las aperturas de cada sondeo de reconexión,
`pollUsb`, y las de `tick()`, que es lo que llama el temporizador), el envío
del fotograma con los cuatro giros y los dos valores de `SUB`, y el encaje en
paneles de otra proporción.

La autocomprobación **no abre ni escribe ningún dispositivo USB real**, esté
conectado o no el aparato, tengas o no permiso sobre él: antes de crear nada
prohíbe el acceso real, ni siquiera inicia libusb, y cada motor que construye
recibe una apertura falsa (la que cuentan los reintentos). Si algo intentara
una apertura real, se rechaza, se cuenta y la autocomprobación falla. Cuando
falla, el mensaje de la compilación lleva la salida del motor (primero lo que
escribió en stderr y después lo de stdout) hasta 65 536 caracteres (si es más
larga se corta y se marca con «…»): una línea `FAIL` por cada comprobación que
falla, todas con su descripción, después otra con el número de fallos y, al
final, una línea `FAIL` sola. Si el motor no termina a tiempo, el mensaje dice que se agotó
el tiempo y conserva igualmente lo que el motor había escrito hasta entonces.
Tampoco lee el `/sys` ni el `/proc` reales: los sensores de la máquina
(`hwmon`, `drm`, `power_supply`; un sensor USB como `corsairpsu` haría entrada y
salida USB de verdad) se leen desde dos carpetas vacías que el motor recibe al
construir cada instancia de la autocomprobación, y la propia autocomprobación
comprueba que ninguna instancia inició libusb. libusb solo se inicia en la
primera apertura real: con `--offline` el motor nunca la hace, ni siquiera
`libusb_init`, y tampoco lee el `/sys` ni el `/proc` reales (sus métricas salen
de carpetas vacías, que solo `--offline` crea en la carpeta temporal). Lo respaldan
`test_offline_opens_no_usb_and_reads_neither_the_real_sys_nor_the_real_proc` y
`test_only_offline_creates_its_temporary_folder_for_the_metrics`, de
`tests/test_engine_real.py`, que ejecutan el motor compilado de verdad: el
`status` del motor informa de las aperturas USB (`usb.openCalls`) y de si
libusb se inició (`usb.libusbStarted`), y un `/sys` falso con un sensor de
77 °C sirve de testigo. El motor normal, la orden
`--metrics` (una acción explícita) y `--probe` (que abre el dispositivo) sí
leen el `/sys` y el `/proc` reales. Por eso `--offline` **no se combina** con
`--probe` ni con `--metrics`: el motor lo rechaza con código 2 y un mensaje, sin
leer ni abrir nada (`test_offline_cannot_be_combined_with_probe_or_metrics`). Y si
`--offline` no consigue crear su carpeta temporal para las métricas vacías, el motor
se detiene con código 1 y un mensaje, en vez de caer en una ruta inexistente
(`test_offline_stops_when_its_temporary_folder_cannot_be_created`). Cada arranque
del motor de esas pruebas usa su propio `XDG_RUNTIME_DIR`: el candado del motor
(`QLockFile`) no se toca, pero un motor matado dentro de la barrera deja su archivo
de candado y, con un espacio de PID propio, el siguiente motor tendría el mismo PID
y lo creería vivo. Que el candado comprueba si el otro motor sigue vivo lo demuestran
dos pruebas de `tests/test_engine_real.py` que lanzan los dos motores dentro de la
misma barrera (un solo `bwrap`, PID distintos): con el primer motor vivo y su socket
borrado, un segundo motor se niega por el candado
(`test_the_lock_of_a_live_engine_refuses_a_second_one_even_without_its_socket`); y
con el primer motor matado de verdad (su PID ya no existe), el candado que dejó en
disco no impide arrancar al siguiente, que lo sustituye por el suyo
(`test_the_lock_left_by_a_killed_engine_does_not_stop_the_next_one`). Otra prueba
comprueba el candado con un PID que no existe
(`test_a_lock_of_a_process_that_does_not_exist_does_not_stop_the_engine`): el
candado no se escribe a mano, lo escribe un motor real (el formato de `QLockFile`
de este Qt) y solo se cambia su PID por uno que no existe en la barrera nueva.

Las pruebas que ejecutan el motor compilado (su autocomprobación, `--offline`)
o los guiones del módulo lo hacen dentro de una barrera de bubblewrap
(`tests/sandbox.py`, `/usr/bin/bwrap`, paquete `bubblewrap` de Fedora; sin root).
Es una **lista de permitidos**, no «todo el sistema en solo lectura»: solo existen
dentro `/usr` y `/etc` (de solo lectura), los enlaces `/bin`, `/sbin`, `/lib` y
`/lib64`, un `/dev` mínimo sin `/dev/bus/usb`, su propio `/proc` (`--proc /proc`:
no se ven los procesos del sistema, así que `/proc/<pid>/root` no lleva fuera), un
`/sys`, un `/run` y un `/tmp` vacíos (`--tmpfs`), esta carpeta del módulo (solo
lectura) y las carpetas que la prueba indica (la temporal de la prueba y la de
compilación). La propia raíz de dentro queda de solo lectura (`--remount-ro /`, lo
último antes del programa): no se puede crear nada en `/`. El `HOME` real, `/var`, `/home`, `/mnt`… no existen dentro, y sin `/`
montado desde el sistema los sockets Unix de fuera (ni los del `/tmp`, ni los de
`/var/tmp` o `/run`) son inalcanzables. Los espacios de nombres son los propios
(`--unshare-user`, `-ipc`, `-pid`, `-net`, `-uts` y `-cgroup-try`; ya no se usa
`--unshare-all`, cuya variante `--unshare-user-try` puede seguir sin espacio de
usuario con un `bwrap` setuid). Así la barrera la pone el núcleo, no una biblioteca
que intercepte llamadas. Si `bwrap` no está, esas pruebas **fallan** (no se saltan).
Toda ejecución del binario recién compilado pasa por ella o falla:
`sandbox.confined_execute` envuelve la ejecución de la compilación y solo acepta una
lista cerrada: un programa cuya ruta resuelta está en la carpeta de la prueba (que se
confina, con cualquier argumento) o el compilador, `pkg-config` y `rcc`, con sus rutas
resueltas (`sandbox.system_tools`). Cualquier otro programa, aunque sea de `/usr`
(`env`, `timeout`, `sh -c`… podrían lanzar el binario como argumento fuera de la
barrera), y cualquier ruta que resuelta salga de ahí (`/usr/../…`), lanza un error en
vez de ejecutarse sin barrera.
`tests/test_sandbox.py` comprueba la propia barrera (la lista exacta de opciones y de
orígenes montados, lo único que hay en `/`, sin bus USB ni sensores, sin escritura
fuera de lo permitido —sin escribir en esta carpeta: solo mira si el montaje es de
escritura—, el `HOME` real ilegible, solo la interfaz `lo`, `/proc` propio y sus
enlaces `root` sin salida, sockets Unix del `/tmp` real y de fuera del `/tmp` y
sockets abstractos inalcanzables, con un control que sí conecta cuando se monta la
carpeta), que cada espacio de nombres es propio, que `NoNewPrivs` está activo, que no
queda ninguna capacidad (`CapEff` a cero) y un programa setuid (`sudo`) falla por esa
razón y no por falta de contraseña, que un espacio de usuario anidado
(`unshare --user --map-root-user --mount`) no puede desmontar ni volver a montar en
escritura lo que la barrera fijó, y que el envoltorio de la compilación falla en lugar
de ejecutar fuera de ella. `tests/test_engine_real.py` ejecuta, dentro de la barrera,
un programa de control compilado con la libusb real que inicia libusb y pide la lista
de dispositivos: no debe encontrar ninguno.

Si el compilador, `pkgconf`, Qt ≥ 6.7 y `rcc` están
instalados, un fallo de compilación o de la autocomprobación hace fallar
`tests/test_engine_real.py`; solo si falta alguna de esas herramientas se salta. La
comprobación de herramientas, la compilación y el motor de esa prueba usan las
mismas variables de herramientas (`TOOLCHAIN_VARIABLES`: `PATH`, `PKG_CONFIG_*`,
las rutas de cabeceras y bibliotecas y las de complementos de Qt); la compilación
y el motor añaden además un `HOME`, unos `XDG_*`, `TMPDIR`, `QT_QPA_PLATFORM` y `LC_ALL`
temporales. Así no puede saltarse o fallar por una diferencia de herramientas.
`tests/test_qml_runtime.py` ejecuta `tests/qml/TstPanelLifecycle.qml` con
`qmltestrunner` (paquete `qt6-qtdeclarative-devel` de Fedora): crea y destruye
el panel en el motor QML real (con `Quickshell.Io` sustituido, sin lanzar
ningún proceso) y comprueba que no se sondea al cargar ni con el panel cerrado,
que cada orden va por Python aislado, que el brillo se envía una vez por gesto,
que la paleta se envía una sola vez en hexadecimal y que los diálogos de archivos
se comportan. También carga `Widget.qml` (con sustitutos de `BarModule` e `Icons`
de `qs.core`) y las demás piezas visuales, y comprueba que al cargarse no crean
ningún proceso, lectura de archivo ni temporizador y no lanzan ninguna orden; otra
prueba exige que esa prueba cargue todos los archivos QML del módulo. Sin
`qmltestrunner` esa prueba falla, no se salta.

`tests/test_install_script.py` ejecuta de verdad `scripts/install-udev.sh`, pero
dentro de la misma barrera de bubblewrap y con un registrador montado encima de
cada una de las herramientas de elevación o administración de esta lista que exista en el sistema
(`/usr/bin/sudo`, `pkexec`, `doas`, `su`, `run0`, `systemd-run`, `machinectl`, `udevadm` e `install`): no ejecuta nada,
solo anota con qué ruta y qué argumentos se le llamó. Otra carpeta con los mismos
registradores va la primera en el `PATH`, así una llamada por nombre (sin la ruta
absoluta) queda anotada con otra ruta y la prueba falla. `python3`, `mktemp`, `cat`
y `rm` se ejecutan de verdad, dentro de la barrera. La prueba comprueba la lista
exacta de órdenes elevadas y sus argumentos (siempre `/usr/bin/sudo --` y una ruta
absoluta), que la regla se muestra entera antes de la primera orden elevada, que
el guion no deja nada en su carpeta temporal, que `--remove` con cualquier
argumento más, o cualquier argumento desconocido, se rechaza con código 2 antes de
lanzar nada, y que un programa de control demuestra que los registradores atrapan
también la elevación por variable, por sustitución de órdenes y por nombre. Otra
prueba exige que esta lista del README sea exactamente la que registra la prueba. Lo que
no detecta: una herramienta de elevación que no esté en esa lista (aun así, la
barrera impediría su efecto: sin privilegios nuevos, con sus espacios de nombres y
sin nada escribible salvo la carpeta temporal de la prueba, como comprueba
`tests/test_sandbox.py`). Sin `bubblewrap` o sin `/usr/bin/sudo` la prueba
falla.

## Añadir un modelo

Añade una fila en `src/devices.hpp` y otra en `tlcd/devices.py` (una prueba
comprueba que coinciden). La regla udev y el panel se derivan de la tabla.
La resolución del panel sale de la fila (ancho y alto) y la cabecera del paquete
lleva ese tamaño.

El lienzo **no** depende del modelo: los diseños y las imágenes de tema se
dibujan siempre a 1280×480 (480×1280 con el giro de 90° o 270°), y los temas
deben medir exactamente 1280×480. Lo que depende del modelo es el envío:

- Qué panel recibe el fotograma lo decide el montaje, no el giro: si el
  dispositivo informa del valor `SUB` que la fila marca como «montado girado 90°»
  (`turnedSub`), el fotograma se envía como alto×ancho de la fila (480×1280 en el
  Trofeo Vision); con cualquier otro valor, como ancho×alto (1280×480). El giro
  del usuario solo elige el ángulo con que se gira el dibujo para que tenga la
  forma de ese panel, de modo que en el Trofeo Vision llena la pantalla con los
  cuatro giros y los dos montajes.
- El fotograma se encaja entero en el panel con un único factor de escala,
  centrado y con barras negras; nunca se deforma. Si el panel de otro modelo
  tiene otra resolución, el lienzo de 1280×480 solo ocupa la parte que cabe: con
  otra proporción (p. ej. 800×480 o 320×240) los diseños se ven más pequeños con
  barras negras, y solo con la misma proporción que el lienzo (8:3, p. ej.
  640×240) llenan la pantalla. Redibujar los diseños y los temas para la
  resolución de otro modelo no está hecho.

## Seguridad

Ver `SECURITY.md`. El módulo no usa red, no envía telemetría y no escribe nada
dentro de la copia instalada.
