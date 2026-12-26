"""Pruebas con el motor real compilado (sin pantalla: --offline).

Se saltan si faltan el compilador o los paquetes de desarrollo de Fedora. Usan un
HOME, un TMPDIR y un directorio de ejecución temporales; no tocan el perfil del
usuario.

El motor (--offline, la orden --self-test y las órdenes de estas pruebas) se ejecuta
SIEMPRE dentro de la barrera de bubblewrap (tests/sandbox.py), que es una lista de
permitidos: sin /dev/bus/usb, con un /sys, un /run y un /tmp vacíos, un /proc propio, sin
red, solo /usr y /etc (de solo lectura) del sistema y, escribible, la carpeta temporal de la
prueba; el resto del sistema (el HOME real, /var…) no existe dentro. Si la compilación
ejecuta el binario recién compilado fuera de la barrera, o cualquier programa que no sea
el compilador, pkg-config o rcc, falla (`sandbox.confined_execute`). Cada prueba usa su propia carpeta de
ejecución (XDG_RUNTIME_DIR), para que el candado de un motor al que se mató no llegue al
siguiente. Por eso, aunque el motor intentara
abrir el bus USB, no encontraría nada que abrir. Además, el propio motor no inicia libusb
ni lee el /sys real en la autocomprobación (la comprueba la autocomprobación) y, con
--offline, ni abre el USB ni lee el /sys ni el /proc reales, y solo --offline crea su
carpeta temporal de métricas (lo comprueban `test_offline_*` y `test_only_offline_*`,
ejecutando el camino real de --offline y, de control, el arranque normal con los mismos
sensores). Sin bubblewrap
estas pruebas FALLAN; no se saltan. Un control con la libusb real, dentro de la misma
barrera, demuestra que la barrera esconde el bus.
"""

import contextlib
import json
import os
import re
import shlex
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from tlcd import build, client

from . import sandbox
from .support import ROOT, EngineOutputOnFailure, toolchain_environment

# Programa de control: la libusb real inicia un contexto y pide la lista de dispositivos.
LIBUSB_CONTROL = r"""
#include <libusb.h>
#include <stdio.h>

int main(void) {
    libusb_context *context = NULL;
    int result = libusb_init(&context);
    ssize_t count = -1;
    if (result == 0) {
        libusb_device **list = NULL;
        count = libusb_get_device_list(context, &list);
        if (count >= 0)
            libusb_free_device_list(list, 1);
        libusb_exit(context);
    }
    printf("init=%d devices=%zd\n", result, count);
    return 0;
}
"""


def toolchain_available():
    """Lo mismo que exige tlcd.build.build: compilador, pkg-config, los módulos de
    Qt y libusb, Qt ≥ 6.7 y rcc. Solo si falta algo de eso se salta la prueba; con
    todo presente, un fallo de compilación o de la autocomprobación la hace fallar.

    Se ejecuta con las mismas variables de herramientas con que luego se compila
    (`toolchain_environment`; la compilación añade HOME, XDG_*, TMPDIR, QT_QPA_PLATFORM
    y LC_ALL temporales): si Qt solo se encontrara con una variable que la
    compilación no ve, aquí tampoco se vería y la prueba se saltaría en lugar de
    fallar por una diferencia de herramientas."""
    with mock.patch.dict(os.environ, toolchain_environment(os.environ), clear=True):
        try:
            build.find_compiler()
            pkg_config = build.find_pkg_config()
            build.run([pkg_config, "--exists", *build.QT_MODULES])
            build.run([pkg_config, "--atleast-version=6.7", "Qt6Core"])
            build.find_rcc(pkg_config)
        except build.BuildError:
            return False
    return True


