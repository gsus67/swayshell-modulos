# SPDX-License-Identifier: GPL-3.0-or-later
"""Forma del módulo: manifiesto, textos es/en, límites del instalador y reglas."""

import json
import os
import re
import shutil
import stat
import subprocess
import tempfile
import unittest

from rgblib import usb

from .support import MODULE_DIR

FORBIDDEN = (
    "omar" + "chy",
    "hypr" + "land",
    "_" + "ref",
)
ALLOWED_KEYS = {
    "schema",
    "id",
    "name",
    "nameKey",
    "widget",
    "panel",
    "packages",
    "network",
    "defaultEnabled",
    "defaultSection",
    "settings",
    "permissions",
}
PERMISSIONS = {"files", "process", "network", "credentials", "auth", "firewall", "admin"}
QML_NAME = re.compile(r"[A-Z][A-Za-z0-9_]{0,63}\.qml")
QML_IMPORTS = {
    "QtQuick",
    "QtQuick.Controls.Basic",
    "Quickshell",
    "Quickshell.Io",
    "qs.core",
}


IGNORED_DIRECTORIES = {"__pycache__", ".ruff_cache"}


def read(*parts):
    with open(os.path.join(MODULE_DIR, *parts), encoding="utf-8") as handle:
        return handle.read()


def files():
    for base, dirs, names in os.walk(MODULE_DIR):
        dirs[:] = [name for name in dirs if name not in IGNORED_DIRECTORIES]
        for name in names:
            yield os.path.join(base, name)


def module_json():
    with open(os.path.join(MODULE_DIR, "module.json"), encoding="utf-8") as handle:
        return json.load(handle)


def strings():
    with open(os.path.join(MODULE_DIR, "Strings.js"), encoding="utf-8") as handle:
        source = handle.read()
    match = re.search(r"const messages = (\{.*?\n\});", source, re.DOTALL)
    return json.loads(match.group(1))


class ManifestTest(unittest.TestCase):
    def test_schema_one_without_unknown_keys(self):
        manifest = module_json()
        self.assertEqual(manifest["schema"], 1)
        self.assertEqual(manifest["id"], "rgb")
        self.assertTrue(set(manifest) <= ALLOWED_KEYS)

    def test_widget_and_panel_exist(self):
        manifest = module_json()
        for key in ("widget", "panel"):
            self.assertRegex(manifest[key], QML_NAME)
            self.assertTrue(os.path.isfile(os.path.join(MODULE_DIR, manifest[key])))

    def test_network_module_is_opt_in(self):
        manifest = module_json()
        if manifest.get("network"):
            self.assertIs(manifest.get("defaultEnabled"), False)
        self.assertTrue(set(manifest["permissions"]) <= PERMISSIONS)
        self.assertIn("network", manifest["permissions"])

    def test_admin_is_declared_because_the_installer_uses_sudo(self):
        # El instalador de la regla Corsair usa sudo: el manifiesto lo declara
        # (y solo declara `admin` si el script realmente lo usa).
        manifest = module_json()
        self.assertEqual(len(manifest["permissions"]), len(set(manifest["permissions"])))
        self.assertIn("admin", manifest["permissions"])
        self.assertIn("/usr/bin/sudo", read("install-corsair-webhid.sh"))
        self.assertRegex(read("README.md"), r"permisos `files`, `process`, `network` y `admin`")

    def test_packages_are_plain_names(self):
        manifest = module_json()
        names = manifest["packages"]["required"] + manifest["packages"].get("optional", [])
        for name in names:
            self.assertRegex(name, r"\A[a-z0-9][a-z0-9+._-]*\Z")

    def test_every_program_the_module_runs_is_a_required_package(self):
        # El servidor usa openrgb y bubblewrap, el módulo corre con python3 y
        # lanza sus procesos con setpriv (util-linux).
        required = set(module_json()["packages"]["required"])
        self.assertEqual(required, {"openrgb", "bubblewrap", "python3", "util-linux"})

    def test_readme_requirements_match_the_manifest(self):
        readme = read("README.md")
        section = readme.split("## Requisitos", 1)[1].split("##", 1)[0]
        listed = set(re.findall(r"^- `([a-z0-9+._-]+)`", section, re.MULTILINE))
        self.assertEqual(listed, set(module_json()["packages"]["required"]))


