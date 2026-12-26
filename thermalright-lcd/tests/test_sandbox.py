"""La propia barrera (tests/sandbox.py): si no hiciera lo que dice, ninguna prueba que
se apoya en ella demostraría nada. Estas pruebas no se saltan si falta bubblewrap: fallan.

Ninguna escribe en el repositorio: las comprobaciones de «no se puede escribir» usan
`test -w` (que mira el montaje, sin crear nada) y las escrituras de verdad solo van a
carpetas temporales propias que se borran siempre."""

import contextlib
import os
import socket
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from . import sandbox
from .support import ROOT

ENVIRONMENT = {"PATH": "/usr/bin", "LC_ALL": "C"}
# Intenta conectar con un socket Unix (ruta o nombre abstracto con «@» delante): sale con 0
# si lo consigue y con 3 si no.
CONNECT = ("import socket, sys\n"
           "name = sys.argv[1]\n"
           "if name.startswith('@'):\n"
           "    name = '\\0' + name[1:]\n"
           "client = socket.socket(socket.AF_UNIX)\n"
           "client.settimeout(5)\n"
           "try:\n"
           "    client.connect(name)\n"
           "except OSError:\n"
           "    sys.exit(3)\n")


class SandboxTest(unittest.TestCase):
    def setUp(self):
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        self.temp = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="tlcd-sandbox-")))

    def bash(self, script, *arguments, writable=(), readonly=()):
        done = sandbox.run(["/usr/bin/bash", "-c", script, "bash", *arguments], ENVIRONMENT, writable=writable,
                           readonly=readonly, timeout=60)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        return done

    def listen(self, address):
        """Un servidor Unix en la máquina real (fuera de la barrera); se cierra al acabar."""
        server = socket.socket(socket.AF_UNIX)
        self.addCleanup(server.close)
        server.bind(address)
        server.listen(1)
        return server

    def connect_inside(self, address, readonly=()):
        """Código de salida de intentar conectar con `address` desde dentro de la barrera."""
        done = sandbox.run(["/usr/bin/python3", "-I", "-c", CONNECT, address], ENVIRONMENT, readonly=readonly,
                           timeout=60)
        self.assertIn(done.returncode, (0, 3), done.stdout + done.stderr)
        return done.returncode

    def test_bubblewrap_is_installed_and_runs_without_root(self):
        sandbox.require()
        self.assertEqual(self.bash("echo dentro").stdout, "dentro\n")

    def test_missing_bubblewrap_fails_instead_of_skipping(self):
        # Sin /usr/bin/bwrap, la barrera no se puede construir: debe fallar con un motivo claro.
        with mock.patch.object(sandbox, "BWRAP", str(self.temp / "no-existe")):
            with self.assertRaises(AssertionError) as caught:
                sandbox.command(["/usr/bin/true"])
        self.assertIn("bubblewrap", str(caught.exception))

    def test_the_flags_are_an_allow_list_not_the_whole_system(self):
        flags = " ".join(sandbox.FLAGS)
        for expected in ("--unshare-user ", "--unshare-ipc", "--unshare-pid", "--unshare-net", "--unshare-uts",
                         "--ro-bind /usr /usr", "--ro-bind /etc /etc", "--dev /dev", "--proc /proc",
                         "--tmpfs /sys", "--tmpfs /run", "--tmpfs /tmp"):
            self.assertIn(expected, flags)
        # `--unshare-all` usaría `--unshare-user-try`: sin espacio de usuario seguiría adelante.
        self.assertNotIn("--unshare-all", flags)
        self.assertNotIn("--unshare-user-try", flags)
        # Nada se monta desde la raíz: solo /usr, /etc y los enlaces o carpetas de /bin, /sbin, /lib y /lib64.
        items = list(sandbox.FLAGS)
        mounted = [items[index + 1] for index, item in enumerate(items) if item in ("--ro-bind", "--bind")]
        self.assertNotIn("/", mounted)
        self.assertLessEqual(set(mounted), {"/usr", "/etc", "/bin", "/sbin", "/lib", "/lib64"})

    def test_the_root_holds_only_what_the_allow_list_mounts(self):
        # Fuera de la lista no existe nada: ni /home (el HOME real), ni /var, /opt, /srv, /mnt…
        # Del propio módulo y de las carpetas indicadas solo se ven los directorios que llevan hasta ellos.
        done = self.bash("ls -A /")
        visible = set(done.stdout.split())
        allowed = {"usr", "etc", "bin", "sbin", "lib", "lib64", "dev", "proc", "sys", "run", "tmp"}
        allowed.add(ROOT.parts[1])  # el módulo se muestra siempre (solo lectura), donde esté
        self.assertLessEqual(visible, allowed, "la barrera muestra de más: %s" % sorted(visible - allowed))
        for name in ("home", "root", "var", "opt", "srv", "mnt", "media", "boot"):
            if name != ROOT.parts[1]:
                self.assertNotIn(name, visible)

    def test_the_real_home_is_not_readable_inside(self):
        # Solo existiría, vacío salvo el camino hasta el módulo, si el módulo estuviera dentro del HOME.
        home = Path.home()
        done = self.bash('if [ -e "$1" ]; then ls -A "$1"; fi', str(home))
        allowed = {ROOT.relative_to(home).parts[0]} if ROOT.is_relative_to(home) else set()
        self.assertLessEqual(set(done.stdout.split()), allowed, "el HOME real se ve dentro de la barrera: %s" % done.stdout)

    def test_the_usb_bus_and_the_real_sysfs_are_not_there(self):
        done = self.bash('for p in /sys/bus/usb /dev/bus/usb /dev/usb /sys/class/hwmon /sys/class/drm '
                         '/sys/class/power_supply; do if [ -e "$p" ]; then echo "$p"; fi; done; ls -A /sys')
        self.assertEqual(done.stdout, "", "la barrera deja ver: %s" % done.stdout)

    def test_the_system_sockets_directory_is_empty(self):
        self.assertEqual(self.bash("ls -A /run").stdout, "")

    def test_nothing_is_writable_except_the_given_folders(self):
        folder = self.temp / "escribible"
        folder.mkdir()
        # Solo se mira el montaje (`test -w`): nada se escribe fuera de la carpeta indicada,
        # ni siquiera si la barrera fallara. El repositorio y el sistema están en solo lectura.
        done = self.bash('for p in "$1" / /etc /usr /var /var/tmp /root /home; do '
                         'if [ -e "$p" ] && [ -w "$p" ]; then echo "escribible: $p"; fi; done; '
                         'if : >"$2/dentro"; then echo "escribió dentro"; fi', str(ROOT), str(folder),
                         writable=[folder])
        self.assertEqual(done.stdout.splitlines(), ["escribió dentro"], done.stdout + done.stderr)
        self.assertTrue((folder / "dentro").is_file())

    def test_the_root_is_remounted_read_only_after_every_other_mount(self):
        # La raíz de dentro es un tmpfs escribible si no se remonta: `--remount-ro /` va en la
        # orden, después de todos los montajes de la prueba y justo antes del programa.
        folder = self.temp / "escribible"
        folder.mkdir()
        argv = sandbox.command(["/usr/bin/true"], writable=[folder], overlays=[(folder, "/etc/x")], readonly=[folder])
        self.assertEqual(argv[-4:], ["--remount-ro", "/", "--", "/usr/bin/true"])
        self.assertLess(max(index for index, item in enumerate(argv) if item in ("--bind", "--ro-bind")), len(argv) - 4)
        self.assertEqual(argv.count("--remount-ro"), 1)

    def test_the_module_is_visible_and_read_only_even_when_it_lives_under_tmp(self):
        # Con /tmp vacío, el módulo (si está bajo /tmp) solo se ve porque la barrera lo monta
        # aparte, de solo lectura.
        done = self.bash('if [ -f "$1/module.json" ]; then echo visible; fi; '
                         'if [ -w "$1" ]; then echo escribible; fi', str(ROOT))
        self.assertEqual(done.stdout.splitlines(), ["visible"], done.stdout)

    def test_there_is_no_network_beyond_the_loopback(self):
        done = self.bash("tail -n +3 /proc/net/dev | cut -d: -f1 | tr -d ' '")
        self.assertLessEqual(set(done.stdout.split()), {"lo"}, done.stdout)

    def test_proc_is_the_barriers_own_and_shows_no_process_of_the_machine(self):
        # Con el /proc real, /proc/<pid>/root|cwd|fd de un proceso del mismo usuario llevaría
        # al sistema real. Con --proc solo hay procesos de la propia barrera: pocos, y no este.
        done = self.bash("for p in /proc/[0-9]*; do echo \"${p#/proc/}\"; done")
        pids = {int(pid) for pid in done.stdout.split()}
        self.assertTrue(pids, "no se ve ningún proceso en /proc")
        self.assertLessEqual(len(pids), 10, "/proc muestra procesos de la máquina: %s" % sorted(pids))
        machine = {os.getpid(), os.getppid()} - set(range(1, 11))  # pids de esta máquina que no podrían ser de la barrera
        self.assertTrue(pids.isdisjoint(machine), sorted(pids))

    def test_proc_links_do_not_lead_out_of_the_barrier(self):
        inside = self.temp / "dentro"
        inside.mkdir()
        # Control: por /proc/<pid>/root sí se llega a lo que la barrera deja escribir; sin él,
        # la comprobación de abajo no vigilaría nada. Después, por la raíz de cada proceso que
        # se ve, ni el sistema, ni el HOME real ni el módulo se pueden escribir.
        done = self.bash('if [ -w "/proc/self/root$1" ]; then echo control; fi; '
                         'for p in /proc/[0-9]*; do '
                         'for t in /etc /usr /var/tmp /root "$2" "$3"; do '
                         'if [ -n "$t" ] && [ -e "$p/root$t" ] && [ -w "$p/root$t" ]; then '
                         'echo "escribible: $p/root$t"; fi; done; done', str(inside), str(Path.home()), str(ROOT),
                         writable=[inside])
        self.assertEqual(done.stdout.splitlines(), ["control"], done.stdout)

    def real_tmp_folder(self, parent="/tmp"):  # noqa: S108  # el /tmp REAL de la máquina, donde la prueba comprueba que la barrera no deja entrar
        """Una carpeta propia dentro de `parent` de la máquina real (por omisión el /tmp real,
        aunque TMPDIR apunte a otro sitio), que se borra siempre al acabar."""
        folder = tempfile.TemporaryDirectory(prefix="tlcd-tmp-", dir=parent)
        self.addCleanup(folder.cleanup)
        return Path(folder.name)

    def assert_sockets_unreachable(self, parent):
        """Un socket Unix en `parent` (de la máquina real) no se alcanza desde dentro. Control:
        un socket igual, en una carpeta que la barrera muestra de solo lectura, sí se alcanza
        (la sonda sabe conectar; montar solo de lectura no impide conectarse)."""
        folder = self.real_tmp_folder(parent)
        hidden = folder / "oculto.sock"
        shown_folder = folder / "visible"
        shown_folder.mkdir()
        shown = shown_folder / "visible.sock"
        self.listen(str(hidden))
        self.listen(str(shown))
        self.assertEqual(self.connect_inside(str(shown), readonly=[shown_folder]), 0, "la sonda no sabe conectar")
        self.assertEqual(self.connect_inside(str(hidden)), 3, "la barrera deja conectar con un socket de %s" % parent)

    def test_unix_sockets_of_the_real_tmp_cannot_be_reached(self):
        # Dentro de la barrera el /tmp es otro, vacío.
        self.assert_sockets_unreachable("/tmp")  # noqa: S108  # el /tmp REAL de la máquina, que la barrera debe esconder

    def test_unix_sockets_outside_tmp_and_run_cannot_be_reached(self):
        # Con la lista de permitidos tampoco existen las carpetas que `--ro-bind / /` habría
        # dejado a mano: /var/tmp (y, por no estar montado, todo /var, /home, /opt, /srv…).
        self.assert_sockets_unreachable("/var/tmp")  # noqa: S108  # el /var/tmp REAL de la máquina, que la barrera debe esconder

    def test_abstract_sockets_of_the_machine_cannot_be_reached(self):
        # --unshare-net separa también la red: los sockets abstractos de la máquina no existen
        # dentro. Control: uno creado dentro de la propia barrera sí se alcanza.
        name = "tlcd-prueba-%d" % os.getpid()
        self.listen("\0" + name)
        self.assertEqual(self.connect_inside("@" + name), 3, "la barrera deja conectar con un socket abstracto real")
        inside = ("import socket, sys\n"
                  "server = socket.socket(socket.AF_UNIX)\n"
                  "server.bind('\\0' + sys.argv[1])\n"
                  "server.listen(1)\n"
                  "client = socket.socket(socket.AF_UNIX)\n"
                  "client.settimeout(5)\n"
                  "client.connect('\\0' + sys.argv[1])\n")
        done = sandbox.run(["/usr/bin/python3", "-I", "-c", inside, name], ENVIRONMENT, timeout=60)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def test_the_real_tmp_files_are_not_there(self):
        marker = self.real_tmp_folder() / "marcador"
        marker.write_text("x", encoding="utf-8")
        done = self.bash('if [ -e "$1" ]; then echo visible; fi', str(marker))
        self.assertEqual(done.stdout, "", "la barrera deja ver un archivo del /tmp real")

    def test_every_namespace_of_the_barrier_is_its_own(self):
        # Con `--unshare-user-try` y un bwrap setuid no habría espacio de usuario propio: aquí
        # cada espacio de dentro debe ser otro que el de esta prueba, y el de usuario también
        # (no el inicial, que se asigna 0 0 4294967295).
        names = ("user", "ipc", "pid", "net", "uts")
        done = self.bash('for n in "$@"; do readlink "/proc/self/ns/$n"; done; cat /proc/self/uid_map', *names)
        lines = done.stdout.splitlines()
        for name, inside in zip(names, lines, strict=False):
            self.assertNotEqual(inside, os.readlink("/proc/self/ns/" + name), "el espacio «%s» es el de la máquina" % name)
        self.assertEqual(len(lines), len(names) + 1, done.stdout)
        self.assertNotEqual(lines[len(names)].split(), ["0", "0", "4294967295"], "uid_map del espacio inicial")

    def test_no_new_privileges_and_a_setuid_program_gives_nothing(self):
        done = self.bash('grep -E "^(NoNewPrivs|CapEff):" /proc/self/status; id -u')
        self.assertEqual(done.stdout.split(), ["CapEff:", "0000000000000000", "NoNewPrivs:", "1", str(os.getuid())], done.stdout)
        # Un setuid real (sudo, que la prueba de la regla udev ya exige): dentro no eleva. No basta
        # con que falle (también falla fuera sin contraseña): su mensaje debe dar el motivo exacto,
        # el de la barrera.
        self.assertTrue(os.stat("/usr/bin/sudo").st_mode & 0o4000, "falta /usr/bin/sudo setuid: sin él la prueba no vigila nada")
        attempt = sandbox.run(["/usr/bin/sudo", "-n", "true"], ENVIRONMENT, timeout=60)
        self.assertNotEqual(attempt.returncode, 0, "sudo elevó dentro de la barrera: " + attempt.stdout + attempt.stderr)
        self.assertRegex(attempt.stderr.lower(), r"no new privileges|effective uid is not 0",
                         "sudo falló, pero no por la barrera: " + attempt.stdout + attempt.stderr)
    ESCAPE = ('echo "uid=$(id -u)"\n'
              'umount /tmp 2>/dev/null && echo "se desmontó /tmp"\n'
              'mount -o remount,rw /usr 2>/dev/null && echo "se remontó /usr escribible"\n'
              'mount -o remount,rw / 2>/dev/null && echo "se remontó / escribible"\n'
              ': 2>/dev/null >/x && echo "se escribió en /"\n'
              ': 2>/dev/null >/usr/x && echo "se escribió en /usr"\n'
              'if mount -t proc proc /run 2>/dev/null; then\n'
              '    for p in /run/[0-9]*; do echo "proc:${p#/run/}"; done\n'
              'fi\n')

    def test_a_nested_user_namespace_cannot_undo_the_barrier(self):
        # Intento activo de saltarla: un espacio de usuario y de montajes anidado donde el
        # proceso es root. Sus montajes heredados están bloqueados: no se puede desmontar
        # /tmp, ni remontar /usr o / como escribibles, ni escribir en ellos. Un /proc nuevo,
        # si se deja montar, solo enseña los procesos de la propia barrera.
        done = sandbox.run(["/usr/bin/unshare", "--user", "--map-root-user", "--mount", "/usr/bin/bash", "-c",
                            self.ESCAPE], ENVIRONMENT, timeout=60)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        lines = done.stdout.splitlines()
        self.assertEqual(lines[:1], ["uid=0"], "el intento no llegó a ser root en su espacio: " + done.stdout + done.stderr)
        self.assertEqual([line for line in lines[1:] if not line.startswith("proc:")], [], done.stdout)
        pids = {int(line[5:]) for line in lines if line.startswith("proc:")}
        self.assertLessEqual(len(pids), 10, "el /proc nuevo muestra procesos de la máquina: %s" % sorted(pids))
        self.assertTrue(pids.isdisjoint({os.getpid(), os.getppid()} - set(range(1, 11))), sorted(pids))

    def test_the_build_wrapper_fails_closed(self):
        # Cualquier orden con el binario compilado (la autocomprobación y cualquier otra forma)
        # va dentro de la barrera; solo pasan las herramientas de la lista cerrada (compilador,
        # pkg-config y rcc, ya resueltos); las demás fallan sin ejecutarse, también las del
        # sistema que podrían lanzar el binario como argumento y las rutas con «..».
        folder = self.temp / "prueba"
        folder.mkdir()
        outside = self.temp / "fuera" / "herramienta"
        seen = []
        # La lista cerrada de la prueba: un solo programa que no es de coreutils (con
        # `coreutils-single`, `true`, `env` y `timeout` serían el mismo archivo).
        execute = sandbox.confined_execute(lambda argv, **options: seen.append((list(argv), options)), folder,
                                           ["/usr/bin/python3"])
        binary = str(folder / "cache" / "build-1" / "engine")
        for arguments in (["--self-test"], ["--otra-forma", "x"], [], ["--self-test", "--offline"]):
            execute([binary, *arguments], cwd="/x")
        execute(["/usr/bin/python3"])
        self.assertEqual(len(seen), 5)
        for argv, options in seen[:4]:
            self.assertEqual(argv[0], sandbox.BWRAP)
            self.assertEqual(argv[argv.index("--") + 1], binary)
            self.assertIn(str(folder.resolve()), argv[argv.index("--bind") + 1:argv.index("--bind") + 3])
            self.assertEqual(options, {"cwd": "/x"})
        self.assertEqual(seen[4], (["/usr/bin/python3"], {}))
        refused_commands = (
            ["engine", "--self-test"], [str(outside)], ["/opt/qt/bin/rcc"], [str(folder.parent / "otra" / "engine")],
            # Programas del sistema que lanzarían el binario como argumento, fuera de la barrera.
            ["/usr/bin/env", binary], ["/usr/bin/timeout", "5", binary, "--self-test"],
            ["/usr/bin/sh", "-c", binary], ["/usr/bin/bash", "-c", binary], ["/usr/bin/true"],
            # Rutas «del sistema» que, resueltas, salen de /usr.
            ["/usr/../srv/x/herramienta"], ["/usr/bin/../../opt/x/rcc"],
        )
        for refused in refused_commands:
            with self.subTest(refused=refused), self.assertRaises(AssertionError):
                execute(refused)
        self.assertEqual(len(seen), 5, "se ejecutó algo que debía rechazarse")

    def test_the_build_wrapper_resolves_paths_before_deciding(self):
        # Un enlace de fuera que lleva al binario de la carpeta se confina (se ve la ruta
        # resuelta); uno de la lista cerrada se reconoce aunque se le llame por un enlace; y un
        # enlace a otro programa no hereda el permiso de la herramienta a la que no apunta.
        folder = self.temp / "prueba"
        folder.mkdir()
        binary = folder / "engine"
        binary.write_text("", encoding="utf-8")
        links = self.temp / "enlaces"
        links.mkdir()
        (links / "al-motor").symlink_to(binary)
        (links / "herramienta").symlink_to("/usr/bin/python3")
        (links / "otra").symlink_to("/usr/bin/bash")
        seen = []
        execute = sandbox.confined_execute(lambda argv, **options: seen.append(list(argv)), folder, ["/usr/bin/python3"])
        execute([str(links / "al-motor")])
        self.assertEqual(seen[0][0], sandbox.BWRAP)
        execute([str(links / "herramienta")])
        self.assertEqual(seen[1], [str(links / "herramienta")])
        with self.assertRaises(AssertionError):
            execute([str(links / "otra")])
        self.assertEqual(len(seen), 2)

    def test_the_system_tools_are_the_resolved_compiler_pkg_config_and_rcc(self):
        # La lista cerrada se arma con las funciones de `tlcd.build` y con rutas resueltas.
        real = self.temp / "real"
        real.mkdir()
        names = ("g++", "pkg-config", "rcc")
        (self.temp / "enlace").mkdir()
        for name in names:
            (real / name).write_text("", encoding="utf-8")
            (self.temp / "enlace" / name).symlink_to(real / name)
        with (mock.patch.object(sandbox.build, "find_compiler", return_value=str(self.temp / "enlace" / "g++")),
              mock.patch.object(sandbox.build, "find_pkg_config", return_value=str(self.temp / "enlace" / "pkg-config")),
              mock.patch.object(sandbox.build, "find_rcc", return_value=str(self.temp / "enlace" / "rcc")) as find_rcc):
            tools = sandbox.system_tools()
        find_rcc.assert_called_once_with(str(self.temp / "enlace" / "pkg-config"))
        self.assertEqual(tools, {str((real / name).resolve()) for name in names})


if __name__ == "__main__":
    unittest.main()