# Guion de las pruebas del candado: arranca el primer motor y, según el modo, un segundo, todo
# dentro de la MISMA barrera (un solo bwrap, un solo espacio de procesos), así que los PID son
# distintos y el primero está vivo o muerto de verdad. Argumentos: motor, socket, carpeta de
# trabajo y modo. Espera al primer motor hasta 30 s (300 vueltas de 0,1 s).
#   vivo:   con el primer motor vivo y su socket borrado lanza un segundo motor, que solo puede
#           negarse por el candado; escribe el resultado como `clave=valor` en la salida.
#   muerto: mata al primero con SIGKILL (su candado queda en disco; `wait` lo recoge, así que
#           su PID ya no existe) y deja en su lugar al segundo, que debe arrancar.
#   copia:  guarda en `lock.real` el candado que escribe el motor real (el formato de QLockFile
#           de este Qt, no uno escrito a mano) y lo mata con SIGKILL; no lanza ningún segundo.
# Todo se invoca con rutas absolutas de /usr/bin: el entorno no hace falta.
TWO_ENGINES = r'''
engine=$1; socket=$2; folder=$3; mode=$4
lock=$socket.lock
"$engine" --offline >"$folder/first.log" 2>&1 &
first=$!
echo "$first" >"$folder/first.pid"
for _ in $(/usr/bin/seq 1 300); do
    [ -S "$socket" ] && break
    kill -0 "$first" 2>/dev/null || { echo "el primer motor terminó antes de estar listo" >&2; exit 3; }
    /usr/bin/sleep 0.1
done
[ -S "$socket" ] || { echo "el primer motor no estuvo listo a tiempo" >&2; exit 4; }
[ -f "$lock" ] || { echo "control: el primer motor vivo no dejó su candado" >&2; exit 5; }
case $mode in
vivo)
    /usr/bin/rm -f "$socket"
    /usr/bin/timeout 30 "$engine" --offline >"$folder/second.log" 2>&1
    echo "segundo=$?"
    if [ -e "$socket" ]; then echo "socket=si"; else echo "socket=no"; fi
    if kill -0 "$first" 2>/dev/null; then echo "primero=vivo"; else echo "primero=muerto"; fi
    echo "candado=$(/usr/bin/head -n 1 "$lock")"
    echo "pid=$first"
    kill "$first"
    wait "$first"
    exit 0
    ;;
muerto)
    kill -9 "$first"
    wait "$first"
    if kill -0 "$first" 2>/dev/null; then echo "control: el primer motor sigue vivo" >&2; exit 6; fi
    [ -f "$lock" ] || { echo "control: el motor muerto no dejó su candado" >&2; exit 7; }
    exec "$engine" --offline
    ;;
copia)
    /usr/bin/cp "$lock" "$folder/lock.real"
    kill -9 "$first"
    wait "$first"
    exit 0
    ;;
esac
echo "modo desconocido: $mode" >&2
exit 8
'''