class DocumentationTest(unittest.TestCase):
    def test_install_path_is_the_swayshell_config_directory(self):
        readme = read("README.md")
        self.assertIn("${XDG_CONFIG_HOME:-$HOME/.config}/swayshell/modules/rgb/", readme)
        self.assertNotIn(".local/share/swayshell/modules", readme)

    def test_write_gate_is_described_as_the_code_applies_it(self):
        # El código permite cualquier modo salvo «Direct» si el aparato ofrece
        # «Static» con color: la documentación no debe decir que solo vale «Static».
        for name in ("README.md", "NOTICE.md"):
            text = read(name)
            self.assertNotIn("exige el modo **Static**", text, name)
            self.assertNotIn("solo con el modo «Static»", text, name)
        self.assertIn("ofrecer un modo **Static** con color", read("README.md"))

    def test_uaccess_scope_is_documented_everywhere_the_rule_is_offered(self):
        readme = read("README.md")
        section = readme.split("## Teclado Corsair (Web Hub)", 1)[1].split("\n## ", 1)[0]
        self.assertIn("Aviso de alcance", section)
        self.assertIn("todos los procesos de tu sesión", section.replace("\n> ", " "))
        self.assertIn("pulsaciones de teclas", section.replace("\n> ", " "))
        header = read("install-corsair-webhid.sh").split("set -euo pipefail", 1)[0]
        self.assertIn("AVISO DE ALCANCE", header)
        self.assertIn("SCOPE WARNING", header)
        for language, words in (("es", ("uaccess", "todos los procesos")), ("en", ("uaccess", "all processes"))):
            hint = strings()[language]["panel.corsair.hint"]
            for word in words:
                self.assertIn(word, hint, language)

    def test_corsair_documentation_has_no_product_option(self):
        self.assertNotIn("--product", read("README.md"))

    def test_network_isolation_is_documented_and_applied(self):
        readme = read("README.md")
        self.assertIn("socket Unix", readme)
        self.assertNotIn("el único socket es `127.0.0.1`", readme)

    def test_ignore_files_cover_caches(self):
        paths = [os.path.join(MODULE_DIR, ".gitignore")]
        root = os.path.join(os.path.dirname(MODULE_DIR), ".gitignore")
        if os.path.exists(os.path.join(os.path.dirname(MODULE_DIR), ".git")):
            paths.append(root)  # la copia instalada del módulo no incluye la raíz del repositorio
        for path in paths:
            with open(path, encoding="utf-8") as handle:
                lines = {line.strip() for line in handle}
            self.assertLessEqual({".ruff_cache/", "__pycache__/"}, lines, path)


