# AI Team (módulo de swayshell)

Panel de la barra para ver los agentes de IA de terminal instalados, asignarles un papel con modelo y esfuerzo, abrirlos en `foot` y consultar su uso. Es un módulo externo autónomo: lleva su propio backend pequeño (`core/` y `swayshell/`) y no depende de ningún plugin instalado. Procede del plugin AI Team de gsus67 (MIT, ver `LICENSE`), reducido a esta parte.

## Estructura

- `core/`: lo común (agentes, papeles, uso y órdenes). No toca el sistema operativo ni nombra ninguno: lo que necesita de él lo pide por la interfaz de `core/system.py`. `core/ui/` son los textos y la lógica de la interfaz, sin Qt.
- `swayshell/`: el adaptador de sistema (`system.py`), la entrada (`ai_team.py`) y la vista (`AgentsPanel.qml`, `Backend.qml`). `Widget.qml` y `Panel.qml`, en la raíz, son los puntos de entrada que pide el shell.
- `tests/`: las pruebas comunes; las de cada sistema, en `tests/<sistema>/`.

La dependencia va en un solo sentido: un sistema importa `core`, y `core` no importa ningún sistema (no hay detección ni registro).

Para añadir un sistema se crean solo dos carpetas, sin modificar las demás: `<sistema>/`, con un `system.py` que cumpla `core.system.System`, una entrada `ai_team.py` que llame a `core.cli.main` con él y su vista; y `tests/<sistema>/`, con una prueba que herede de `tests.contract.SystemContract`.

## Qué hace

- **Agentes**: detecta `claude`, `codex`, `pi` y `agy` (Antigravity) en el `PATH` y en `~/.local/bin`, y muestra su versión.
- **Papeles**: Planificar, Programar, Revisar, Tareas sencillas y, opcional, Segundo programador. En el panel cada papel se ve plegado en una línea (agente, modelo y esfuerzo) y se despliega de uno en uno. Cada uno guarda agente, modelo (vacío: el de la CLI) y esfuerzo en `~/.config/ai-team/roles.json` (o bajo `XDG_CONFIG_HOME`), con modo 0600 y escritura atómica. Las versiones anteriores lo guardaban en `~/.config/swayshell/ai-team/`: no se mueve solo. Desactivar el segundo programador conserva su agente, modelo y esfuerzo.
- **Avisos**: el panel avisa si Revisar usa el mismo modelo que quien programa (o quizá el mismo), o la misma familia que Planificar habiendo otra instalada; guarda igualmente.
- **Usar lo recomendado**: botón que rellena los papeles según las CLI instaladas. El catálogo de modelos de Codex se consulta solo al pulsarlo.
- **Abrir**: abre el agente en `foot`, en tu carpeta personal y en su propia unidad de usuario (`systemd-run --user`), de modo que la terminal sigue abierta aunque reinicies swayshell. Con el botón de un papel añade su modelo y esfuerzo (`--model`/`--effort` en Claude, `-m`/`-c model_reasoning_effort` en Codex, `--model`/`--thinking` en Pi; en Antigravity el esfuerzo forma parte del identificador del modelo, así que sin modelo no se aplica y el panel lo avisa).
- **Uso**: ventanas de 5 h y semanal de Codex (por el servicio local `codex app-server`, sin crear conversaciones) y de Antigravity (`agy usage`, con una línea por grupo de modelos).

## Qué no hace

- **Uso de Claude y Pi**: queda fuera. Leerlo exigiría abrir el archivo de credenciales y usar su token, y este módulo no lee tokens ni credenciales. La interfaz lo indica.
- No hay web, asistente, precios, inicio de sesión, copias, memoria compartida ni gestor de versiones. No instala ni actualiza nada.
- No lee conversaciones ni archivos de sesión.
- No recomienda Pi, no cambia los papeles por su cuenta y todavía no encarga trabajo a los agentes.

## Privacidad y ejecución

