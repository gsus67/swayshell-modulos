"""Barrera de las pruebas que ejecutan el motor compilado o los guiones del módulo.

Todo lo que una prueba ejecuta «de verdad» (el motor, su autocomprobación, el guion de
la regla udev) corre dentro de bubblewrap (`/usr/bin/bwrap`, sin root). La barrera es una
LISTA DE PERMITIDOS: la raíz de dentro es un tmpfs vacío y solo se monta lo siguiente.

- Espacios de nombres propios: `--unshare-user` (sin `-try`: si no se puede crear el
  espacio de usuario, bubblewrap falla en lugar de seguir sin él, p. ej. con un `bwrap`
  setuid), `--unshare-ipc`, `--unshare-pid`, `--unshare-net`, `--unshare-uts` y
  `--unshare-cgroup-try` (el núcleo puede no tener el de cgroup). Sin red y sin ver ni
  señalar los procesos del sistema. `tests/test_sandbox.py` comprueba que son distintos de
  los de la máquina.
- `--ro-bind /usr /usr` y `--ro-bind /etc /etc`: el sistema y su configuración, solo de
  lectura; más los enlaces (o carpetas) `/bin`, `/sbin`, `/lib` y `/lib64` que haya.
  NO se monta `/`: ni `/home` (el HOME real), ni `/var`, `/opt`, `/srv`, `/mnt`… existen
  dentro. Montar algo de solo lectura no impide conectarse a los sockets Unix que contiene,
  por eso lo que no está en la lista no se monta.
- `--dev /dev`: un /dev mínimo, sin `/dev/bus/usb` ni ningún dispositivo real.
- `--proc /proc`: un /proc propio del espacio de procesos de la barrera. Sin él quedaría
  el /proc real, y por `/proc/<pid>/root`, `cwd` o `fd` de un proceso del mismo usuario
  se saldría al sistema real (escritura en el HOME, `/dev/bus/usb`, `/sys`).
- `--tmpfs /sys`: un /sys vacío: ni `/sys/bus/usb` ni los sensores (hwmon, drm,
  power_supply) de la máquina.
- `--tmpfs /run` y `--tmpfs /tmp`: sin los sockets del sistema (D-Bus, systemd…) ni los
  del /tmp real. Lo que una prueba necesite de su carpeta temporal lo indica con
  `writable`, `readonly` u `overlays` (se montan encima, después): son las únicas
  carpetas, además de las de arriba, que existen dentro.
- El propio módulo (`ROOT`) se muestra siempre de solo lectura: por si está bajo /tmp y
  el /tmp vacío lo ocultara, y para que ninguna prueba pueda escribir en el repositorio.
- `--remount-ro /`, lo ÚLTIMO antes del programa: la raíz de dentro es un tmpfs y, sin esto,
  se podría escribir en ella (crear `/x`). Va al final porque bubblewrap crea los puntos de
  montaje de `writable`, `readonly` y `overlays` en esa raíz mientras la monta; los montajes
  ya hechos (`/tmp`, `/run`, las carpetas escribibles) no se ven afectados.

Eso sustituye a las bibliotecas que interceptaban llamadas de la biblioteca de C con
`LD_PRELOAD`, que no ven las llamadas internas de la biblioteca de C, ni las llamadas al
sistema directas, ni el netlink. Aquí la barrera la pone el núcleo.

Toda ejecución del binario compilado pasa por la barrera o falla: `confined_execute`
sustituye a `tlcd.build._execute` en las pruebas, mete en la barrera cualquier orden cuyo
programa (con la ruta resuelta) esté en la carpeta temporal de la prueba, deja pasar solo el
compilador, `pkg-config` y `rcc` (una lista cerrada, con sus rutas resueltas, que da
`system_tools`) y rechaza con un error cualquier otro programa, aunque esté en `/usr`:
`env`, `timeout`, `sh -c`… podrían lanzar el binario como argumento fuera de la barrera.

Si `bwrap` no está, las pruebas que lo necesitan FALLAN (no se saltan): sin la barrera
no se sabría qué toca el motor."""

import os
import subprocess
from pathlib import Path

from tlcd import build

from .support import ROOT

BWRAP = "/usr/bin/bwrap"


def _system_links():
    """`/bin`, `/sbin`, `/lib` y `/lib64`: los enlaces a /usr de Fedora, o las carpetas si
    no lo son (solo de lectura). Los que no existen no se montan."""
    flags = []
    for name in ("/bin", "/sbin", "/lib", "/lib64"):
        if os.path.islink(name):
            flags += ["--symlink", os.readlink(name), name]
        elif os.path.isdir(name):
            flags += ["--ro-bind", name, name]
    return tuple(flags)