class TextsTest(unittest.TestCase):
    def test_spanish_and_english_have_the_same_keys(self):
        messages = strings()
        self.assertEqual(set(messages), {"es", "en"})
        self.assertEqual(set(messages["es"]), set(messages["en"]))
        for language in messages.values():
            for value in language.values():
                self.assertIsInstance(value, str)
                self.assertTrue(value.strip())

    def test_placeholders_match_between_languages(self):
        messages = strings()
        for key, value in messages["es"].items():
            self.assertEqual(
                sorted(re.findall(r"%\d|\{\w+\}", value)),
                sorted(re.findall(r"%\d|\{\w+\}", messages["en"][key])),
                key,
            )

    def test_every_error_code_has_text(self):
        messages = strings()["es"]
        root = os.path.join(MODULE_DIR, "rgblib")
        codes = set()
        for name in os.listdir(root):
            if name.endswith(".py"):
                with open(os.path.join(root, name), encoding="utf-8") as handle:
                    codes.update(re.findall(r'RgbError\("([a-z_]+)"', handle.read()))
        missing = {code for code in codes if "err." + code not in messages}
        self.assertEqual(missing, set())

    def test_codes_emitted_by_the_command_line_have_text(self):
        # Estos no salen de `RgbError("...")`: los emite `cli.main` directamente
        # (`bad_request` también ante argumentos malos) o `Job.qml` (`no_response`,
        # `start_failed`, `killed`, `timeout`, `parse`).
        messages = strings()
        for language in ("es", "en"):
            for code in (
                "internal", "io_error", "bad_request",
                "no_response", "start_failed", "killed", "timeout", "parse",
            ):
                self.assertIn("err." + code, messages[language])

    def test_placeholders_are_replaced_in_one_pass(self):
        # Un valor de terceros que contenga «{otro}» no debe volver a sustituirse.
        # Las pruebas no necesitan un motor de JavaScript: se comprueba que `t`
        # sustituye con una única llamada `replace` con función (sin bucles) y se
        # aplica en Python el mismo patrón, que se lee del propio Strings.js.
        body = re.search(r"function t\(language, key, args\) \{\n(.*?)\n\}\n", read("Strings.js"), re.DOTALL)
        self.assertIsNotNone(body)
        body = re.sub(r"//[^\n]*", "", body.group(1))
        calls = re.findall(r"\.replace\(/(.+?)/g, \((\w+), (\w+)\) =>", body)
        self.assertEqual(len(calls), 1, body)
        self.assertNotRegex(body, r"\b(?:for|while)\b")
        self.assertIn("hasOwnProperty.call(args, " + calls[0][2] + ")", body)
        pattern = re.compile(calls[0][0])

        def substitute(value, args):
            return pattern.sub(lambda m: str(args[m.group(1)]) if m.group(1) in args else m.group(0), value)

        messages = strings()
        self.assertEqual(
            substitute(messages["en"]["panel.requirements"], {"packages": "{name}", "name": "X"}),
            messages["en"]["panel.requirements"].replace("{packages}", "{name}"),
        )
        self.assertEqual(
            substitute(messages["en"]["panel.enableDevice"], {"name": "$& {packages}"}),
            messages["en"]["panel.enableDevice"].replace("{name}", "$& {packages}"),
        )
        self.assertEqual(
            substitute(messages["es"]["panel.enableDevice"], {"name": "Z"}),
            messages["es"]["panel.enableDevice"].replace("{name}", "Z"),
        )

    def test_qml_keys_exist(self):
        messages = strings()["es"]
        used = set()
        for path in files():
            if path.endswith(".qml"):
                with open(path, encoding="utf-8") as handle:
                    used.update(re.findall(r'Strings\.t\([^"\n]*"([a-z][A-Za-z0-9_.]*)"', handle.read()))
        self.assertTrue(used)
        self.assertEqual({key for key in used if key not in messages}, set())


def qml_blocks(source, opener):
    """Cuerpos `{...}` (con llaves equilibradas) que siguen a cada `opener` del código."""
    blocks = []
    for match in re.finditer(opener, source):
        depth = 1
        end = match.end()
        while depth and end < len(source):
            depth += {"{": 1, "}": -1}.get(source[end], 0)
            end += 1
        blocks.append(source[match.end() : end])
    return blocks


class PlainTextTest(unittest.TestCase):
    """El texto de terceros (nombres de aparatos y modos del SDK) nunca es marcado.

    Un nombre como `<img src="http://…">` pintado con el formato automático de
    Qt se interpretaría como texto enriquecido y podría abrir una conexión.
    Qt no se puede ejecutar aquí: se comprueba que todo elemento de texto fija
    `textFormat: Text.PlainText` y que no existe otro camino a texto enriquecido.
    """

    TEXT_OPENER = r"(?:(?<![A-Za-z.])Text|component\s+\w+:\s*Text)\s*\{"

    def qml(self):
        for path in files():
            if path.endswith(".qml"):
                with open(path, encoding="utf-8") as handle:
                    yield os.path.basename(path), handle.read()

    def test_every_text_item_is_plain_text(self):
        found = {}
        for name, source in self.qml():
            blocks = qml_blocks(source, self.TEXT_OPENER)
            found[name] = len(blocks)
            for block in blocks:
                self.assertRegex(block, r"(?m)^\s*textFormat:\s*Text\.PlainText\s*$", name)
        # Chip.qml (1), Toggle.qml (1) y Panel.qml (Note, Heading y el texto de error).
        self.assertEqual(
            {name: count for name, count in found.items() if count},
            {"Chip.qml": 1, "Toggle.qml": 1, "Panel.qml": 3},
        )

    def test_no_other_way_to_rich_text(self):
        for name, source in self.qml():
            for token in ("Text.RichText", "Text.StyledText", "Text.MarkdownText", "Text.AutoText"):
                self.assertNotIn(token, source, name)
            for item in ("Label", "TextEdit", "TextArea", "ToolTip", "StyledText"):
                self.assertNotRegex(source, r"(?<![A-Za-z.])%s\s*\{" % item, name)

    def test_only_the_fixed_web_hub_address_is_opened(self):
        for name, source in self.qml():
            for call in re.findall(r"openUrlExternally\(([^)]*)\)", source):
                self.assertEqual(call, "panel.webHub", name)
        self.assertIn('readonly property string webHub: "https://webhub.corsair.com/"', read("Panel.qml"))

    def test_third_party_names_reach_the_interface_only_through_plain_text_items(self):
        # Los nombres de aparatos y de modos solo se asignan a `text` de Chip o
        # Toggle (que pintan con PlainText) y a Accessible.name.
        source = read("Panel.qml")
        uses = re.findall(r"^\s*(\S+):\s*[^\n]*modelData\.name", source, re.MULTILINE)
        self.assertTrue(uses)
        self.assertLessEqual(set(uses), {"text", "accented", "Accessible.name"})