- Todo corre como usuario, nunca como root. Sin telemetría.
- Al cargarse el módulo no se ejecuta nada. Al abrir el panel se lanza `python3 -I -B swayshell/ai_team.py` para el estado y el uso; no hay procesos residentes ni temporizadores con el panel cerrado.
- `permissions` declara `files` (su configuración), `process` (las CLI y `foot`) y `network`: el uso de Codex y de Antigravity lo consulta cada CLI con su propia sesión. Es información para decidir si confiar, no una restricción (ver `docs/MODULOS-EXTERNOS.md` de swayshell).
- Cada consulta (versión, uso) corre en su propio grupo de procesos con un plazo (`timeout` de coreutils): si el panel se cierra y el backend muere a mitad, el hijo cae por su cuenta.
- Las consultas de versión y de uso corren con el entorno de la sesión (más `NO_COLOR`). Al **abrir** un agente, en cambio, la unidad de `systemd-run` recibe solo una lista blanca: el entorno gráfico (`WAYLAND_DISPLAY`, `SWAYSOCK`, `DISPLAY`, `XAUTHORITY`, `XDG_CURRENT_DESKTOP`, `XDG_SESSION_TYPE`), `XDG_RUNTIME_DIR` y `DBUS_SESSION_BUS_ADDRESS`, las rutas `XDG_CONFIG_HOME`, `XDG_DATA_HOME`, `XDG_STATE_HOME` y `XDG_CACHE_HOME`, el idioma (`LANG`, `LANGUAGE`, `LC_*`) y `PATH` y `HOME`. `PATH` se reenvía solo con sus entradas absolutas (las vacías o relativas, como `.`, se descartan porque la unidad arranca en tu carpeta personal; si no queda ninguna, no se reenvía). Nunca claves ni tokens (`*_API_KEY`, `*_TOKEN`…) ni proxies, que pueden llevar usuario y clave: systemd guarda las variables de una unidad transitoria como `Environment=`, visibles con `systemctl --user show`. Cada CLI usa sus propios archivos de sesión; si necesita un proxy o certificados propios, configúralos en la propia CLI. Los valores no van en la orden (se verían en `/proc`): `systemd-run` recibe `--setenv=NOMBRE` y toma el valor de su entorno, que es esa misma lista. Se descartan los valores que systemd rechazaría (bytes no UTF-8, NUL u otros caracteres de control salvo tabulador y salto de línea, o más de 8 KiB, medidos en bytes y no en caracteres), para que una variable rara de la sesión no impida abrir ningún agente. El ejecutor del shell fuerza `LC_ALL=C` y `LANG=C`; el módulo lo deshace (usa el `LANG` UTF-8 de `~/.config/locale.conf`, o el de `/etc/locale.conf` si el primero no lo define, o `C.UTF-8`) para que el agente abierto en `foot` no arranque sin UTF-8.
- La carpeta `~/.config/ai-team` debe ser tuya y no un enlace simbólico; se deja en modo 0700 y `roles.json` se escribe de forma atómica y duradera (`fsync`).
- Dependencias, solo de los repositorios de la distribución (Fedora o Arch): `python3` (en Arch, el paquete `python`) y, para abrir agentes, `foot` (`timeout` viene con coreutils y `systemd-run` con systemd). Las CLI de los agentes las instalas tú.

## Instalación

    swayshellctl module install ./ai-team
    swayshellctl module trust ai-team
    swayshellctl enable ai-team

Idiomas: español e inglés (siguen al shell). Los textos están en `core/ui/Text.js`; un test comprueba que ambos idiomas tienen las mismas claves y que el QML y los `.js` no usan claves inexistentes.

