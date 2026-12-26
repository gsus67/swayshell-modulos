"""Comportamiento de scripts/install-udev.sh, ejecutado de verdad pero dentro de la barrera
de bubblewrap (tests/sandbox.py) y sin que ninguna orden elevada llegue a lanzarse nunca.

La barrera (una lista de permitidos: sin red, sin /dev/bus/usb, /proc propio, /sys, /run y
/tmp vacíos, solo /usr y /etc de solo lectura y una carpeta temporal propia de la prueba
escribible; el HOME real, /var… no existen dentro) impide por sí misma que el guion cambie
nada de esta máquina, aunque algo fallara. Que no se pueda saltar (sin privilegios nuevos,
espacios de nombres propios, montajes bloqueados) lo comprueban las pruebas activas de
tests/test_sandbox.py. Además, encima de
cada herramienta de elevación o de administración de la lista RECORDED (sudo, pkexec,
doas, su, run0, systemd-run, machinectl, udevadm e install) que existe en
/usr/bin se monta, solo dentro de la barrera, un registrador que NO ejecuta nada:
escribe una línea «ELEVATED» con la ruta con que se le llamó y sus argumentos, y sale con
éxito. Otra carpeta con los mismos registradores va la primera en el PATH: una llamada por
nombre (sin la ruta absoluta) queda anotada con otra ruta y la prueba falla. Lo demás que
usa el guion sin privilegios (python3, mktemp, cat, rm, id, dirname) se ejecuta de verdad,
dentro de la barrera.

Lo que la prueba no puede detectar: una herramienta de elevación que no esté en esa
lista; en ese caso solo la barrera impide el efecto, pero la prueba no lo vería.
Sin bubblewrap, o sin /usr/bin/sudo, estas pruebas FALLAN; no se saltan."""

import contextlib
import os
import re
import shutil
import tempfile
import unittest
from pathlib import Path

from tlcd import devices

from . import sandbox
from .support import ROOT

SCRIPT = ROOT / "scripts" / "install-udev.sh"
RULE = "/etc/udev/rules.d/70-thermalright-lcd.rules"
SUDO = "/usr/bin/sudo"
MARK = "ELEVATED"
# Herramientas cuyas llamadas se anotan en lugar de ejecutarse (las que existan en el sistema).
RECORDED = ("sudo", "pkexec", "doas", "su", "run0", "systemd-run", "machinectl", "udevadm", "install")
MESSAGES = {  # idioma → (uso, regla eliminada)
    "en_US.UTF-8": ("Usage:", "udev rule removed."),
    "es_ES.UTF-8": ("Uso:", "Regla udev eliminada."),
}
RECORDER = """#!/usr/bin/bash
# Registrador de pruebas: no ejecuta nada de lo que se le pide.
printf '%s\\t%s' "ELEVATED" "$0"
for argument in "$@"; do printf '\\t%s' "$argument"; done
printf '\\n'
"""
# El aviso exacto de bash cuando el idioma no está instalado en esta máquina; no es del
# guion y depende de los idiomas del sistema donde se prueba. Cualquier otra línea de
# stderr cuenta como error.
SETLOCALE = re.compile(
    r"^(?:/usr/bin/bash|bash): (?:line \d+: )?warning: setlocale: "
    r"(?:LC_[A-Z]+|LANG): cannot change locale \((?:es_ES|en_US)\.UTF-8\)(?:: No such file or directory)?$")


def script_errors(text):
    """El stderr sin los avisos exactos de bash por un idioma no instalado."""
    return "\n".join(line for line in text.splitlines() if not SETLOCALE.fullmatch(line))


def markers(stdout):
    """Las llamadas anotadas por los registradores: listas [ruta con que se llamó, argumentos…]."""
    return [line.split("\t")[1:] for line in stdout.splitlines() if line.startswith(MARK + "\t")]


class InstallScriptTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        sandbox.require()  # sin la barrera la prueba falla; no se salta
        cls.stack = contextlib.ExitStack()
        cls.addClassCleanup(cls.stack.close)
        cls.temp = Path(cls.stack.enter_context(tempfile.TemporaryDirectory(prefix="tlcd-udev-")))
        cls.work = cls.temp / "tmp"  # TMPDIR del guion: lo único escribible
        cls.work.mkdir(mode=0o700)
        recorder = cls.temp / "recorder"
        recorder.write_text(RECORDER, encoding="utf-8")
        recorder.chmod(0o755)
        cls.pathfakes = cls.temp / "pathfakes"
        cls.pathfakes.mkdir(mode=0o700)
        cls.overlays = []
        for name in RECORDED:
            path = "/usr/bin/" + name
            if os.path.exists(path):
                shutil.copyfile(recorder, cls.pathfakes / name)
                (cls.pathfakes / name).chmod(0o755)
                overlay = (recorder, os.path.realpath(path))  # run0 puede ser un enlace a systemd-run
                if overlay not in cls.overlays:
                    cls.overlays.append(overlay)
        cls.present = [name for name in RECORDED if os.path.exists("/usr/bin/" + name)]

    def setUp(self):
        if "sudo" not in self.present:
            self.fail("falta %s: sin él la prueba no puede comprobar que el guion lo llama por la ruta "
                      "absoluta (el guion lo exige; instala el paquete sudo de Fedora)" % SUDO)

    def environment(self, language="es_ES.UTF-8"):
        return {"LANG": language, "PATH": "%s:/usr/bin" % self.pathfakes, "TMPDIR": str(self.work),
                "HOME": str(self.temp)}

    def run_in_barrier(self, command, language="es_ES.UTF-8"):
        """Ejecuta `command` dentro de la barrera con los registradores montados."""
        # La carpeta de registradores se muestra aparte: está bajo /tmp, que dentro está vacío.
        return sandbox.run(command, self.environment(language), writable=[self.work], overlays=self.overlays,
                           readonly=[self.pathfakes], timeout=60)

    def run_script(self, arguments, language="es_ES.UTF-8"):
        return self.run_in_barrier(["/usr/bin/bash", str(SCRIPT), *arguments], language)

    def assert_nothing_left_in_tmp(self):
        self.assertEqual(sorted(path.name for path in self.work.iterdir()), [], "el guion dejó archivos temporales")

    def test_control_the_recorders_catch_every_way_of_elevating(self):
        # Sin este control un registro vacío no demostraría nada: los registradores deben
        # estar montados, anotar las llamadas por ruta absoluta, por variable, por
        # sustitución de órdenes y por nombre (y distinguir esta última por su ruta), y
        # dejar pasar las órdenes normales.
        others = ["/usr/bin/" + name for name in self.present if name != "sudo"]
        done = self.run_in_barrier([
            "/usr/bin/bash", "-c",
            'S=/usr/bin/sudo; "$S" -- /usr/bin/true; echo "$(/usr/bin/sudo -- /usr/bin/true)"; '
            'sudo -- /usr/bin/true; for tool in "$@"; do "$tool" /usr/bin/true; done; id -u',
            "control", *others])
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        calls = markers(done.stdout)
        self.assertEqual([call[0] for call in calls[:2]], [SUDO, SUDO])
        self.assertEqual(calls[2][0], str(self.pathfakes / "sudo"), "la llamada por nombre no se distingue")
        self.assertEqual([call[0] for call in calls[3:]], others)
        self.assertTrue(all(call[1:] and call[-1] == "/usr/bin/true" for call in calls), calls)
        # Lo normal sí se ejecutó de verdad: la última línea es el usuario.
        self.assertEqual(done.stdout.splitlines()[-1], str(os.geteuid()))
        self.assertEqual(script_errors(done.stderr), "")

    def test_the_readme_lists_exactly_the_recorded_tools(self):
        # La documentación promete lo que esta prueba respalda: cada herramienta de RECORDED
        # aparece en el README, y el README no nombra ninguna que no esté en RECORDED.
        text = (ROOT / "README.md").read_text(encoding="utf-8")
        paragraph = text[text.index("`tests/test_install_script.py` ejecuta"):]
        paragraph = paragraph[:paragraph.index("\n\n")].replace("\n", " ")
        listed = re.search(r"que exista en el sistema \(([^)]*)\)", paragraph)
        self.assertIsNotNone(listed, "el README no lista las herramientas anotadas")
        self.assertEqual(tuple(re.findall(r"`(?:/usr/bin/)?([a-z0-9-]+)`", listed.group(1))), RECORDED)

    def test_the_setlocale_filter_only_drops_the_exact_bash_warning(self):
        warning = "/usr/bin/bash: warning: setlocale: LC_ALL: cannot change locale (es_ES.UTF-8)"
        long_warning = ("bash: warning: setlocale: LC_CTYPE: cannot change locale (en_US.UTF-8): "
                        "No such file or directory")
        self.assertEqual(script_errors(warning + "\n" + long_warning), "")
        for real in ("install-udev.sh: line 3: setlocale: algo fallo", "falló setlocale",
                     "/usr/bin/bash: warning: setlocale: LC_ALL: cannot change locale (es_ES.UTF-8) y más",
                     "/usr/bin/sudo: orden no encontrada"):
            self.assertEqual(script_errors(warning + "\n" + real), real)

    def test_remove_runs_only_the_two_expected_commands_through_absolute_sudo(self):
        for language, (_usage, removed) in MESSAGES.items():
            with self.subTest(language=language):
                done = self.run_script(["--remove"], language)
                if os.geteuid() == 0:  # como administrador se niega antes de mirar los argumentos
                    self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
                    self.assertEqual(markers(done.stdout), [])
                    continue
                self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
                self.assertEqual(markers(done.stdout), [
                    [SUDO, "--", "/usr/bin/rm", "-f", "--", RULE],
                    [SUDO, "--", "/usr/bin/udevadm", "control", "--reload-rules"],
                ])
                self.assertIn(removed, done.stdout)
                self.assertEqual(script_errors(done.stderr), "")
                self.assert_nothing_left_in_tmp()

    def test_install_elevates_only_the_expected_commands_and_shows_the_rule_first(self):
        for language in MESSAGES:
            with self.subTest(language=language):
                done = self.run_script([], language)
                if os.geteuid() == 0:
                    self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
                    self.assertEqual(markers(done.stdout), [])
                    continue
                self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
                commands = markers(done.stdout)
                triggers = [[SUDO, "--", "/usr/bin/udevadm", "trigger", "--subsystem-match=usb",
                             "--attr-match=idVendor=%04x" % device["vendor"],
                             "--attr-match=idProduct=%04x" % device["product"], "--action=add"]
                            for device in devices.DEVICES]
                self.assertEqual(len(commands), 2 + len(triggers), commands)
                self.assertEqual(commands[0][:3], [SUDO, "--", "/usr/bin/install"])
                self.assertEqual(commands[1], [SUDO, "--", "/usr/bin/udevadm", "control", "--reload-rules"])
                self.assertEqual(commands[2:], triggers)
                self.assertEqual(script_errors(done.stderr), "")
                # El orden en la salida estándar: la regla entera se muestra antes de la
                # primera orden elevada.
                self.assertIn(devices.udev_rules(), done.stdout)
                self.assertLess(done.stdout.index(devices.udev_rules()), done.stdout.index(MARK + "\t"))
                # Tras terminar, el guion borró su carpeta de trabajo.
                self.assert_nothing_left_in_tmp()

    def test_install_passes_the_generated_rule_file_and_the_final_path_to_install(self):
        if os.geteuid() == 0:
            self.skipTest("como administrador el guion se niega antes de instalar")
        done = self.run_script([])
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        install = markers(done.stdout)[0]
        # [sudo, --, install, -m, 0644, -o, root, -g, root, --, <origen>, <destino>]
        self.assertEqual(len(install), 12, install)
        self.assertEqual(install[:10], [SUDO, "--", "/usr/bin/install", "-m", "0644", "-o", "root", "-g", "root", "--"])
        self.assertEqual(install[11], RULE)
        self.assertTrue(install[10].startswith(str(self.work) + os.sep) and install[10].endswith("/rules"), install[10])

    def test_unknown_or_extra_arguments_are_refused_before_running_anything(self):
        for arguments in (["--no-existe"], ["--remove", "x"], ["--remove", "--remove"], ["x", "--remove"], ["--remove", ""],
                          ["--removex"], [""]):
            for language, (usage, _removed) in MESSAGES.items():
                with self.subTest(arguments=arguments, language=language):
                    done = self.run_script(arguments, language)
                    if os.geteuid() == 0:
                        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
                        self.assertEqual(markers(done.stdout), [])
                        continue
                    self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
                    self.assertEqual(markers(done.stdout), [], "elevó privilegios con argumentos no válidos")
                    self.assertIn(usage, done.stdout)
                    self.assertEqual(script_errors(done.stderr), "")
                    # No llegó a crear nada.
                    self.assert_nothing_left_in_tmp()


if __name__ == "__main__":
    unittest.main()