class TreeTest(unittest.TestCase):
    def test_installer_limits(self):
        count = size = 0
        for base, dirs, names in os.walk(MODULE_DIR):
            depth = os.path.relpath(base, MODULE_DIR).count(os.sep) + 1
            self.assertLessEqual(depth, 8)
            count += len(names)
            for name in names:
                path = os.path.join(base, name)
                self.assertFalse(os.path.islink(path), path)
                size += os.path.getsize(path)
            for name in dirs:
                self.assertFalse(os.path.islink(os.path.join(base, name)))
        self.assertLessEqual(count, 500)
        self.assertLessEqual(size, 5 * 1024 * 1024)

    def test_qml_imports_are_allowed(self):
        for path in files():
            if not path.endswith(".qml"):
                continue
            with open(path, encoding="utf-8") as handle:
                for line in handle:
                    match = re.match(r"import\s+([A-Za-z.]+)\s*$", line)
                    if match:
                        self.assertIn(match.group(1), QML_IMPORTS, path)

    def test_no_forbidden_text(self):
        for path in files():
            if "__pycache__" in path or os.path.basename(path) == "test_module.py":
                continue
            with open(path, "rb") as handle:
                content = handle.read().decode("utf-8", "replace").lower()
            for word in FORBIDDEN:
                self.assertNotIn(word, content, "%s: %s" % (path, word))

    def test_this_test_file_only_builds_forbidden_words(self):
        # El propio archivo de pruebas no debe contener las palabras en claro.
        with open(os.path.join(MODULE_DIR, "tests", "test_module.py"), encoding="utf-8") as handle:
            content = handle.read().lower()
        for word in FORBIDDEN:
            self.assertEqual(content.count(word), 0, word)

    def test_license_is_kept(self):
        with open(os.path.join(MODULE_DIR, "LICENSE"), encoding="utf-8") as handle:
            self.assertIn("GNU GENERAL PUBLIC LICENSE", handle.read())
        self.assertTrue(os.path.isfile(os.path.join(MODULE_DIR, "NOTICE.md")))
        self.assertTrue(os.path.isfile(os.path.join(MODULE_DIR, "README.md")))

    def test_python_sources_avoid_dangerous_calls(self):
        for path in files():
            if path.endswith(".py") and "tests" not in path.split(os.sep):
                with open(path, encoding="utf-8") as handle:
                    self.assertNotRegex(handle.read(), r"shell\s*=\s*True|os\.system|eval\(")