La lógica de la interfaz vive en archivos `.js` sin estado, en `core/ui/` (`Reply.js`: respuestas del backend; `View.js`: textos de la cabecera y del uso, qué se guarda al pulsar un agente o un esfuerzo y cuándo el campo de modelo vuelve a lo guardado). `swayshell/AgentsPanel.qml` solo pinta y reenvía. En Qt, teclear en un campo no rompe el enlace declarativo de su `text`; el panel lo rompe a propósito al teclear (`onTextEdited`). Así lo tecleado en el campo de modelo se conserva al pulsar **Actualizar**, al guardar otro papel y cuando el backend rechaza el guardado (o no llega a arrancar), para poder corregirlo. La regla es una: un modelo tecleado pertenece al agente vigente en la primera pulsación tras enlazar el campo (el panel lo anota entonces y no lo vuelve a anotar hasta enlazarlo otra vez), y nada tecleado para un agente se guarda con otro. El campo vuelve a seguir lo vigente por siete vías: (1) al pulsar otro agente: el modelo es de cada proveedor, así que lo tecleado se descarta, se envía vacío y el campo pasa a mostrar eso (si se pulsa el agente que ya está vigente, en cambio, se guarda lo que muestra el campo); (2) cuando el backend confirma que guardó ese papel y no se ha vuelto a teclear desde que se envió (si siguió tecleando, se conserva lo nuevo; con dos guardados del mismo papel en cola, solo el último lo restablece); (3) al salir del campo sin cambio respecto de lo vigente, siempre que ese papel no tenga un guardado sin terminar (`backend.saving`); (4) cuando termina una orden y lo vigente es otro agente que aquel para el que se tecleó (el cambio de agente se rechazó o no arrancó, o **Actualizar** trae otro agente guardado desde fuera): lo tecleado se descarta, sin guardarse, y el campo vuelve a mostrar lo vigente en ese mismo momento; (5) cuando **Usar lo recomendado** reemplaza los papeles: el campo muestra el modelo recomendado y lo tecleado se descarta (si la orden se rechaza, se conserva); (6) cuando la fila del segundo programador se oculta o reaparece; (7) al plegar el papel: primero se guarda lo tecleado como al salir del campo y después el campo vuelve a lo vigente. Con **Usar lo recomendado** pendiente las filas no admiten clics ni guardan, y la del segundo programador tampoco mientras se activa o desactiva. Mientras lo tiene, lo vigente es lo último enviado, no lo guardado (aún es el valor anterior): si se teclea otro valor y se sale, se guarda; si se vuelve a teclear lo ya enviado, el campo espera a la confirmación. Un guardado rechazado deja de contar como pendiente. Lo mismo vale para los clics y para lo que se ve: el agente y el esfuerzo seleccionados, la lista de esfuerzos, el aviso del modelo, el texto del campo de modelo mientras nadie teclea, a qué agente abre el botón de abrir, los clics de agente y esfuerzo y salir del campo parten de lo vigente y no de lo guardado a secas (el botón de abrir, además, se desactiva mientras ese papel se guarda, para no mezclar el agente nuevo con el modelo y el esfuerzo anteriores). Así, pulsar un esfuerzo justo después de cambiar de agente (o cambiar de agente justo después de elegir un esfuerzo), antes de la confirmación, no deshace el primer clic; y tras cambiar de agente el campo no enseña, ni al salir de él guarda, el modelo del agente anterior: muestra el del último envío (vacío al cambiar de agente). Si el cambio de agente se rechaza, el campo vuelve a mostrar el modelo guardado al recibir el rechazo: lo tecleado para el otro agente ya se había descartado al pulsar, y lo que se tecleó mientras el cambio estaba en vuelo (era para el agente nuevo) se descarta en ese momento, de modo que no se guarda con el agente anterior. Un modelo tecleado después de pulsar otro agente se guarda con el agente nuevo si el cambio se confirma; lo que se teclee después de un rechazo es del agente vigente y se guarda con él.

## Pruebas

Desde esta carpeta, con HOME temporal y subprocesos simulados (no tocan hardware ni tu perfil):

    python3 -m unittest

Las pruebas no dejan `__pycache__` en la carpeta del módulo (lo borran al terminar), así que no hace falta `-B`. Las de la lógica de la interfaz (`Reply.js`, `Text.js`, `View.js` y las funciones de `Backend.qml` —cola, `finish`, avisos de papel guardado y de orden terminada—) se ejecutan con `node`, que es imprescindible: si no está instalado esas pruebas fallan (no se omiten) para que la lógica nunca quede sin probar sin que se note (en Fedora: `dnf install nodejs`; en Arch: `pacman -S nodejs`). `tests/swayshell/test_module.py` comprueba además que cada texto esté en uso. También revisa el texto crudo de los `.qml` y `.js` del módulo para evitar descuidos, como mostrar como texto enriquecido un dato de terceros. No es una defensa contra código ofuscado; las reglas exactas están en ese archivo.

Límite: los QML no se ejecutan con Qt en las pruebas (no hay `qmltestrunner` ni Wayland en ellas). Del campo de modelo se ejecutan con `node` los cuerpos reales de los manejadores de `AgentsPanel.qml` (`onTextEdited`, `onEditingFinished`, los `onClicked` de agente y esfuerzo, `onRoleSaved`, `onCommandEnded`, `onRolesReplaced`, `onActiveChanged`, `follow`, `save` (con `backend.saving` de `Backend.qml`), `effective` y `shownModel`) y las expresiones con que se decide lo que se ve de cada fila (`text` del campo, agente y esfuerzo seleccionados, agente activable, lista de esfuerzos, aviso del modelo y botón de abrir), leídos del propio archivo, sobre un modelo mínimo de las reglas de enlace de Qt (teclear no rompe el enlace, asignar desde JS sí, `Qt.binding` lo restablece, y los enlaces se reevalúan al cambiar lo vigente). Eso prueba la lógica del panel contra esas reglas, no el motor de Qt ni el pintado: la entrega real de señales y la reevaluación de enlaces no están probadas aquí.

## Licencia

MIT. Copyright (c) 2026 gsus67.