class RealEngineTest(EngineOutputOnFailure):
    @classmethod
    def setUpClass(cls):
        # La comprobación de herramientas lanza pkg-config: se hace aquí, al ejecutar la clase,
        # y no al importar el módulo (el descubrimiento de pruebas no sondea nada).
        if not toolchain_available():
            raise unittest.SkipTest("faltan el compilador, Qt ≥ 6.7, rcc o los paquetes de desarrollo")
        cls.stack = contextlib.ExitStack()
        cls.addClassCleanup(cls.stack.close)
        cls.home = Path(cls.stack.enter_context(tempfile.TemporaryDirectory(prefix="tlcd-real-")))
        cls.runtime = cls.home / "run"
        cls.runtime.mkdir(mode=0o700)
        cls.engine_logs = cls.home / "logs"
        cls.engine_logs.mkdir(mode=0o700)
        (cls.home / "tmp").mkdir(mode=0o700)
        cls.environment = {
            **toolchain_environment(os.environ),
            "HOME": str(cls.home), "XDG_RUNTIME_DIR": str(cls.runtime),
            "XDG_STATE_HOME": str(cls.home / "state"), "XDG_CACHE_HOME": str(cls.home / "cache"),
            "XDG_CONFIG_HOME": str(cls.home / "config"), "QT_QPA_PLATFORM": "offscreen",
            "TMPDIR": str(cls.home / "tmp"), "LC_ALL": "es_ES.UTF-8",
        }
        # Compilar con el mismo código que usa el panel (incluye la autocomprobación),
        # con el entorno del motor: las variables de herramientas de la comprobación
        # previa más el HOME, los XDG_*, TMPDIR, QT_QPA_PLATFORM y LC_ALL temporales.
        cls.stack.enter_context(mock.patch.dict(os.environ, cls.environment, clear=True))
        # Toda orden de la compilación pasa por `sandbox.confined_execute`: el binario recién
        # compilado (la autocomprobación que lanza tlcd.build.self_test, con cualquier
        # argumento) corre SIEMPRE dentro de la barrera; solo el compilador, pkg-config y rcc,
        # resueltos con el mismo entorno que la compilación, siguen como siempre; cualquier
        # otro programa falla.
        cls.stack.enter_context(mock.patch.object(
            build, "_execute", sandbox.confined_execute(build._execute, cls.home, sandbox.system_tools())))
        # Un fallo de la compilación o de la autocomprobación no detiene la clase: se
        # guarda con todo su mensaje y lo muestra cada prueba (test_self_test_passes,
        # completo; las demás, con un aviso), así ninguna se queda sin ejecutar.
        cls.build_result = build.build(ROOT)
        cls.binary = cls.build_result.get("path")

    def setUp(self):
        # Cada prueba tiene su propia carpeta de ejecución (XDG_RUNTIME_DIR): el candado del
        # motor (`<socket>.lock`, un QLockFile) queda en disco cuando se mata un motor y
        # solo se considera obsoleto si el proceso que lo escribió ya no existe. Dentro de la
        # barrera (espacio de procesos propio) el siguiente motor tiene el mismo PID, y vería
        # vivo al anterior. Con una carpeta propia por prueba ningún candado pasa de una a
        # otra; el candado del motor no se debilita.
        self.runtime = Path(tempfile.mkdtemp(prefix="run-", dir=self.home))
        self.addCleanup(shutil.rmtree, self.runtime, True)
        self.socket_path = str(self.runtime / "thermalright-lcd.sock")
        self.environment = {**type(self).environment, "XDG_RUNTIME_DIR": str(self.runtime)}

    def engine_binary(self):
        """El binario compilado; si no existe, la prueba falla (no se salta)."""
        if not self.build_result["ok"]:
            first_line = (self.build_result["message"].splitlines() or [""])[0]
            self.fail("el motor no compila o no pasa su autocomprobación (el mensaje completo "
                      f"está en test_self_test_passes): {first_line}")
        return self.binary

    def launch(self):
        engine = self.start_engine(sandbox.command([self.engine_binary(), "--offline"], writable=[self.home]),
                                   self.environment)
        engine.wait_ready(lambda: os.path.exists(self.socket_path)
                          and client.request("status", path=self.socket_path, timeout=2).get("ok"))
        return engine

    def launch_apart(self, arguments, overlays=()):
        """Un motor con su propia carpeta de ejecución y su propio TMPDIR (nuevos y vacíos), para
        mirar qué crea y qué lee. Devuelve (motor, ruta del socket, carpeta temporal)."""
        folder = Path(tempfile.mkdtemp(prefix="apart-", dir=self.home))
        runtime, temporary = folder / "run", folder / "tmp"
        runtime.mkdir(mode=0o700)
        temporary.mkdir(mode=0o700)
        environment = {**self.environment, "XDG_RUNTIME_DIR": str(runtime), "TMPDIR": str(temporary)}
        socket_path = str(runtime / "thermalright-lcd.sock")
        engine = self.start_engine(sandbox.command([self.engine_binary(), *arguments], writable=[self.home],
                                                   overlays=overlays), environment)
        engine.wait_ready(lambda: os.path.exists(socket_path)
                          and client.request("status", path=socket_path, timeout=2).get("ok"))
        return engine, socket_path, temporary

    def fake_sensors(self):
        """Un /sys de mentira con un sensor de CPU que marca 77 °C, para mostrarlo dentro de la
        barrera en lugar de su /sys vacío: quien lo lea lo ve; quien no, no."""
        hwmon = self.home / "fake-sys" / "class" / "hwmon" / "hwmon0"
        hwmon.mkdir(parents=True, exist_ok=True)
        (hwmon / "name").write_text("coretemp\n", encoding="utf-8")
        (hwmon / "temp1_input").write_text("77000\n", encoding="utf-8")
        return self.home / "fake-sys"

    def ask(self, command, args=(), lang="es"):
        locale = "es_ES.UTF-8" if lang == "es" else "en_US.UTF-8"
        with mock.patch.dict(os.environ, {"LC_ALL": locale}):
            return client.request(command, args, path=self.socket_path, timeout=5)

    def raw(self, payload):
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
            connection.settimeout(5)
            connection.connect(self.socket_path)
            connection.sendall(payload)
            data = b""
            with contextlib.suppress(OSError):  # el motor puede cortar la conexión a propósito
                while b"\n" not in data:
                    chunk = connection.recv(65536)
                    if not chunk:
                        break
                    data += chunk
        return data

    def run_engine(self, arguments, timeout=120, environment=None):
        binary = self.engine_binary()
        return subprocess.run(sandbox.command([binary, *arguments], writable=[self.home]),  # noqa: S603  # argv fijo sin shell: bubblewrap con el binario recién compilado
                              env=environment or self.environment, capture_output=True,
                              text=True, timeout=timeout, check=False, stdin=subprocess.DEVNULL)

    def test_self_test_passes(self):
        # Primero el resultado de la compilación (que ya ejecutó la autocomprobación), con
        # todo lo que el motor escribió si falló; después, una ejecución propia.
        self.assertTrue(self.build_result["ok"],
                        "el motor no compila o no pasa su autocomprobación:\n" + self.build_result["message"])
        done = self.run_engine(["--self-test"])
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("PASS", done.stdout)
        self.assertNotIn("FAIL", done.stdout + done.stderr)

    def test_libusb_itself_finds_no_bus_inside_the_barrier(self):
        # Control con la libusb REAL (la misma con la que se compila el motor): un programa
        # que la inicia y pide la lista de dispositivos, ejecutado dentro de la barrera
        # (sin /dev/bus/usb ni /sys/bus/usb). Si la barrera dejara ver el bus, listaría
        # dispositivos; así se sabe que el motor, dentro de ella, no puede alcanzar
        # ninguno. Fuera de la barrera NO se ejecuta: tocaría el bus de esta máquina.
        flags = shlex.split(build.run([build.find_pkg_config(), "--cflags", "--libs", "libusb-1.0"]))
        control = self.home / "control" / "libusb_control"
        try:
            sandbox.compile_c(control.parent, "libusb_control", LIBUSB_CONTROL, ["-o", str(control), *flags])
        except build.BuildError as error:
            self.fail(f"no se pudo compilar el control con libusb: {error}")
        done = sandbox.run([control], self.environment, writable=[self.home], timeout=60)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        match = re.fullmatch(r"init=(-?\d+) devices=(-?\d+)\n", done.stdout)
        self.assertIsNotNone(match, f"el control no dio su resultado: {done.stdout + done.stderr!r}")
        init, devices = (int(value) for value in match.groups())
        self.assertFalse(init == 0 and devices > 0, f"libusb ve {devices} dispositivos dentro de la barrera")

    def test_status_brightness_and_validation(self):
        self.launch()
        status = self.ask("status")
        self.assertTrue(status["ok"], status)
        self.assertEqual(status["device"], "Trofeo Vision")
        self.assertTrue(self.ask("brightness", ["40"])["ok"])
        self.assertEqual(self.ask("status")["state"]["brightness"], 40)
        for bad in ("101", "-1", "x", "", "40; rm"):
            self.assertFalse(self.ask("brightness", [bad])["ok"], bad)
        self.assertEqual(self.ask("status")["state"]["brightness"], 40)
        self.assertFalse(self.ask("no-existe")["ok"])
        self.assertFalse(self.ask("theme", ["../../x"])["ok"])

    def test_reconnect_order_is_accepted_and_leaves_the_engine_running(self):
        # Con --offline no hay USB que reabrir; la lógica de reintento (cada 5 s, orden
        # «reconnect» que reinicia la espera, nunca sin conexión) la ejercita --self-test
        # con una apertura falsa.
        engine = self.launch()
        for _ in range(3):
            self.assertTrue(self.ask("reconnect")["ok"])
            self.assertTrue(self.ask("status")["ok"])
        self.assertIsNone(engine.process.poll())

    def test_messages_follow_the_language_of_each_request(self):
        self.launch()
        self.assertEqual(self.ask("brightness", ["101"], lang="en")["message"], "Invalid action or value")
        self.assertEqual(self.ask("brightness", ["101"], lang="es")["message"], "Acción o valor no válido")

    def test_bad_json_and_oversized_requests_are_refused_without_dying(self):
        self.launch()
        refused = json.loads(self.raw(b"esto no es json\n").decode("utf-8"))
        self.assertFalse(refused["ok"])
        self.assertFalse(json.loads(self.raw(b"[1, 2]\n").decode("utf-8"))["ok"])
        # Más de 8 KiB sin salto de línea: el motor corta la conexión sin responder.
        self.assertEqual(self.raw(b"x" * 20000), b"")
        self.assertTrue(self.ask("status")["ok"])

    def settled_status(self, socket_path, ready, seconds=15):
        """El estado del motor en cuanto `ready(estado)` se cumple; si no llega a cumplirse en
        `seconds`, el último estado (la prueba lo muestra al fallar)."""
        deadline = time.monotonic() + seconds
        while True:
            status = client.request("status", path=socket_path, timeout=5)
            if ready(status) or time.monotonic() > deadline:
                return status
            time.sleep(0.2)

    def test_offline_opens_no_usb_and_reads_neither_the_real_sys_nor_the_real_proc(self):
        # Camino real de --offline (el que usa quien lo lanza), dentro de la barrera, con un
        # /sys de mentira (un sensor de CPU a 77 °C) donde la barrera pone el suyo vacío.
        sensors = self.fake_sensors()
        overlays = [(sensors, "/sys")]
        # Control: el arranque normal, con los mismos sensores, sí los lee, sí lee el /proc de
        # la barrera (la memoria de la máquina) y sí intenta abrir el USB (aquí no hay bus).
        control_engine, control_path, _ = self.launch_apart([], overlays)
        control = self.settled_status(control_path, lambda status: status["usb"]["openCalls"] >= 1
                                      and status["metrics"]["cpuTemp"] == 77)
        control_engine.stop()
        self.assertEqual(control["metrics"]["cpuTemp"], 77, control)
        self.assertGreater(control["metrics"]["ramTotalGiB"], 0, control)
        self.assertGreaterEqual(control["usb"]["openCalls"], 1, control)
        # --offline: ni los sensores del /sys ni la memoria del /proc, y ninguna apertura del
        # USB (que es lo único que inicia libusb) tras varios relojes del motor (125 ms) y al
        # menos un muestreo de métricas (cada segundo).
        engine, path, _ = self.launch_apart(["--offline"], overlays)
        time.sleep(2)
        offline = client.request("status", path=path, timeout=5)
        self.assertTrue(offline["ok"], offline)
        self.assertIsNone(engine.process.poll())
        self.assertEqual(offline["usb"], {"openCalls": 0, "libusbStarted": False}, offline)
        self.assertEqual(offline["metrics"]["cpuTemp"], -1, offline)
        self.assertEqual(offline["metrics"]["ramTotalGiB"], 0, offline)
        self.assertEqual(offline["metrics"]["ram"], 0, offline)

    def test_only_offline_creates_its_temporary_folder_for_the_metrics(self):
        def metric_folders(temporary):
            return [path for path in temporary.iterdir() if (path / "sys").is_dir() and (path / "proc").is_dir()]

        # Arranque normal: tras varios relojes del motor, ninguna carpeta temporal de métricas.
        engine, path, temporary = self.launch_apart([])
        self.settled_status(path, lambda status: status["usb"]["openCalls"] >= 1)
        self.assertEqual(metric_folders(temporary), [], sorted(item.name for item in temporary.iterdir()))
        engine.stop()
        # --offline: exactamente una, con el /sys y el /proc vacíos que el motor lee.
        _, _, temporary = self.launch_apart(["--offline"])
        folders = metric_folders(temporary)
        self.assertEqual(len(folders), 1, sorted(item.name for item in temporary.iterdir()))
        self.assertEqual(list((folders[0] / "sys").iterdir()), [])
        self.assertEqual(list((folders[0] / "proc").iterdir()), [])

    def test_offline_cannot_be_combined_with_probe_or_metrics(self):
        # `--probe` abre el USB y `--metrics` lee el /sys real: con `--offline`, en cualquier
        # orden, el motor se niega antes de hacer nada (ni salida de la orden, ni socket).
        messages = {"es_ES.UTF-8": "No se puede combinar --offline con --probe ni --metrics",
                    "en_US.UTF-8": "--offline cannot be combined with --probe or --metrics"}
        for language, message in messages.items():
            environment = {**self.environment, "LC_ALL": language}
            for option in ("--probe", "--metrics"):
                for arguments in (["--offline", option], [option, "--offline"]):
                    with self.subTest(language=language, arguments=arguments):
                        done = self.run_engine(arguments, timeout=30, environment=environment)
                        self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
                        self.assertEqual(done.stdout, "")
                        self.assertIn(message, done.stderr)
                        self.assertFalse(os.path.exists(self.socket_path))

    def test_offline_stops_when_its_temporary_folder_cannot_be_created(self):
        # TMPDIR apunta a una carpeta que no existe: el motor no sigue con una ruta fija
        # en la raíz, aborta sin abrir el socket.
        missing = self.home / "sin-carpeta-temporal"
        for language, message in (("es_ES.UTF-8", "No se pudo crear la carpeta temporal de --offline"),
                                  ("en_US.UTF-8", "Could not create the temporary folder for --offline")):
            with self.subTest(language=language):
                environment = {**self.environment, "TMPDIR": str(missing), "LC_ALL": language}
                done = self.run_engine(["--offline"], timeout=30, environment=environment)
                self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
                self.assertEqual(done.stdout, "")
                self.assertIn(message, done.stderr)
                self.assertFalse(os.path.exists(self.socket_path))
                self.assertFalse(missing.exists())

    def test_a_second_engine_does_not_steal_the_socket(self):
        # Cada motor corre en su propia barrera (otro espacio de procesos): el aviso de
        # «ya en ejecución» llega por el socket (que el segundo ve porque comparten la
        # carpeta de ejecución), sea o no el candado de archivo el que lo detecte. Quién lo
        # detecta lo demuestran las dos pruebas siguientes.
        first = self.launch()
        second = self.run_engine(["--offline"], timeout=30)
        self.assertEqual(second.returncode, 1, second.stdout + second.stderr)
        self.assertIn("ya está ejecutándose", second.stderr.lower() + second.stdout.lower())
        self.assertIsNone(first.process.poll())
        self.assertTrue(self.ask("status")["ok"])

    def pair_folder(self):
        folder = Path(tempfile.mkdtemp(prefix="pair-", dir=self.home))
        self.addCleanup(shutil.rmtree, folder, True)
        return folder

    def test_the_lock_of_a_live_engine_refuses_a_second_one_even_without_its_socket(self):
        # El candado real (`<socket>.lock`, QLockFile), sin que el socket pueda avisar: con el
        # socket borrado, el segundo motor solo puede negarse por el candado. Los dos motores
        # corren en la MISMA barrera (un solo bwrap, `TWO_ENGINES`), así que sus PID son
        # distintos y el primero está vivo de verdad: el segundo se niega porque comprueba
        # que ese otro proceso existe. La prueba siguiente es la contraria (el primero, muerto).
        folder = self.pair_folder()
        done = sandbox.run(["/usr/bin/bash", "-c", TWO_ENGINES, "bash", self.engine_binary(), self.socket_path, str(folder), "vivo"],
                           self.environment, writable=[self.home], timeout=120)
        def text(name):
            try:
                return (folder / name).read_text(encoding="utf-8", errors="replace")
            except OSError:
                return ""

        report = (f"{done.stdout}\n{done.stderr}\n--- primer motor ---\n{text('first.log')}\n"
                  f"--- segundo motor ---\n{text('second.log')}")
        self.assertEqual(done.returncode, 0, report)
        values = dict(line.split("=", 1) for line in done.stdout.splitlines() if "=" in line)
        first_pid = text("first.pid").strip()
        self.assertTrue(first_pid.isdigit(), report)
        self.assertEqual(values.get("segundo"), "1", report)
        self.assertIn("ya está ejecutándose", text("second.log").lower(), report)
        self.assertEqual(values.get("socket"), "no", "el segundo motor creó el socket pese al candado\n" + report)
        self.assertEqual(values.get("primero"), "vivo", report)
        # El candado sigue siendo el del primero: el segundo no lo quitó por obsoleto.
        self.assertEqual(values.get("candado"), first_pid, report)
        self.assertEqual(values.get("pid"), first_pid, report)

    def test_the_lock_left_by_a_killed_engine_does_not_stop_the_next_one(self):
        # Contraria de la anterior, con el mismo guion y la misma barrera: el primer motor muere
        # de verdad (SIGKILL, recogido con `wait`: su PID ya no existe) y deja su candado en
        # disco; el siguiente motor comprueba que ese proceso no existe, da el candado por
        # obsoleto, lo sustituye por el suyo y arranca. Si el motor solo se negara al ver el
        # archivo, esta prueba fallaría; y si no comprobara el proceso, la anterior.
        folder = self.pair_folder()
        engine = self.start_engine(
            sandbox.command(["/usr/bin/bash", "-c", TWO_ENGINES, "bash", self.engine_binary(), self.socket_path, str(folder), "muerto"],
                            writable=[self.home]), self.environment)
        lock = Path(self.socket_path + ".lock")

        def lock_owner():
            try:
                return lock.read_text(encoding="utf-8").split("\n")[0]
            except OSError:
                return ""

        def first_pid():
            try:
                return (folder / "first.pid").read_text(encoding="utf-8").strip()
            except OSError:
                return ""

        def first_log():
            try:
                return (folder / "first.log").read_text(encoding="utf-8", errors="replace")
            except OSError:
                return ""

        def with_first(message):
            # La salida del primer motor (la del segundo y la del guion ya van en el registro
            # del bwrap): si el primero cae antes de estar listo, aquí está la causa.
            return f"{message}\n--- primer motor ---\n{first_log()}"

        # Listo es: el candado ya es de otro PID que el del primero (muerto) y el segundo contesta.
        # Antes, el socket y el candado pueden ser todavía los del primero. Plazo de 60 s (600
        # vueltas de 0,1 s): caben la espera del primero (hasta 30 s en el guion) y el arranque
        # del segundo, también en una máquina lenta.
        try:
            engine.wait_ready(lambda: first_pid().isdigit() and lock_owner().isdigit() and lock_owner() != first_pid()
                              and client.request("status", path=self.socket_path, timeout=2).get("ok"), attempts=600)
        except AssertionError as error:
            raise AssertionError(with_first(str(error))) from error
        self.assertIsNone(engine.process.poll(), with_first(engine.report()))
        self.assertNotEqual(lock_owner(), first_pid(), with_first("el candado sigue siendo el del motor muerto\n" + engine.report()))
        self.assertTrue(self.ask("status")["ok"], with_first(engine.report()))

    def test_a_lock_of_a_process_that_does_not_exist_does_not_stop_the_engine(self):
        # Un candado que dejó un motor muerto (su PID ya no existe en la barrera) no impide
        # arrancar: el motor lo da por obsoleto, lo retira y escribe el suyo. El candado no se
        # escribe a mano (el formato es el que QLockFile da a cada versión de Qt, y un formato
        # que no reconociera lo trataría de otro modo): lo escribe un motor real (modo `copia`
        # del guion, que lo guarda y mata al motor) y aquí solo se cambia su primera línea, el
        # PID, por uno que no existe en la barrera nueva. El resto (aplicación, equipo,
        # identificadores) es el real, así que lo único que puede dejarlo obsoleto es que su
        # proceso no exista.
        folder = self.pair_folder()
        done = sandbox.run(["/usr/bin/bash", "-c", TWO_ENGINES, "bash", self.engine_binary(), self.socket_path, str(folder), "copia"],
                           self.environment, writable=[self.home], timeout=120)
        try:
            first_log = (folder / "first.log").read_text(encoding="utf-8", errors="replace")
        except OSError:
            first_log = ""
        report = f"{done.stdout}\n{done.stderr}\n--- primer motor ---\n{first_log}"
        self.assertEqual(done.returncode, 0, report)
        try:
            real = (folder / "lock.real").read_text(encoding="utf-8")
        except OSError as error:
            self.fail(f"el guion no guardó el candado real: {error}\n{report}")
        fields = real.split("\n")
        self.assertTrue(fields[0].isdigit(), f"el candado real no empieza por un PID: {real!r}")
        self.assertGreaterEqual(len([field for field in fields if field]), 3, f"el candado real tiene menos campos de los esperados: {real!r}")
        dead = 999999
        self.assertNotEqual(fields[0], str(dead))
        # El motor matado dejó también su socket: se retira para que solo quede el candado.
        Path(self.socket_path).unlink(missing_ok=True)
        lock = Path(self.socket_path + ".lock")
        lock.write_text("\n".join([str(dead), *fields[1:]]), encoding="utf-8")
        engine = self.launch()  # falla con la salida del motor si el candado lo detuvo
        self.assertIsNone(engine.process.poll())
        self.assertNotEqual(lock.read_text(encoding="utf-8").split("\n")[0], str(dead))
        self.assertTrue(self.ask("status")["ok"])


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0]])