class StartupTest(unittest.TestCase):
    """Nada arranca ni consulta al cargarse: el widget no ejecuta procesos."""

    def test_widget_has_no_process_or_timer(self):
        with open(os.path.join(MODULE_DIR, "Widget.qml"), encoding="utf-8") as handle:
            source = handle.read()
        for token in ("Process", "Timer", "Quickshell", "running", "Component.onCompleted"):
            self.assertNotIn(token, source)

    def test_timers_are_never_started_on_load(self):
        for path in files():
            if not path.endswith(".qml"):
                continue
            with open(path, encoding="utf-8") as handle:
                source = handle.read()
            self.assertNotRegex(source, r"repeat:\s*true", path)
            self.assertNotRegex(source, r"triggeredOnStart:\s*true", path)
            if "Timer {" in source:
                # Los temporizadores arrancan por acción (start/restart) y se paran al acabar.
                self.assertNotRegex(source, r"running:\s*true", path)
        with open(os.path.join(MODULE_DIR, "Job.qml"), encoding="utf-8") as handle:
            self.assertIn("deadline.stop()", handle.read())

    def test_panel_starts_its_work_when_instantiated_and_stops_it_on_destruction(self):
        # Solo comprueba la FORMA del código: aquí no se puede ejecutar QML, así
        # que no prueba el comportamiento. El panel arranca su trabajo (la primera
        # consulta) en su único manejador de carga y, al destruirse, vacía la cola
        # y para al servidor. Los comentarios no cuentan.
        with open(os.path.join(MODULE_DIR, "Panel.qml"), encoding="utf-8") as handle:
            source = re.sub(r"//[^\n]*", "", handle.read())
        self.assertEqual(source.count("Component.onCompleted"), 1)
        self.assertIn("Component.onCompleted: refresh(true)", source)
        self.assertRegex(
            source,
            r"Component\.onDestruction:\s*\{[^}]*queue = \[\];[^}]*server\.signal\(15\);[^}]*server\.running = false;",
        )
        self.assertNotRegex(source, r"running:\s*true")

    def test_job_deadline_is_started_with_the_child_and_always_released(self):
        # Forma del código: el plazo se arma al lanzar, se para al completar y,
        # si vence sin hijo en marcha, completa la orden (busy no se queda fijo).
        with open(os.path.join(MODULE_DIR, "Job.qml"), encoding="utf-8") as handle:
            source = handle.read()
        self.assertLess(source.index("deadline.restart()"), source.index("process.running = true"))
        self.assertRegex(
            source, r"function complete\(code: int, killed: bool\): void \{\s*deadline\.stop\(\);"
        )
        self.assertRegex(source, r"onTriggered: job\.abort\(\"timeout\"\)")
        self.assertRegex(
            source,
            r"function abort\(code: string\): void \{[^}]*if \(process\.running\)[^}]*else\s*complete\(-1, false\);",
        )
        # El comentario no promete que el plazo solo corra con el hijo en marcha.
        self.assertNotIn("solo está activo con el hijo en marcha", source)

    def test_job_hands_the_exit_to_the_classifier(self):
        # Forma del código (no se ejecuta QML): Job.qml pasa el código y si lo
        # mató una señal a `Strings.silentFailure`, y una muerte por señal no
        # se lee como salida. La clasificación se prueba más abajo.
        with open(os.path.join(MODULE_DIR, "Job.qml"), encoding="utf-8") as handle:
            source = re.sub(r"//[^\n]*", "", handle.read())
        self.assertIn('import "Strings.js" as Strings', source)
        self.assertIn("Strings.silentFailure(code, killed)", source)
        self.assertIn("job.complete(exitCode, exitStatus !== 0)", source)
        self.assertRegex(source, r'_error === "" && !killed && _output\.trim\(\) !== ""')
        self.assertNotIn('"start_failed"', source)

    def test_job_reports_a_failed_launch_as_no_process(self):
        # Comprobación de forma, no de comportamiento (no se ejecuta QML).
        # Sin `started` ni `exited` (p. ej. no hay python3), `running` vuelve a
        # ser falso: eso es «no hubo proceso» (-1, no muerto por señal), que
        # `silentFailure` clasifica como start_failed; no debe esperar al plazo.
        with open(os.path.join(MODULE_DIR, "Job.qml"), encoding="utf-8") as handle:
            source = re.sub(r"//[^\n]*", "", handle.read())
        self.assertRegex(source, r"onStarted:\s*job\._started = true")
        self.assertRegex(source, r"onRunningChanged:\s*if \(!running && !job\._started\)\s*job\.complete\(-1, false\)")
        self.assertLess(source.index("_started = false;"), source.index("process.running = true"))

    def test_a_silent_exit_is_classified_by_what_happened_to_the_process(self):
        # Forma del código, no comportamiento (no se ejecuta JavaScript): la
        # muerte por señal es «killed»; si no, un código >= 0 es «no_response»
        # y -1 (no hubo proceso) es «start_failed».
        match = re.search(r"function silentFailure\(code, killed\) \{(.*?)\n\}", read("Strings.js"), re.DOTALL)
        self.assertIsNotNone(match)
        body = re.sub(r"\s+", " ", match.group(1))
        self.assertRegex(body, r'if \(killed\) return "killed"; return code >= 0 \? "no_response" : "start_failed";')
        # El código nuevo tiene texto en los dos idiomas y no cae en el genérico.
        for language in ("es", "en"):
            self.assertIn("err.killed", strings()[language])
        self.assertNotEqual(strings()["es"]["err.killed"], strings()["es"]["err.start_failed"])

    def test_python_is_isolated(self):
        seen = 0
        for name in ("Job.qml", "Panel.qml"):
            with open(os.path.join(MODULE_DIR, name), encoding="utf-8") as handle:
                source = handle.read()
            for match in re.finditer(r'"/usr/bin/python3"[^\]]*', source):
                seen += 1
                self.assertIn('"-I"', match.group(0))
                self.assertIn('"-B"', match.group(0))
        self.assertGreaterEqual(seen, 2)