FLAGS = ("--unshare-user", "--unshare-ipc", "--unshare-pid", "--unshare-net", "--unshare-uts",
         "--unshare-cgroup-try", "--die-with-parent", "--new-session",
         "--ro-bind", "/usr", "/usr", "--ro-bind", "/etc", "/etc", *_system_links(),
         "--dev", "/dev", "--proc", "/proc", "--tmpfs", "/sys", "--tmpfs", "/run", "--tmpfs", "/tmp")  # noqa: S108  # punto de montaje de la barrera, no un archivo temporal


def require():
    """Falla si no está bubblewrap; las pruebas con la barrera nunca se saltan."""
    if not (os.path.isfile(BWRAP) and os.access(BWRAP, os.X_OK)):
        raise AssertionError(f"falta {BWRAP} (paquete bubblewrap de Fedora): sin él no se puede aislar el motor "
                             "ni los guiones, y esas pruebas no se saltan")


def command(argv, writable=(), overlays=(), readonly=()):
    """`argv` envuelto en la barrera. `writable`: carpetas (que ya existen) donde sí se puede
    escribir. `readonly`: carpetas o archivos (que ya existen) que se muestran, de solo
    lectura, en la misma ruta (hacen falta si están bajo /tmp, que dentro está vacío).
    `overlays`: pares (origen, destino) de archivos o carpetas que se muestran, de solo
    lectura, encima de lo que ya hay en el destino. La raíz de dentro se remonta de solo
    lectura al final (`--remount-ro /`), cuando ya están creados todos los puntos de montaje."""
    require()
    wrapped = [BWRAP, *FLAGS]
    for path in dict.fromkeys([str(ROOT), *(str(item) for item in readonly)]):
        wrapped += ["--ro-bind", path, path]
    for folder in writable:
        wrapped += ["--bind", str(folder), str(folder)]
    for source, destination in overlays:
        wrapped += ["--ro-bind", str(source), str(destination)]
    return [*wrapped, "--remount-ro", "/", "--", *[str(part) for part in argv]]


def run(argv, environment, writable=(), overlays=(), readonly=(), timeout=120):
    """Ejecuta `argv` dentro de la barrera y espera su final (stdout y stderr por separado)."""
    return subprocess.run(command(argv, writable, overlays, readonly), env=environment, capture_output=True, text=True,  # noqa: S603  # argv fijo sin shell: bubblewrap con el programa de la prueba
                          timeout=timeout, check=False, stdin=subprocess.DEVNULL)


def system_tools():
    """Rutas resueltas (`realpath`) del compilador, de pkg-config y de rcc: las únicas
    herramientas de fuera de la carpeta de la prueba que la compilación puede ejecutar sin
    barrera. Se obtienen con las mismas funciones que usa `tlcd.build`, así que hay que
    llamarla con el entorno de la compilación ya puesto. Lanza `build.BuildError` si falta
    alguna."""
    pkg_config = build.find_pkg_config()
    return frozenset(os.path.realpath(tool) for tool in (build.find_compiler(), pkg_config, build.find_rcc(pkg_config)))


def confined_execute(real_execute, folder, tools):
    """Sustituto de `tlcd.build._execute` que falla cerrado. Un programa cuya ruta resuelta
    está dentro de `folder` (el binario recién compilado, con cualquier argumento) se ejecuta
    SIEMPRE dentro de la barrera, con `folder` como única carpeta escribible. Solo los
    programas de `tools` (compilador, pkg-config y rcc, véase `system_tools`) se ejecutan como
    siempre. Cualquier otro lanza AssertionError y no se ejecuta: una ruta relativa, un
    programa de fuera de `folder` o uno del sistema como `env`, `timeout` o `sh`, que podrían
    lanzar el binario como argumento fuera de la barrera. Las rutas se resuelven antes de
    comparar: `/usr/../srv/x/herramienta` no pasa por «del sistema»."""
    folder = Path(folder).resolve()
    allowed = frozenset(os.path.realpath(tool) for tool in tools)

    def execute(argv, **options):
        program = Path(str(argv[0]))
        if not program.is_absolute():
            raise AssertionError(f"orden con un programa sin ruta absoluta, no se ejecuta fuera de la barrera: {list(argv)!r}")
        resolved = program.resolve()
        if resolved.is_relative_to(folder):
            argv = command(argv, writable=[folder])
        elif str(resolved) not in allowed:
            names = ", ".join(sorted(allowed))
            raise AssertionError(f"programa que no es el compilador, pkg-config ni rcc ({names}) ni está en la carpeta de la prueba ({folder}), "
                                 f"no se ejecuta fuera de la barrera: {list(argv)!r}")
        return real_execute(argv, **options)

    return execute


def compile_c(directory, name, source, extra):
    """Compila `source` (C) como `directory/name.c` con el compilador del propio motor;
    `extra` son las opciones de salida y de enlazado. Lanza BuildError si no compila."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / (name + ".c")
    path.write_text(source, encoding="utf-8")
    build.run([build.find_compiler(), "-x", "c", "-std=gnu11", "-O0", "-Wall", str(path), *extra])