class CorsairScriptTest(unittest.TestCase):
    def setUp(self):
        self.path = os.path.join(MODULE_DIR, "install-corsair-webhid.sh")
        with open(self.path, encoding="utf-8") as handle:
            self.source = handle.read()

    def test_sudo_is_used_only_to_copy_the_rule(self):
        uses = [line for line in self.source.splitlines() if "/usr/bin/sudo" in line]
        commands = [line for line in uses if not line.lstrip().startswith(("#", "if", "say", "fail"))]
        executed = [line for line in commands if "/usr/bin/install" in line]
        self.assertEqual(len(executed), 1)
        self.assertIn("/usr/bin/sudo --", executed[0])
        self.assertNotRegex(self.source, r"(?m)^\s*sudo\s")
        for forbidden in ("udevadm", "dnf", "rpm ", "systemctl", "curl", "wget", "ln -s"):
            self.assertNotIn(forbidden, self.source)

    def test_rule_is_narrow(self):
        self.assertIn('SUBSYSTEM=="hidraw"', self.source)
        self.assertIn('ATTRS{idVendor}=="%s"', self.source)
        self.assertIn("uaccess", self.source)
        self.assertNotIn("MODE=", self.source)

    def test_device_is_fixed_and_cannot_be_changed(self):
        self.assertNotIn("--product", self.source)
        self.assertNotIn("product=", self.source)
        self.assertRegex(self.source, r'(?m)^VENDOR="1b1c"$')
        self.assertRegex(self.source, r'(?m)^PRODUCT="2b0d"$')

    def test_rule_written_is_the_one_the_module_checks(self):
        match = re.search(r"printf '(SUBSYSTEM[^']*)\\n'", self.source)
        self.assertIsNotNone(match)
        self.assertEqual(match.group(1) % ("1b1c", "2b0d"), usb.CORSAIR_RULE_LINE)
        self.assertIn(os.path.basename(usb.CORSAIR_RULE_PATH), self.source)

    def sandbox(self):
        """Copia del script que no puede tocar ni /usr/bin/sudo ni /etc/udev/rules.d.

        Se sustituye la ruta de sudo por un programa falso que solo anota sus
        argumentos y copia la regla, y el directorio de reglas por uno temporal.
        Así, aunque el script dejara de cancelar con EOF, la suite no podría
        escribir como root. Nada de esto abre una opción en el script real.
        """
        base = tempfile.mkdtemp(prefix="rgb-script-")
        self.addCleanup(shutil.rmtree, base, True)
        rules = os.path.join(base, "rules.d")
        os.mkdir(rules, 0o700)
        log = os.path.join(base, "sudo.args")
        copy = os.path.join(base, "sudo.rule")
        stub = os.path.join(base, "fake-sudo")
        lines = (
            "#!/usr/bin/bash",
            "printf '%%s\\n' \"$@\" >> '%s'" % log,
            "cp -- \"${@: -2:1}\" '%s'" % copy,
        )
        with open(stub, "w", encoding="utf-8") as handle:
            handle.write("\n".join(lines) + "\n")
        os.chmod(stub, 0o700)
        self.assertGreaterEqual(self.source.count("/usr/bin/sudo"), 1)
        replaced = self.source.replace("/usr/bin/sudo", stub)
        self.assertNotIn("/usr/bin/sudo", replaced)
        self.assertEqual(replaced.count('RULE_DIR="/etc/udev/rules.d"'), 1)
        replaced = replaced.replace('RULE_DIR="/etc/udev/rules.d"', 'RULE_DIR="%s"' % rules)
        # Los comentarios del script citan «/etc/udev/rules.d» para el lector;
        # lo que se ejecuta no puede nombrar ninguna ruta real del sistema.
        executable = [
            line for line in replaced.replace(rules, "").splitlines() if not line.lstrip().startswith("#")
        ]
        self.assertNotIn("/etc/udev", "\n".join(executable))
        script = os.path.join(base, "install-corsair-webhid.sh")
        with open(script, "w", encoding="utf-8") as handle:
            handle.write(replaced)
        os.chmod(script, 0o600)
        return script, log, copy, rules

    def run_script(self, script, args=(), lang="C", stdin=subprocess.DEVNULL):
        return subprocess.run(  # noqa: S603 - argv fijo, copia aislada del script, sin shell
            ["/usr/bin/bash", script, *args],
            stdin=stdin,
            capture_output=True,
            text=True,
            timeout=20,
            env={"PATH": "/usr/bin:/bin", "LANG": lang},
            check=False,
        )

    def test_runs_with_bash_and_rejects_bad_options(self):
        if os.getuid() == 0:
            self.skipTest("el script se niega a ejecutarse como root")
        script, log, _copy, _rules = self.sandbox()
        for option in ("--product", "--nope"):
            result = self.run_script(script, (option, "2b0d"))
            self.assertEqual(result.returncode, 1)
            self.assertIn(option, result.stderr)
        self.assertFalse(os.path.exists(log))

    def test_end_of_input_cancels_with_a_message(self):
        if os.getuid() == 0:
            self.skipTest("el script se niega a ejecutarse como root")
        script, log, _copy, rules = self.sandbox()
        for lang, expected in (("es_ES.UTF-8", "Cancelado."), ("C", "Cancelled.")):
            result = self.run_script(script, lang=lang)
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertIn(expected, result.stdout)
            self.assertNotIn("Regla instalada", result.stdout)
            self.assertNotIn("Rule installed", result.stdout)
        self.assertFalse(os.path.exists(log), "sudo no debe llamarse al cancelar")
        self.assertEqual(os.listdir(rules), [])

    def test_scope_of_uaccess_is_warned_before_asking(self):
        if os.getuid() == 0:
            self.skipTest("el script se niega a ejecutarse como root")
        script, log, _copy, rules = self.sandbox()
        cases = (
            ("es_ES.UTF-8", "AVISO:", "¿Continuar?", ("TODOS los procesos", "pulsaciones")),
            ("C", "WARNING:", "Continue?", ("ALL processes", "keystrokes")),
        )
        for lang, warning, question, words in cases:
            result = self.run_script(script, lang=lang)  # sin entrada: cancela
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertIn(warning, result.stdout)
            for word in words:
                self.assertIn(word, result.stdout)
            self.assertLess(result.stdout.index(warning), result.stdout.index(question))
        self.assertFalse(os.path.exists(log))
        self.assertEqual(os.listdir(rules), [])
        # También con --yes se muestra: no depende de la pregunta.
        result = self.run_script(script, ("--yes",))
        self.assertIn("WARNING:", result.stdout)

    def test_a_negative_answer_cancels_without_sudo(self):
        if os.getuid() == 0:
            self.skipTest("el script se niega a ejecutarse como root")
        script, log, _copy, rules = self.sandbox()
        for answer in ("n\n", "\n", "no\n"):
            with tempfile.TemporaryFile("w+") as handle:
                handle.write(answer)
                handle.seek(0)
                result = self.run_script(script, stdin=handle)
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertIn("Cancelled.", result.stdout)
        self.assertFalse(os.path.exists(log))
        self.assertEqual(os.listdir(rules), [])

    def test_yes_runs_one_fixed_sudo_command(self):
        if os.getuid() == 0:
            self.skipTest("el script se niega a ejecutarse como root")
        script, log, copy, rules = self.sandbox()
        result = self.run_script(script, ("--yes",))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Rule installed.", result.stdout)
        with open(log, encoding="utf-8") as handle:
            argv = handle.read().splitlines()
        target = os.path.join(rules, os.path.basename(usb.CORSAIR_RULE_PATH))
        self.assertEqual(
            argv[:9],
            ["--", "/usr/bin/install", "-m", "0644", "-o", "root", "-g", "root", "--"],
        )
        self.assertEqual(len(argv), 11, argv)
        self.assertEqual(os.path.basename(argv[9]), os.path.basename(usb.CORSAIR_RULE_PATH))
        self.assertEqual(argv[10], target)
        with open(copy, encoding="utf-8") as handle:
            self.assertIn(usb.CORSAIR_RULE_LINE, handle.read().splitlines())

    def test_file_mode_is_not_executable_requirement(self):
        # El instalador copia con modo 0600: el script se invoca con `bash`.
        self.assertTrue(stat.S_ISREG(os.stat(self.path).st_mode))
        self.assertIn("bash install-corsair-webhid.sh", self.source)


if __name__ == "__main__":
    unittest.main()
