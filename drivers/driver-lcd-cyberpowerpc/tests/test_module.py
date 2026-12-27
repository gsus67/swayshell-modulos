"""Static checks of the module package: manifest, installer limits, texts, QML and Python rules."""
import ast
import json
import os
import re
import shutil
import stat
import subprocess
import tempfile
import unicodedata
import unittest
from pathlib import Path
from typing import ClassVar

from cooler_lcd import control
from cooler_lcd.textos import MENSAJES

MODULE = Path(__file__).resolve().parent.parent
THIS_FILE = Path(__file__).resolve()
ALLOWED_FIELDS = {"schema", "id", "name", "nameKey", "widget", "panel", "packages", "network",
                  "defaultEnabled", "defaultSection", "settings", "permissions"}
PERMISSIONS = {"files", "process", "network", "credentials", "auth", "firewall", "admin"}
SECTIONS = {"left", "center-left", "center", "center-right", "right"}
QML_NAME = re.compile(r"^[A-Z][A-Za-z0-9_]{0,63}\.qml$")
MODULE_ID = re.compile(r"^[a-z][a-z0-9-]{0,63}$")
# Installer limits (files, directories, depth, bytes).
MAX_FILES, MAX_DIRECTORIES, MAX_DEPTH, MAX_BYTES = 500, 500, 8, 5 * 1024 * 1024
# Words spelled in pieces so this file does not contain them either.
FOREIGN = ["omar" + "chy", "hypr" + "land", "pac" + "man", "ubu" + "ntu", "deb" + "ian", "arch" + "linux",
           "nix" + "os", "apt" + "-get", "yay" + " -S"]


# First line of the README.md at the top of the swayshell-modulos repository.
SOURCE_README_FIRST_LINE = "# Módulos de swayshell"
# Other modules the source tree holds beside this one; an installed copy does not sit among them.
MIN_SIBLING_MODULES = 2
# Last two path parts of the folder where swayshell keeps installed modules (<config>/swayshell/modules).
INSTALLED_MODULES_TAIL = ("swayshell", "modules")


def installed_modules_folder():
    """The resolved ${XDG_CONFIG_HOME:-~/.config}/swayshell/modules (a relative or empty XDG_CONFIG_HOME is ignored)."""
    base = os.environ.get("XDG_CONFIG_HOME", "")
    config = Path(base) if base.startswith("/") else Path.home() / ".config"
    return config.joinpath(*INSTALLED_MODULES_TAIL).resolve()


def readme_has_source_title(top):
    """True when the README.md of `top` starts with the repository title (BOM, CRLF and NFD/NFC spelling tolerated)."""
    try:
        with open(top / "README.md", encoding="utf-8-sig", errors="replace") as handle:
            first_line = handle.readline().rstrip("\r\n")
    except OSError:
        return False
    return unicodedata.normalize("NFC", first_line) == unicodedata.normalize("NFC", SOURCE_README_FIRST_LINE)


def is_installed_modules_folder(top):
    """True when `top` is the folder of installed modules: its path ends in swayshell/modules or it is the resolved one."""
    return top.parts[-2:] == INSTALLED_MODULES_TAIL or top == installed_modules_folder()


def not_source_tree_reason(top, module_name):
    """Empty text when `top` is the source tree, else why it is not (the installed modules folder has its own reason)."""
    if is_installed_modules_folder(top):
        return (f"git top level {str(top)!r} is the folder of installed modules (swayshell/modules), "
                "an installed copy, not the source tree")
    if not is_source_tree_top(top, module_name):
        return f"git top level {str(top)!r} has neither the repository title in README.md nor sibling modules"
    return ""


def is_source_tree_top(top, module_name):
    """True when the git top level is the swayshell-modulos checkout: either signal is enough.

    A top that is the folder of installed modules (its path ends in swayshell/modules, e.g.
    ~/.config/swayshell/modules kept as its own git repository) never counts, whatever its README.md and
    modules say: it is an installed copy, not the checkout. The same goes for a top that is the resolved
    ${XDG_CONFIG_HOME:-~/.config}/swayshell/modules, which a symbolic link there makes arrive under another
    name (source_tree_top passes the resolved top). Otherwise:

    1. The README.md starts with the repository title (readme_has_source_title), or
    2. there is a README.md and at least MIN_SIBLING_MODULES other modules, each with its own module.json,
       at <top>/<name>/ or <top>/drivers/<name>/.

    A drivers/ folder is not required (git does not keep empty folders, so a module moved to the root leaves
    none) and this module's own location is not either. Moving the module, changing the title or losing
    siblings therefore makes the source tree checks run (and fail), never get skipped. An installed copy (for
    instance <dotfiles>/.config/swayshell/modules/<id>) keeps its module.json deeper than those two levels
    and has no such title, so it does not count even inside a dotfiles repository.
    """
    if is_installed_modules_folder(top):
        return False
    if readme_has_source_title(top):
        return True
    if not (top / "README.md").is_file():
        return False
    siblings = set()
    for pattern in ("*/module.json", "drivers/*/module.json"):
        for manifest in top.glob(pattern):
            folder = manifest.parent
            if manifest.is_file() and folder.name not in (module_name, "drivers"):
                siblings.add(folder.relative_to(top))
    return len(siblings) >= MIN_SIBLING_MODULES


def source_tree_top():
    """(top, "") when this module is inside the source tree checkout, else (None, reason): callers skip then."""
    git = shutil.which("git")
    if git is None:
        return None, "git is not installed: cannot tell whether this is the source tree"
    # Git must answer for the repository that contains the module, not for one chosen through GIT_* variables.
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    try:
        top = subprocess.run([git, "rev-parse", "--show-toplevel"], cwd=MODULE, check=True,  # noqa: S603 - fixed git from shutil.which, fixed arguments, no shell
                             capture_output=True, text=True, timeout=30, env=env).stdout.strip()
        listed = subprocess.run([git, "ls-files", "--cached", "--others", "--exclude-standard", "--", "module.json"],  # noqa: S603 - fixed git from shutil.which, fixed arguments, no shell
                                cwd=MODULE, check=True, capture_output=True, text=True, timeout=30, env=env).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return None, "git cannot tell the repository top level: not the source tree"
    if not top or listed != "module.json":
        return None, "the manifest is not part of a git repository: not the source tree"
    top_path = Path(top).resolve()
    reason = not_source_tree_reason(top_path, MODULE.name)
    if reason:
        return None, f"not the source tree ({reason})"
    return top_path, ""


def module_files():
    """Every file of the package as the installer would copy it (tool caches are not part of the package)."""
    return sorted(path for path in MODULE.rglob("*")
                  if not {"__pycache__", ".ruff_cache"} & set(path.relative_to(MODULE).parts))


def production_python():
    return sorted(path for path in module_files() if path.suffix == ".py" and "tests" not in path.relative_to(MODULE).parts)


def js_table(name):
    source = (MODULE / "Textos.js").read_text()
    block = re.search(rf"const {name} = \{{\n(.*?)\n\}};", source, re.DOTALL)
    if not block:
        raise AssertionError(f"table {name} not found in Textos.js")
    entries = re.findall(r'^\s*"([^"]+)":\s*"((?:[^"\\]|\\.)*)",?\s*$', block.group(1), re.MULTILINE)
    return dict(entries)


def placeholders(text):
    return sorted(re.findall(r"\{[a-z]+\}", text))


class ManifestTests(unittest.TestCase):
    def setUp(self):
        self.manifest = json.loads((MODULE / "module.json").read_text())

    def test_only_documented_fields(self):
        self.assertLessEqual(set(self.manifest), ALLOWED_FIELDS)

    def test_identity(self):
        self.assertEqual(self.manifest["schema"], 1)
        self.assertEqual(self.manifest["id"], MODULE.name)
        self.assertRegex(self.manifest["id"], MODULE_ID)
        self.assertEqual(self.manifest["id"], "driver-lcd-cyberpowerpc")

    def test_the_parent_folder_is_drivers_in_the_source_tree(self):
        # The source tree is the swayshell-modulos checkout, recognised by the repository title in README.md
        # or by README.md plus sibling modules (see is_source_tree_top): one signal is enough and drivers/ is
        # not required. Wherever that is true the module must sit at <top>/drivers/<module>, so a module
        # moved to the repository root or to another depth fails. An installed copy (for instance under
        # ~/.config/swayshell, even inside a dotfiles repository) is not the source tree and is skipped.
        top, reason = source_tree_top()
        if top is None:
            self.skipTest(reason)
        self.assertEqual(MODULE.relative_to(top), Path("drivers", MODULE.name))

    def test_the_source_tree_readme_keeps_its_title(self):
        # Fails, never skips, when the checkout's README.md stops starting with the repository title:
        # the sibling modules alone say this is the source tree, so a changed title cannot hide the checks.
        top, reason = source_tree_top()
        if top is None:
            self.skipTest(reason)
        self.assertTrue(readme_has_source_title(top),
                        f"the first line of {top / 'README.md'} must be {SOURCE_README_FIRST_LINE!r}")

    def test_readme_title_tolerates_bom_crlf_and_decomposed_accents(self):
        nfd = unicodedata.normalize("NFD", SOURCE_README_FIRST_LINE)
        self.assertNotEqual(nfd, SOURCE_README_FIRST_LINE)
        cases = [(b"# M\xc3\xb3dulos de swayshell\n", True), (b"# M\xc3\xb3dulos de swayshell", True),
                 (b"# M\xc3\xb3dulos de swayshell\r\n", True), (b"\xef\xbb\xbf# M\xc3\xb3dulos de swayshell\n", True),
                 ((nfd + "\n").encode(), True), (b"\xef\xbb\xbf" + (nfd + "\r\n").encode(), True),
                 (b"# swayshell\n", False), (b"# M\xc3\xb3dulos de swayshell y m\xc3\xa1s\n", False),
                 (b"\n# M\xc3\xb3dulos de swayshell\n", False), (b"\xff\xfe# M\xc3\xb3dulos\n", False), (b"", False)]
        for content, expected in cases:
            with self.subTest(content=content), tempfile.TemporaryDirectory() as folder:
                (Path(folder) / "README.md").write_bytes(content)
                self.assertIs(readme_has_source_title(Path(folder)), expected)
        with tempfile.TemporaryDirectory() as folder:
            self.assertFalse(readme_has_source_title(Path(folder)))
            (Path(folder) / "NOTICE.md").write_text(SOURCE_README_FIRST_LINE + "\n", encoding="utf-8")
            self.assertFalse(readme_has_source_title(Path(folder)))

    def test_is_source_tree_top_needs_only_one_of_title_or_siblings(self):
        def build(folder, title=False, readme=True, siblings=("ai-team", "drivers/other"), module="drivers/this"):
            top = Path(folder)
            if readme:
                first = SOURCE_README_FIRST_LINE if title else "# Otro título"
                (top / "README.md").write_text(first + "\n", encoding="utf-8")
            for name in (*siblings, module):
                (top / name).mkdir(parents=True, exist_ok=True)
                (top / name / "module.json").write_text("{}", encoding="utf-8")
            return top

        cases = {"source tree": ({}, True),
                 "changed title, siblings": ({"siblings": ("ai-team", "rgb")}, True),
                 "module moved to the root, no drivers/ folder": ({"module": "this", "siblings": ("ai-team", "rgb")}, True),
                 "module at the root, right title, no siblings": ({"module": "this", "siblings": (), "title": True}, True),
                 "right title, one sibling": ({"siblings": ("ai-team",), "title": True}, True),
                 "right title, no siblings": ({"siblings": (), "title": True}, True),
                 "right title, no drivers/ folder": ({"module": "this", "siblings": ("ai-team",), "title": True}, True),
                 "changed title, only one sibling": ({"siblings": ("ai-team",)}, False),
                 "changed title, no siblings": ({"siblings": ()}, False),
                 "no README.md, siblings": ({"readme": False}, False)}
        for label, (options, expected) in cases.items():
            with self.subTest(label), tempfile.TemporaryDirectory() as folder:
                self.assertIs(is_source_tree_top(build(folder, **options), "this"), expected)
        with tempfile.TemporaryDirectory() as folder:
            self.assertFalse(is_source_tree_top(Path(folder), "this"))
        with tempfile.TemporaryDirectory() as folder:
            # The drivers/ folder itself never counts as a sibling module.
            top = build(folder, siblings=("ai-team",))
            (top / "drivers" / "module.json").write_text("{}", encoding="utf-8")
            self.assertFalse(is_source_tree_top(top, "this"))

    def test_an_installed_copy_in_a_dotfiles_repository_is_not_the_source_tree(self):
        # <dotfiles>/.config/swayshell/modules/<id>/module.json is deeper than <top>/<n>/ and <top>/drivers/<n>/,
        # so neither the installed copy nor the other installed modules count as siblings.
        for readme in (None, "# Mis dotfiles\n"):
            with self.subTest(readme=readme), tempfile.TemporaryDirectory() as folder:
                top = Path(folder)
                if readme:
                    (top / "README.md").write_text(readme, encoding="utf-8")
                for name in ("this", "ai-team", "rgb", "thermalright-lcd"):
                    installed = top / ".config" / "swayshell" / "modules" / name
                    installed.mkdir(parents=True)
                    (installed / "module.json").write_text("{}", encoding="utf-8")
                self.assertFalse(is_source_tree_top(top, "this"))

    def test_the_installed_modules_folder_as_its_own_repository_is_not_the_source_tree(self):
        # ~/.config/swayshell/modules can be a git repository of its own: with the right title, or with a
        # README.md and several installed modules directly under it, it would look like the source tree.
        for title in (True, False):
            with self.subTest(title=title), tempfile.TemporaryDirectory() as folder:
                top = Path(folder) / ".config" / "swayshell" / "modules"
                top.mkdir(parents=True)
                first = SOURCE_README_FIRST_LINE if title else "# Mis módulos"
                (top / "README.md").write_text(first + "\n", encoding="utf-8")
                for name in ("this", "ai-team", "rgb", "thermalright-lcd"):
                    (top / name).mkdir()
                    (top / name / "module.json").write_text("{}", encoding="utf-8")
                self.assertFalse(is_source_tree_top(top, "this"))
                # The same layout under another name is the source tree.
                other = Path(folder) / "swayshell-modulos"
                top.rename(other)
                self.assertTrue(is_source_tree_top(other, "this"))

    def test_the_installed_modules_folder_linked_to_a_repository_with_another_name_is_not_the_source_tree(self):
        # <config>/swayshell/modules can be a symbolic link to a checkout called anything: git then reports the
        # resolved top, whose name no longer ends in swayshell/modules.
        saved = os.environ.get("XDG_CONFIG_HOME")
        try:
            for title in (True, False):
                with self.subTest(title=title), tempfile.TemporaryDirectory() as folder:
                    repository = Path(folder).resolve() / "repositorio-con-otro-nombre"
                    repository.mkdir()
                    first = SOURCE_README_FIRST_LINE if title else "# Mis módulos"
                    (repository / "README.md").write_text(first + "\n", encoding="utf-8")
                    for name in ("this", "ai-team", "rgb", "thermalright-lcd"):
                        (repository / name).mkdir()
                        (repository / name / "module.json").write_text("{}", encoding="utf-8")
                    config = Path(folder).resolve() / "config"
                    (config / "swayshell").mkdir(parents=True)
                    (config / "swayshell" / "modules").symlink_to(repository, target_is_directory=True)
                    os.environ["XDG_CONFIG_HOME"] = str(config)
                    self.assertEqual(installed_modules_folder(), repository)
                    self.assertFalse(is_source_tree_top(repository, "this"))
                    # Without the link the same repository is the source tree.
                    (config / "swayshell" / "modules").unlink()
                    self.assertTrue(is_source_tree_top(repository, "this"))
        finally:
            if saved is None:
                os.environ.pop("XDG_CONFIG_HOME", None)
            else:
                os.environ["XDG_CONFIG_HOME"] = saved

    def test_the_skip_reason_for_the_installed_modules_folder_is_its_own(self):
        # Even with the right title and sibling modules, the installed modules folder (by its name, or as the
        # resolved target of a link) is skipped for being an installed copy, not for lacking title and siblings.
        saved = os.environ.get("XDG_CONFIG_HOME")
        try:
            with tempfile.TemporaryDirectory() as folder:
                root = Path(folder).resolve()
                config = root / "config"
                named = root / "named" / "swayshell" / "modules"
                linked = root / "repositorio-con-otro-nombre"
                plain = root / "plain"
                for top in (named, linked, plain):
                    top.mkdir(parents=True)
                    (top / "README.md").write_text(SOURCE_README_FIRST_LINE + "\n", encoding="utf-8")
                    for name in ("this", "ai-team", "rgb"):
                        (top / name).mkdir()
                        (top / name / "module.json").write_text("{}", encoding="utf-8")
                (config / "swayshell").mkdir(parents=True)
                (config / "swayshell" / "modules").symlink_to(linked, target_is_directory=True)
                os.environ["XDG_CONFIG_HOME"] = str(config)
                for top in (named, linked):
                    with self.subTest(top=top.name):
                        reason = not_source_tree_reason(top, "this")
                        self.assertIn("installed modules", reason)
                        self.assertNotIn("neither", reason)
                        self.assertNotIn("sibling", reason)
                self.assertEqual(not_source_tree_reason(plain, "this"), "")
                # A folder that is not the installed one keeps the title/siblings reason.
                (plain / "README.md").write_text("# Otro título\n", encoding="utf-8")
                for name in ("ai-team", "rgb"):
                    (plain / name / "module.json").unlink()
                reason = not_source_tree_reason(plain, "this")
                self.assertIn("neither the repository title", reason)
                self.assertNotIn("installed modules", reason)
        finally:
            if saved is None:
                os.environ.pop("XDG_CONFIG_HOME", None)
            else:
                os.environ["XDG_CONFIG_HOME"] = saved

    def test_visible_name_is_short_enough_and_the_manifest_has_no_kind(self):
        name = self.manifest["name"]
        self.assertEqual(name, "Driver LCD del disipador CyberPowerPC (cooler LCD, USB 5131:2007)")
        self.assertLessEqual(len(name), 80)
        # swayshell does not accept the field yet.
        self.assertNotIn("kind", self.manifest)

    def test_qml_entry_points_exist_and_have_valid_names(self):
        for key in ("widget", "panel"):
            with self.subTest(key=key):
                name = self.manifest[key]
                self.assertRegex(name, QML_NAME)
                self.assertTrue((MODULE / name).is_file())

    def test_permissions_are_valid_minimal_and_without_duplicates(self):
        permissions = self.manifest["permissions"]
        self.assertEqual(len(permissions), len(set(permissions)))
        self.assertLessEqual(set(permissions), PERMISSIONS)
        self.assertEqual(set(permissions), {"files", "process"})

    def test_nothing_starts_by_itself_and_nothing_uses_the_network(self):
        self.assertIs(self.manifest["network"], False)
        self.assertIs(self.manifest["defaultEnabled"], False)
        self.assertIn(self.manifest["defaultSection"], SECTIONS)

    def test_packages_are_official_fedora_ones_and_not_nvidia(self):
        packages = self.manifest["packages"]
        self.assertEqual(sorted(packages["required"]), ["python3", "systemd"])
        for names in packages.values():
            for name in names:
                self.assertNotIn("nvidia", name.lower())


class PackageLimitTests(unittest.TestCase):
    def test_no_symlinks_nor_special_files(self):
        for path in module_files():
            with self.subTest(path=path):
                mode = path.lstat().st_mode
                self.assertTrue(stat.S_ISREG(mode) or stat.S_ISDIR(mode))

    def test_installer_limits(self):
        files = [path for path in module_files() if path.is_file()]
        directories = [path for path in module_files() if path.is_dir()]
        self.assertLessEqual(len(files), MAX_FILES)
        self.assertLessEqual(len(directories), MAX_DIRECTORIES)
        self.assertLessEqual(sum(path.stat().st_size for path in files), MAX_BYTES)
        for path in files:
            self.assertLessEqual(len(path.relative_to(MODULE).parts), MAX_DEPTH)

    def test_readme_describes_the_gpu_sources_and_the_cache_rule_correctly(self):
        text = (MODULE / "README.md").read_text()
        for word in ("amdgpu", "i915", "/usr/bin/nvidia-smi"):
            with self.subTest(word=word):
                self.assertIn(word, text)
        # A cache only changes the fingerprint of the copy; it is not what exceeds the installer limits.
        self.assertNotRegex(text, r"(?i)__pycache__[^\n]*(superar|exced)")
        for section in ("swayshellctl module install ./drivers/driver-lcd-cyberpowerpc", "swayshellctl disable"):
            self.assertIn(section, text)

    def test_readme_uninstall_and_update_use_commands_swayshellctl_really_has(self):
        text = (MODULE / "README.md").read_text()
        for command in ("swayshellctl module remove driver-lcd-cyberpowerpc",
                        "swayshellctl module update driver-lcd-cyberpowerpc"):
            with self.subTest(command=command):
                self.assertIn(command, text)
        self.assertNotIn("module --help", text)

    def test_readme_tells_how_to_clean_up_by_hand_after_the_module_was_removed(self):
        # Review finding 1: `module remove` deletes the authorization record, and from then on
        # desinstalar-permisos.sh refuses to run, so the README must give the manual way out.
        text = (MODULE / "README.md").read_text()
        for command in ("systemctl --user disable --now driver-lcd-cyberpowerpc.service",
                        'case "$XDG_CONFIG_HOME" in /*) base=$XDG_CONFIG_HOME ;; *) base=$HOME/.config ;; esac',
                        'rm -f "$base/systemd/user/driver-lcd-cyberpowerpc.service"',
                        "systemctl --user daemon-reload",
                        ("sudo rm -f /etc/udev/rules.d/70-driver-lcd-cyberpowerpc-5131.rules "
                         "/etc/modules-load.d/driver-lcd-cyberpowerpc-5131.conf"),
                        "sudo udevadm control --reload-rules",
                        "sudo udevadm trigger --subsystem-match=hidraw"):
            with self.subTest(command=command):
                self.assertIn(command, text)
        # The older form, which trusted a relative or empty XDG_CONFIG_HOME, must not come back beside the new one.
        self.assertNotIn('rm -f "${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user/driver-lcd-cyberpowerpc.service"', text)
        # The files it names are the ones the scripts and the service really use.
        uninstall = (MODULE / "desinstalar-permisos.sh").read_text()
        self.assertIn("/etc/udev/rules.d/70-driver-lcd-cyberpowerpc-5131.rules", uninstall)
        self.assertIn("/etc/modules-load.d/driver-lcd-cyberpowerpc-5131.conf", uninstall)
        control_source = (MODULE / "cooler_lcd/control.py").read_text()
        self.assertIn('UNIT = MODULE_ID + ".service"', control_source)
        self.assertIn('MODULE_ID = "driver-lcd-cyberpowerpc"', (MODULE / "driver_lcd.py").read_text())
        self.assertRegex(text, r"(?s)module remove.{0,200}se niega")

    def test_paths_follow_the_xdg_variables_in_the_texts_and_the_readme(self):
        for name in ("README.md", "Textos.js", "Panel.qml", "Widget.qml"):
            text = (MODULE / name).read_text()
            for literal in ("~/.config", "~/.local/state", "$HOME/.config/swayshell", "$HOME/.local/state/swayshell"):
                with self.subTest(file=name, literal=literal):
                    self.assertNotIn(literal, text)
        readme = (MODULE / "README.md").read_text()
        self.assertIn("XDG_CONFIG_HOME", readme)
        self.assertIn("XDG_STATE_HOME", readme)

    def test_the_sudo_scripts_are_run_from_the_authorized_copy_not_the_editable_one(self):
        # Review finding 2: those scripts call sudo, so neither the README nor the texts may send the
        # user to the copy in the configuration folder, which can be edited after it was authorized.
        readme = (MODULE / "README.md").read_text()
        authorized = "${XDG_STATE_HOME:-$HOME/.local/state}/swayshell/module-trust/code/driver-lcd-cyberpowerpc/<sha256>/"
        for script in ("instalar-permisos.sh", "desinstalar-permisos.sh"):
            with self.subTest(script=script):
                self.assertIn(f'bash "{authorized}{script}"', readme)
                self.assertNotRegex(readme, rf"bash \"[^\"\n]*XDG_CONFIG_HOME[^\"\n]*{re.escape(script)}\"")
                self.assertNotRegex(readme, rf"swayshell/modules/driver-lcd-cyberpowerpc/{re.escape(script)}")
        self.assertIn("copia autorizada", readme)
        for language in ("es", "en"):
            with self.subTest(language=language):
                hint = js_table(language)["hint.no_permission_generic"]
                self.assertRegex(hint, r"(?i)autorizada|trusted")
                self.assertNotRegex(hint, r"(?i)\.config|XDG_CONFIG_HOME")
        # What the helper tells the panel to run is tested in test_control.py (the authorized copy).
        source = (MODULE / "cooler_lcd/control.py").read_text()
        body = re.search(r"def permissions_command\(\):(.*?)\n\n\ndef ", source, re.DOTALL).group(1)
        self.assertIn("module_dir()", body)
        self.assertNotIn("installed_dir", body)

    def test_the_rules_file_has_exactly_the_udev_rule_the_install_script_writes(self):
        # The .rules file is the reference copy of the rule; instalar-permisos.sh writes its own (rule=...).
        # They must not drift apart: the file holds that one line and nothing else.
        script = (MODULE / "instalar-permisos.sh").read_text(encoding="utf-8")
        found = re.findall(r"(?m)^rule='([^'\n]+)'$", script)
        self.assertEqual(len(found), 1, "instalar-permisos.sh must assign rule='...' exactly once")
        rules = MODULE / "70-driver-lcd-cyberpowerpc-5131.rules"
        self.assertTrue(rules.is_file())
        self.assertEqual(rules.read_bytes(), (found[0] + "\n").encode())
        # The file name is the one the scripts and the README install and remove.
        self.assertIn(rules.name, (MODULE / "README.md").read_text(encoding="utf-8"))
        self.assertEqual(list(MODULE.glob("*.rules")), [rules])
        self.assertIn(f"rule_file=/etc/udev/rules.d/{rules.name}\n", script)
        self.assertIn(f"/etc/udev/rules.d/{rules.name}", (MODULE / "desinstalar-permisos.sh").read_text(encoding="utf-8"))

    def test_the_service_log_line_also_names_the_authorized_copy_in_both_languages(self):
        # The service runs from the editable copy, so whoever reads its journal must not be sent to the
        # permissions script of that copy either (same rule as hint.no_permission_generic).
        for language, pattern in (("es", r"copia autorizada"), ("en", r"trusted copy")):
            with self.subTest(language=language):
                line = MENSAJES[language]["log.no_permission"]
                self.assertIn("instalar-permisos.sh", line)
                self.assertRegex(line, pattern)
                self.assertNotRegex(line, r"(?i)\.config|XDG_CONFIG_HOME")
        panel = (MODULE / "Panel.qml").read_text()
        self.assertNotIn("follows XDG_CONFIG_HOME", panel)

    def test_no_foreign_system_names_anywhere(self):
        for path in module_files():
            if not path.is_file() or path == THIS_FILE:
                continue
            text = path.read_text(errors="replace").lower()
            for word in FOREIGN:
                # The only exception: the original attribution in NOTICE.md is kept as it was written.
                if path.name == "NOTICE.md" and word == FOREIGN[0]:
                    continue
                with self.subTest(path=path.name, word=word):
                    self.assertNotIn(word, text)

    def test_notice_keeps_the_original_attribution_and_nothing_else_of_it_leaks(self):
        text = (MODULE / "NOTICE.md").read_text()
        self.assertIn("author **gsus**,", text)
        self.assertNotIn("author **" + "gsus" + "67**", text)
        for line in text.splitlines():
            if "gsus" + "67" in line:
                with self.subTest(line=line):
                    self.assertIn("https://github.com/" + "gsus" + "67/", line)
        # Outside NOTICE.md the name of the original project appears nowhere.
        for path in module_files():
            if path.is_file() and path.name != "NOTICE.md" and path != THIS_FILE:
                with self.subTest(path=path.name):
                    self.assertNotIn(FOREIGN[0], path.read_text(errors="replace").lower())

    def test_no_personal_data_or_serial_numbers(self):
        for path in module_files():
            if not path.is_file() or path == THIS_FILE:
                continue
            text = path.read_text(errors="replace")
            with self.subTest(path=path.name):
                # Tests may name made-up home directories; shipped files must not name a real one.
                if "tests" not in path.relative_to(MODULE).parts:
                    self.assertNotRegex(text, r"/home/[a-z]")
                self.assertNotRegex(text, r"(?i)serial\s*(number|no)?\s*[:=]\s*\S")
                self.assertNotRegex(text, r"[\w.+-]+@[\w-]+\.[a-z]{2,}")
                if path.name != "NOTICE.md":
                    self.assertNotIn("gsus", text.lower())


class TextParityTests(unittest.TestCase):
    def test_python_messages_have_the_same_keys_and_placeholders(self):
        self.assertEqual(set(MENSAJES), {"es", "en"})
        self.assertEqual(set(MENSAJES["es"]), set(MENSAJES["en"]))
        for key, message in MENSAJES["es"].items():
            with self.subTest(key=key):
                self.assertTrue(message.strip())
                self.assertTrue(MENSAJES["en"][key].strip())
                self.assertEqual(placeholders(message), placeholders(MENSAJES["en"][key]))

    def test_qml_texts_have_the_same_keys_and_placeholders(self):
        spanish, english = js_table("es"), js_table("en")
        self.assertGreater(len(spanish), 20)
        self.assertEqual(set(spanish), set(english))
        for key, message in spanish.items():
            with self.subTest(key=key):
                self.assertTrue(message.strip())
                self.assertTrue(english[key].strip())
                self.assertEqual(placeholders(message), placeholders(english[key]))

    def test_a_colon_is_always_followed_by_a_space_in_every_message(self):
        # "CyberPowerPC LCD driver:connected" slipped through once: no colon may touch a letter, a digit or a
        # closing mark. Times and ratios (12:30, 5131:2007) are digits on both sides and are allowed.
        glued = re.compile(r":(?=[^\W\d_])")
        tables = {f"python {language}": MENSAJES[language] for language in ("es", "en")}
        tables.update({"qml es": js_table("es"), "qml en": js_table("en")})
        for label, table in tables.items():
            for key, message in table.items():
                with self.subTest(table=label, key=key):
                    self.assertIsNone(glued.search(message), message)

    def test_the_short_name_of_the_driver_is_used_in_the_interface_in_both_languages(self):
        names = {"es": "Driver LCD CyberPowerPC", "en": "CyberPowerPC LCD driver"}
        for language, table in (("es", js_table("es")), ("en", js_table("en"))):
            with self.subTest(language=language):
                self.assertEqual(table["name"], names[language])
                self.assertEqual(table["panel.title"], names[language])
                for key, message in table.items():
                    if key.startswith("tooltip."):
                        self.assertTrue(message.startswith(names[language] + ": "), message)
                for message in MENSAJES[language].values():
                    self.assertNotRegex(message, r"(?i)pantalla LCD CyberPowerPC|LCD display")
        for language in ("es", "en"):
            for key in ("log.found", "log.not_found", "log.no_permission", "log.disconnected"):
                with self.subTest(language=language, key=key):
                    self.assertTrue(MENSAJES[language][key].startswith(names[language] + ": "), MENSAJES[language][key])

    def test_the_english_log_lines_say_display_and_keep_the_permission_detail(self):
        english = MENSAJES["en"]
        self.assertEqual(english["log.found"], "CyberPowerPC LCD driver: display connected")
        self.assertEqual(english["log.not_found"], "CyberPowerPC LCD driver: display not found")
        self.assertEqual(english["log.disconnected"], "CyberPowerPC LCD driver: display disconnected")
        self.assertTrue(english["log.no_permission"].startswith("CyberPowerPC LCD driver: no permission for the display ("))
        self.assertIn("instalar-permisos.sh", english["log.no_permission"])
        self.assertIn("trusted copy", english["log.no_permission"])

    def test_every_error_code_of_the_helper_has_a_text_in_both_languages(self):
        # The code check lives in the launcher, the rest in control.py.
        codes = set()
        for name in ("driver_lcd.py", "cooler_lcd/control.py"):
            codes |= set(re.findall(r'ControlError\("([a-z_]+)"\)', (MODULE / name).read_text()))
        self.assertLessEqual({"no_autorizado", "copia_distinta", "no_instalado", "root"}, codes)
        extra = {"salida_invalida", "arranque", "interrumpida"}  # raised by Estado.js and the widget
        for language, table in (("es", js_table("es")), ("en", js_table("en"))):
            for code in codes | extra:
                with self.subTest(language=language, code=code):
                    self.assertIn("error." + code, table)
        for language in ("es", "en"):
            for code in codes:
                with self.subTest(language=language, code=code, side="python"):
                    self.assertIn("error." + code, MENSAJES[language])

    def test_every_device_state_has_a_panel_text_and_a_log_line(self):
        states = ["found", "not_found", "no_permission", "disconnected"]
        for language, table in (("es", js_table("es")), ("en", js_table("en"))):
            for state in states:
                with self.subTest(language=language, state=state):
                    self.assertIn("device." + state, table)
                    self.assertIn("log." + state, MENSAJES[language])

    def test_the_timeout_code_of_the_watchdog_has_a_text(self):
        codes = set(re.findall(r'fail\("([a-z_]+)"\)', (MODULE / "Lanzador.js").read_text()
                               + (MODULE / "Estado.js").read_text()))
        self.assertLessEqual({"tiempo_agotado", "arranque", "interrumpida", "salida_invalida"}, codes)
        for table in (js_table("es"), js_table("en")):
            for code in codes:
                with self.subTest(code=code):
                    self.assertIn("error." + code, table)

    def test_every_text_key_used_by_qml_exists(self):
        spanish, english = js_table("es"), js_table("en")
        for name in ("Widget.qml", "Panel.qml"):
            source = (MODULE / name).read_text()
            keys = re.findall(r'Textos\.t\(\s*"([^"]+)"', source)
            # Textos.pick(prefix, value, fallback) and panel.label(prefix, value, fallback): the
            # fallback is what is shown for any value the helper or systemd may report.
            keys += [f"{prefix}.{fallback}" for prefix, fallback in
                     re.findall(r'(?:Textos\.pick|panel\.label)\(\s*"([a-z_]+)",[^,\n]+,\s*"([^"]+)"', source)]
            if name == "Widget.qml":
                # The widget only shows the tooltip, and Textos.tooltip() builds its key from the state
                # (every "tooltip.*" key is covered by the service-state test below).
                self.assertIn("Textos.tooltip(", source)
            else:
                self.assertTrue(keys, name)
            for key in keys:
                with self.subTest(file=name, key=key):
                    self.assertIn(key, spanish)
                    self.assertIn(key, english)

    def test_every_service_state_has_a_panel_text_and_a_tooltip(self):
        states = set(control.SERVICE_STATES) | {"not-installed", "unknown"}
        for language, table in (("es", js_table("es")), ("en", js_table("en"))):
            for state in states:
                with self.subTest(language=language, state=state):
                    self.assertIn("service." + state, table)
                    self.assertIn("tooltip." + state, table)
            for state in ("unchecked", "error"):
                with self.subTest(language=language, state=state):
                    self.assertIn("tooltip." + state, table)
        self.assertNotIn("tooltip.other", js_table("es"))


class QmlRuleTests(unittest.TestCase):
    def setUp(self):
        self.sources = {name: (MODULE / name).read_text() for name in ("Widget.qml", "Panel.qml")}
        # Panel.qml has no regex literals, so dropping its line comments is safe.
        self.panel = re.sub(r"(?m)^\s*//.*$", "", self.sources["Panel.qml"])

    def test_every_text_item_is_plain_text(self):
        for name, source in self.sources.items():
            with self.subTest(file=name):
                items = len(re.findall(r"(?<![\w.])Text\s*\{", source))
                self.assertEqual(items, len(re.findall(r"textFormat:\s*Text\.PlainText", source)))
                for forbidden in ("RichText", "StyledText", "AutoText", "MarkdownText"):
                    self.assertNotIn(forbidden, source)

    def test_no_remote_resources(self):
        for name, source in self.sources.items():
            with self.subTest(file=name):
                self.assertNotRegex(source, r"(?i)https?://|ftp://|WebEngine|XMLHttpRequest")

    def test_widget_loads_idle_and_never_polls(self):
        source = self.sources["Widget.qml"]
        # The only timer is the one-shot watchdog, running only while a helper the user asked for runs.
        self.assertEqual(len(re.findall(r"\bTimer\s*\{", source)), 1)
        self.assertRegex(source, r"repeat:\s*false")
        self.assertRegex(source, r"running:\s*widget\.launched\b")
        self.assertNotRegex(source, r"repeat:\s*true|triggeredOnStart|setInterval|setTimeout|running:\s*true")
        # No process exists until Lanzador.launch asks for one (only the runner registered with Estado
        # calls it); the widget never starts a process itself: Lanzador.js does, in exactly one place.
        self.assertEqual(len(re.findall(r"\bProcess\s*\{", source)), 1)
        self.assertEqual(len(re.findall(r"\bComponent\s*\{", source)), 1)
        self.assertEqual(source.count("helperFactory.createObject("), 1)
        self.assertNotIn(".running = true", source)
        self.assertNotRegex(source, r"function begin|widget\.begin\(|function discard|\.discarded|\.destroy\(")
        script = (MODULE / "Lanzador.js").read_text()
        self.assertEqual(script.count("process.running = true"), 1)
        self.assertLess(script.index("effects.spawn("), script.index("process.running = true"))
        self.assertEqual(source.count("widget.run.launch("), 1)
        self.assertNotRegex(source, r"running:\s*(?!widget\.launched)\w")
        # The Timer bindings (interval, running) are also evaluated, not only read: WidgetGlueTests
        # runs Widget.qml's own expressions through tests/qml_widget.js and checks the timer's interval
        # and running state, and the process lifecycle runs in JsBehaviourTests. What is left to the
        # text check here is what only the QML engine itself does (Qt.resolvedUrl and the real Timer
        # and Process types): Quickshell is not in the official Fedora repositories, so the real
        # widget cannot be loaded by the tests.
        self.assertRegex(source, r"interval:\s*widget\.watchdog\b")
        self.assertNotIn("SplitParser", source)

    def test_every_run_has_its_own_process_that_nothing_reuses_or_waits_for(self):
        # Findings 4 and 5: one shared process made a late event of a killed helper land on the next
        # run, and made a launch right after the watchdog fail while the old process was still going.
        source = self.sources["Widget.qml"]
        self.assertNotRegex(source, r"\bid:\s*helper\b")
        self.assertNotRegex(source, r"\bhelper\.(running|command|signal)")
        self.assertRegex(source, r'"spawn": function \(id, command\) \{ return helperFactory\.createObject\(widget,\s*'
                                 r'\{"runId": id,\s*"command": command\}\); \}')
        # Each process tells its own run number with every event.
        self.assertIn("widget.run.outputFinished(instance.runId)", source)
        self.assertIn("widget.run.processExited(instance.runId, code, status)", source)
        # Freeing a process (once, when it ends or at once if it already has) is Lanzador.js's job,
        # tested in JsBehaviourTests; the widget keeps no list of processes and frees none.
        self.assertNotRegex(source, r"\bprocesses\b|\bdiscarded\b|destroy\(")

    def test_widget_does_nothing_when_it_is_loaded(self):
        source = self.sources["Widget.qml"]
        completed = re.search(r"Component\.onCompleted:\s*\{(.*?)\n    \}", source, re.DOTALL)
        self.assertIsNotNone(completed)
        body = completed.group(1)
        self.assertIn("Estado.subscribe(subscriber)", body)
        self.assertIn("Estado.setRunner(runner)", body)
        for forbidden in ("start(", "launch(", "running", "command", "restart", "Estado.fail", "Estado.finish"):
            with self.subTest(word=forbidden):
                self.assertNotIn(forbidden, body)
        # Only the panel (an explicit user request) asks for anything.
        self.assertNotIn("Estado.start(", source)
        self.assertNotRegex(source, r"\blaunch\(\s*\"")
        self.assertEqual(len(re.findall(r"(?<![\w.])Text\s*\{", source)), 0)

    def test_widget_gets_its_fixed_command_and_folder_from_the_tested_script(self):
        # The command and the folder are built by Lanzador.command and Lanzador.directory, which
        # JsBehaviourTests runs; the widget holds no command of its own.
        source = self.sources["Widget.qml"]
        self.assertIn('readonly property string moduleDirectory: Lanzador.directory(Qt.resolvedUrl("."))', source)
        self.assertIn('"directory": function () { return widget.moduleDirectory; }', source)
        self.assertEqual(source.count('"command": command'), 1)  # Only createObject's initial value of the process.
        self.assertNotRegex(source, r"/usr/bin/python3|driver_lcd\.py|\"-I\"|\"-B\"")
        self.assertNotRegex(source, r"\b(sh|bash)\b\s*[\",]\s*-c|\"-c\"")
        self.assertNotRegex(source, r"Quickshell\.execDetached|Qt\.openUrlExternally")
        script = (MODULE / "Lanzador.js").read_text()
        self.assertEqual(script.count('["/usr/bin/python3", "-I", "-B", folder + "/driver_lcd.py", name]'), 1)

    def test_widget_forwards_every_process_event_to_the_tested_run_logic(self):
        # What happens with those events (order, exit code, watchdog, late events, destruction) is
        # checked by running Lanzador.js in JsBehaviourTests; here only that the widget wires them all.
        source = self.sources["Widget.qml"]
        self.assertIn('import "Lanzador.js" as Lanzador', source)
        self.assertEqual(len(re.findall(r"Lanzador\.create\(", source)), 1)
        self.assertRegex(source, r"onTriggered:\s*widget\.run\.watchdogExpired\(\)")
        self.assertRegex(source, r"onStreamFinished:\s*widget\.run\.outputFinished\(instance\.runId\)")
        self.assertRegex(source, r"onExited:\s*function \(code, status\)\s*\{\s*widget\.run\.processExited\(instance\.runId, code, status\);")
        self.assertIn('"spawn": function (id, command) {', source)
        self.assertIn("readonly property string collected: collector.text", source)
        for effect in ("directory", "spawn", "finish", "fail", "changed"):
            with self.subTest(effect=effect):
                self.assertEqual(len(re.findall(rf'"{effect}": function', source)), 1)
        # Exactly the effects Lanzador.js uses, no more (the old begin/running/signal/output/discard
        # effects would be ignored and the processes would leak).
        script = (MODULE / "Lanzador.js").read_text()
        self.assertEqual(sorted(set(re.findall(r"effects\.(\w+)\(", script))),
                         ["changed", "directory", "fail", "finish", "spawn"])
        self.assertEqual(len(re.findall(r'(?m)^        "\w+": function', source)), 5)
        self.assertIn('"finish": function (text, code) { Estado.finish(text, code); }', source)
        self.assertIn('"fail": function (code) { Estado.fail(code); }', source)
        self.assertIn("widget.run.launch(name, Estado.watchdogMs(name))", source)
        destruction = re.search(r"Component\.onDestruction:\s*\{(.*?)\n    \}", source, re.DOTALL)
        self.assertIsNotNone(destruction)
        self.assertIn("Estado.unsubscribe(subscriber)", destruction.group(1))
        self.assertIn("Estado.clearRunner(runner)", destruction.group(1))
        self.assertIn("widget.run.destroyed()", destruction.group(1))
        # The timer only mirrors the run; the widget keeps no copy of its rules.
        for forbidden in ("maybeFinish", "exitCode", "streamed", "exited:"):
            with self.subTest(word=forbidden):
                self.assertNotIn(forbidden, source)

    def test_widget_tooltip_and_panel_hint_come_from_the_tested_texts(self):
        self.assertIn("Textos.tooltip(serviceState, errorCode, I18n.selectedLanguage)", self.sources["Widget.qml"])
        self.assertRegex(self.sources["Widget.qml"], r"widget\.errorCode = Estado\.error\(\)")
        self.assertIn("Textos.permissionHint(panel.permissionCommand, panel.language)", self.sources["Panel.qml"])
        self.assertIn("report.orden_permisos", self.sources["Panel.qml"])

    def test_panel_owns_no_process_and_no_timer(self):
        # Closing the panel destroys it, so a helper owned by it would die mid-action (finding 5).
        source = self.panel
        for forbidden in ("Process", "Timer", "Quickshell.Io", "StdioCollector", "helper", "running", "interval",
                          "setInterval", "setTimeout", "/usr/bin/python3", "moduleDirectory"):
            with self.subTest(word=forbidden):
                self.assertNotIn(forbidden, source)

    def test_panel_only_asks_and_actions_start_only_from_explicit_clicks(self):
        source = self.panel
        self.assertEqual(source.count("Estado.start("), 1)
        self.assertRegex(source, r"function start\(name: string\): void \{\s*Estado\.start\(name\);\s*\}")
        for action in ("activar", "desactivar", "estado"):
            calls = re.findall(rf'panel\.start\("{action}"\)', source)
            self.assertEqual(len(calls), 1 if action != "estado" else 2, action)
        for action in ("activar", "desactivar"):
            self.assertRegex(source, rf'onClicked:\s*panel\.start\("{action}"\)')
        # The one automatic request is the read-only check, made when the user opens the panel.
        completed = re.search(r"Component\.onCompleted:\s*\{(.*?)\n    \}", source, re.DOTALL)
        self.assertIsNotNone(completed)
        self.assertEqual(re.findall(r'start\("([a-z]+)"\)', completed.group(1)), ["estado"])

    def test_panel_warns_that_an_update_needs_the_service_disabled_first(self):
        self.assertIn('Textos.t("hint.update"', self.sources["Panel.qml"])


class WatchdogTests(unittest.TestCase):
    """The panel watchdog must outlast the helper's own worst case (finding 4)."""

    def watchdogs(self):
        source = (MODULE / "Estado.js").read_text()
        block = re.search(r"const WATCHDOG_MS = \{(.*?)\};", source, re.DOTALL)
        self.assertIsNotNone(block)
        return {name: int(value) for name, value in re.findall(r'"([a-z]+)":\s*(\d+)', block.group(1))}

    def test_every_action_has_a_watchdog_above_the_worst_case_of_its_helper(self):
        watchdogs = self.watchdogs()
        self.assertEqual(set(watchdogs), set(control.MAX_CALLS))
        for action, calls in control.MAX_CALLS.items():
            with self.subTest(action=action):
                worst_case_ms = calls * control.TIMEOUT * 1000
                self.assertGreaterEqual(watchdogs[action], worst_case_ms + 10000)

    def test_the_documented_maximum_is_the_real_one(self):
        # activar: daemon-reload, enable, restart, show; desactivar: disable, daemon-reload, show.
        # test_control.py counts the calls actually made and compares them with this table.
        self.assertEqual(control.MAX_CALLS, {"estado": 1, "activar": 4, "desactivar": 3})


NODE = Path("/usr/bin/node")

# One bar widget as the tests see it: the real run logic (Lanzador.js) wired to the real shared state
# (Estado.js), with the processes, the timer and the output replaced by a log. rig(log, state) returns
# {run, runner}. state.directory is the module folder (default "/m"), state.output what the helper
# "prints" (state.outputs[id] for one run in particular), state.beginThrows makes creating the process
# fail, state.spawnNull makes the factory give no process (as createObject does when it cannot),
# state.startThrows makes starting a created process fail, state.lastCode keeps the code the run
# reported, state.alive the runs whose process is still alive, state.commands the command each run was
# started with, state.processes the process objects and state.destroyed how many times each was freed.
# The fake process is the contract Lanzador.js relies on: running (read, and set to true to start),
# signal(n), collected and destroy(); it logs "begin:<action>:<id>" when started, "signal:<id>:<n>"
# and "discard:<id>" when freed.
LAUNCH_RIG = '''
function rig(log, state) {
    state.alive = state.alive || {};
    state.commands = state.commands || {};
    state.outputs = state.outputs || {};
    state.processes = state.processes || {};
    state.destroyed = state.destroyed || {};
    const run = Lanzador.create({
        directory: function () { return state.directory === undefined ? "/m" : state.directory; },
        spawn: function (id, command) {
            if (state.beginThrows)
                throw new Error("cannot start");
            if (state.spawnNull)
                return null;
            state.commands[id] = command;
            const process = {
                get collected() { return state.outputs[id] !== undefined ? state.outputs[id] : state.output; },
                get running() { return state.alive[id] === true; },
                set running(value) {
                    if (state.startThrows)
                        throw new Error("cannot run");
                    state.alive[id] = value;
                    if (value)
                        log.push("begin:" + command[command.length - 1] + ":" + id);
                },
                signal: function (number) { log.push("signal:" + id + ":" + number); },
                destroy: function () {
                    state.destroyed[id] = (state.destroyed[id] || 0) + 1;
                    log.push("discard:" + id);
                }
            };
            state.processes[id] = process;
            return process;
        },
        finish: function (text, code) {
            state.lastCode = code;
            log.push("finish:" + code);
            Estado.finish(text, code);
        },
        fail: function (code) {
            log.push("fail:" + code);
            Estado.fail(code);
        },
        changed: function (launched, watchdogMs) { log.push("changed:" + launched + ":" + watchdogMs); }
    });
    const runner = function (name) { run.launch(name, Estado.watchdogMs(name)); };
    Estado.setRunner(runner);
    return {run: run, runner: runner};
}
'''


class NodeRequirementTests(unittest.TestCase):
    """The behaviour tests of the QML scripts need Node.js; without it they fail, they are never skipped."""

    def test_node_is_installed_because_the_script_tests_need_it(self):
        self.assertTrue(NODE.is_file(),
                        f"{NODE} is missing: the tests of Estado.js, Textos.js and Lanzador.js run on Node.js. "
                        "Install the Fedora package nodejs (sudo dnf install nodejs).")

    def test_the_readme_declares_node_as_a_requirement_of_the_tests(self):
        readme = (MODULE / "README.md").read_text()
        self.assertIn("/usr/bin/node", readme)
        self.assertIn("nodejs", readme)
        self.assertNotRegex(readme, r"(?i)se omiten")

    def test_node_is_a_test_requirement_only_never_a_runtime_package(self):
        manifest = json.loads((MODULE / "module.json").read_text())
        self.assertNotIn("nodejs", json.dumps(manifest))


# Widget.qml itself, run on Node.js: tests/qml_widget.js reads its bindings and handlers from the real
# file and evaluates them against fakes of the Quickshell objects (see there). widgetRig() makes one widget;
# its processes are the fakes the factory created (output(text) and exit(code, status) are what the
# runtime would emit), its log lists what Lanzador.js asked them to do.
WIDGET_RIG = '''
function widgetRig(spawnNull) {
    const log = [];
    const loaded = loadWidget({log: log, spawnNull: spawnNull === true,
                               Qt: {resolvedUrl: function () { return "file:///m/"; }}});
    return {log: log, loaded: loaded, widget: loaded.widget, processes: loaded.processes, timer: loaded.timer};
}
'''
ACTIVE_REPORT = '{"ok":true,"servicio":"active"}'


class WidgetGlueTests(unittest.TestCase):
    """The glue of Widget.qml (timer, process factory, event forwarding, registration, cleanup) by behaviour."""

    def run_widget(self, code):
        source = (MODULE / "Widget.qml").read_text()
        script = ("const WIDGET_QML = " + json.dumps(source) + ";\n" + (MODULE / "tests/qml_widget.js").read_text()
                  + WIDGET_RIG + code)
        libraries = [f"{name}={MODULE / (name + '.js')}" for name in ("Estado", "Lanzador")]
        reply = subprocess.run([str(NODE), str(MODULE / "tests/js_harness.js"), *libraries],  # noqa: S603 - fixed binary, fixed scripts, no shell
                               input=script, capture_output=True, encoding="utf-8", timeout=30, check=False,
                               env={"PATH": "/usr/bin"})
        self.assertEqual(reply.returncode, 0, reply.stderr)
        return json.loads(reply.stdout)

    def test_loading_the_widget_starts_nothing_and_registering_only_makes_it_available(self):
        got = self.run_widget('''(function () {
            const rig = widgetRig();
            const before = {processes: rig.processes.length, log: rig.log.slice(), launched: rig.widget.launched,
                            timerRunning: rig.timer.running(), interval: rig.timer.interval(),
                            repeat: rig.timer.repeat(), report: rig.widget.report, errorCode: rig.widget.errorCode,
                            directory: rig.widget.moduleDirectory, action: Estado.action()};
            rig.loaded.completed();
            return {before: before, processes: rig.processes.length, log: rig.log, action: Estado.action(),
                    timerRunning: rig.timer.running()};
        })()''')
        self.assertEqual(got["before"], {"processes": 0, "log": [], "launched": False, "timerRunning": False,
                                         "interval": 0, "repeat": False, "errorCode": "", "directory": "/m",
                                         "report": {"ok": True, "servicio": "unchecked"}, "action": ""})
        self.assertEqual((got["processes"], got["log"], got["action"], got["timerRunning"]), (0, [], "", False))

    def test_a_requested_run_makes_one_process_arms_the_timer_and_the_report_reaches_the_widget(self):
        got = self.run_widget('''(function () {
            const rig = widgetRig();
            rig.loaded.completed();
            const started = Estado.start("estado");
            const during = {started: started, processes: rig.processes.length, command: rig.processes[0].command,
                            runId: rig.processes[0].runId, launched: rig.widget.launched,
                            watchdog: rig.widget.watchdog, timerRunning: rig.timer.running(),
                            interval: rig.timer.interval(), log: rig.log.slice()};
            rig.processes[0].output('%s');
            const afterOutput = {log: rig.log.slice(), launched: rig.widget.launched};
            rig.processes[0].exit(0, 0);
            return {during: during, afterOutput: afterOutput, log: rig.log, launched: rig.widget.launched,
                    timerRunning: rig.timer.running(), report: rig.widget.report, errorCode: rig.widget.errorCode,
                    shared: Estado.get(), action: Estado.action()};
        })()'''.replace("%s", ACTIVE_REPORT))
        self.assertEqual(got["during"], {
            "started": True, "processes": 1, "runId": 1, "launched": True, "watchdog": 30000, "timerRunning": True,
            "interval": 30000, "command": ["/usr/bin/python3", "-I", "-B", "/m/driver_lcd.py", "estado"],
            "log": ["running:1:true"]})
        self.assertEqual(got["afterOutput"], {"log": ["running:1:true"], "launched": True})
        self.assertEqual(got["log"], ["running:1:true", "destroy:1"])
        self.assertEqual((got["launched"], got["timerRunning"], got["errorCode"], got["action"]), (False, False, "", ""))
        self.assertEqual(got["report"], {"ok": True, "servicio": "active"})
        self.assertEqual(got["shared"], got["report"])

    def test_the_end_of_the_process_may_come_before_its_output_and_the_run_still_ends_once(self):
        got = self.run_widget('''(function () {
            const rig = widgetRig();
            rig.loaded.completed();
            Estado.start("activar");
            const watchdog = rig.widget.watchdog;
            rig.processes[0].exit(0, 0);
            const waiting = {launched: rig.widget.launched, log: rig.log.slice()};
            rig.processes[0].output('%s');
            return {watchdog: watchdog, waiting: waiting, log: rig.log, launched: rig.widget.launched,
                    report: rig.widget.report};
        })()'''.replace("%s", ACTIVE_REPORT))
        self.assertEqual(got["watchdog"], 90000)
        self.assertEqual(got["waiting"], {"launched": True, "log": ["running:1:true"]})
        self.assertEqual(got["log"], ["running:1:true", "destroy:1"])
        self.assertEqual((got["launched"], got["report"]), (False, {"ok": True, "servicio": "active"}))

    def test_a_crash_or_a_signal_is_a_failed_run_not_a_report(self):
        got = self.run_widget('''(function () {
            const rig = widgetRig();
            rig.loaded.completed();
            Estado.start("estado");
            rig.processes[0].output("");
            rig.processes[0].exit(139, 1);
            return {errorCode: rig.widget.errorCode, report: rig.widget.report, launched: rig.widget.launched,
                    log: rig.log};
        })()''')
        self.assertEqual(got, {"errorCode": "arranque", "report": {"ok": False, "error": "arranque"},
                               "launched": False, "log": ["running:1:true", "destroy:1"]})

    def test_the_timer_firing_kills_the_stuck_helper_and_the_events_of_a_dead_run_change_nothing(self):
        got = self.run_widget('''(function () {
            const rig = widgetRig();
            rig.loaded.completed();
            Estado.start("estado");
            rig.timer.trigger();
            const expired = {errorCode: rig.widget.errorCode, launched: rig.widget.launched,
                             timerRunning: rig.timer.running(), log: rig.log.slice()};
            Estado.start("estado");
            const second = {processes: rig.processes.length, runId: rig.processes[1].runId};
            rig.processes[0].output('%s');
            rig.processes[0].exit(0, 0);
            const stale = {launched: rig.widget.launched, report: rig.widget.report, log: rig.log.slice()};
            rig.processes[1].output('%s');
            rig.processes[1].exit(0, 0);
            return {expired: expired, second: second, stale: stale, log: rig.log, report: rig.widget.report};
        })()'''.replace("%s", ACTIVE_REPORT))
        self.assertEqual(got["expired"], {"errorCode": "tiempo_agotado", "launched": False, "timerRunning": False,
                                          "log": ["running:1:true", "signal:1:9"]})
        self.assertEqual(got["second"], {"processes": 2, "runId": 2})
        # The killed helper's late end frees its process once and does not finish the new run.
        self.assertEqual(got["stale"], {"launched": True, "report": {"ok": False, "error": "tiempo_agotado"},
                                        "log": ["running:1:true", "signal:1:9", "running:2:true", "destroy:1"]})
        self.assertEqual(got["log"][-1], "destroy:2")
        self.assertEqual(got["report"], {"ok": True, "servicio": "active"})

    def test_a_process_that_cannot_be_made_is_a_failed_launch_with_nothing_left_running(self):
        got = self.run_widget('''(function () {
            const rig = widgetRig(true);
            rig.loaded.completed();
            return {started: Estado.start("estado"), errorCode: rig.widget.errorCode, launched: rig.widget.launched,
                    timerRunning: rig.timer.running(), processes: rig.processes.length, log: rig.log};
        })()''')
        self.assertEqual(got, {"started": False, "errorCode": "arranque", "launched": False, "timerRunning": False,
                               "processes": 0, "log": []})

    def test_destroying_the_widget_stops_its_helper_and_leaves_the_shared_state_without_it(self):
        got = self.run_widget('''(function () {
            const rig = widgetRig();
            rig.loaded.completed();
            Estado.start("estado");
            const before = rig.widget.report;
            rig.loaded.destruction();
            const after = {started: Estado.start("estado"), error: Estado.error(), shared: Estado.get(),
                           report: rig.widget.report, errorCode: rig.widget.errorCode,
                           processes: rig.processes.length, log: rig.log};
            return {before: before, after: after};
        })()''')
        self.assertEqual(got["before"], {"ok": True, "servicio": "unchecked"})
        self.assertEqual(got["after"], {"started": False, "error": "arranque", "shared": {"ok": False, "error": "arranque"},
                                        "report": {"ok": True, "servicio": "unchecked"}, "errorCode": "",
                                        "processes": 1, "log": ["running:1:true", "signal:1:9"]})

    def test_destroying_one_widget_leaves_another_usable(self):
        got = self.run_widget('''(function () {
            const first = widgetRig();
            const second = widgetRig();
            first.loaded.completed();
            second.loaded.completed();
            second.loaded.destruction();
            return {started: Estado.start("estado"), first: first.processes.length, second: second.processes.length};
        })()''')
        self.assertEqual(got, {"started": True, "first": 1, "second": 0})


class JsBehaviourTests(unittest.TestCase):
    """Runs Textos.js, Estado.js and Lanzador.js (plain scripts, no Qt needed) so their behaviour is exercised."""

    def run_js(self, code):
        libraries = [f"{name}={MODULE / (name + '.js')}" for name in ("Textos", "Estado", "Lanzador")]
        reply = subprocess.run([str(NODE), str(MODULE / "tests/js_harness.js"), *libraries],  # noqa: S603 - fixed binary, fixed scripts, no shell
                               input=code, capture_output=True, encoding="utf-8", timeout=30, check=False,
                               env={"PATH": "/usr/bin"})
        self.assertEqual(reply.returncode, 0, reply.stderr)
        return json.loads(reply.stdout)

    def test_pick_uses_the_text_of_the_value_or_the_fallback_in_both_languages(self):
        for language, table in (("es", js_table("es")), ("en", js_table("en"))):
            for state in list(control.SERVICE_STATES) + ["not-installed", "unknown", "unchecked", "error"]:
                with self.subTest(language=language, state=state):
                    got = self.run_js(f'Textos.pick("tooltip", "{state}", "unknown", "{language}")')
                    self.assertEqual(got, table["tooltip." + state])
            with self.subTest(language=language, state="never-heard-of-it"):
                got = self.run_js(f'Textos.pick("tooltip", "never-heard-of-it", "unknown", "{language}")')
                self.assertEqual(got, table["tooltip.unknown"])
            with self.subTest(language=language, text="prototype keys are not texts"):
                got = self.run_js(f'Textos.pick("error", "constructor", "salida_invalida", "{language}")')
                self.assertEqual(got, table["error.salida_invalida"])

    def test_a_missing_runner_is_a_visible_failure_and_nothing_stays_busy(self):
        got = self.run_js('''(function () {
            const started = Estado.start("estado");
            return {started: started, action: Estado.action(), error: Estado.error(), report: Estado.get()};
        })()''')
        self.assertEqual(got, {"started": False, "action": "", "error": "arranque",
                               "report": {"ok": False, "error": "arranque"}})

    def test_one_action_at_a_time_and_only_known_ones(self):
        got = self.run_js('''(function () {
            const calls = [];
            Estado.setRunner(function (name) { calls.push(name); });
            const first = Estado.start("activar");
            const second = Estado.start("estado");
            const busy = Estado.action();
            Estado.fail("tiempo_agotado");
            const unknown = Estado.start("borrar");
            const inherited = Estado.start("constructor");
            return {first: first, second: second, busy: busy, unknown: unknown, inherited: inherited,
                    calls: calls, action: Estado.action()};
        })()''')
        self.assertEqual(got, {"first": True, "second": False, "busy": "activar", "unknown": False,
                               "inherited": False, "calls": ["activar"], "action": ""})

    def test_a_runner_that_throws_ends_as_a_failure_not_as_a_stuck_action(self):
        got = self.run_js('''(function () {
            Estado.setRunner(function () { throw new Error("no helper"); });
            const started = Estado.start("estado");
            return {started: started, action: Estado.action(), error: Estado.error()};
        })()''')
        self.assertEqual(got, {"started": False, "action": "", "error": "arranque"})

    def test_a_timeout_frees_the_state_so_the_user_can_try_again(self):
        got = self.run_js('''(function () {
            const calls = [];
            Estado.setRunner(function (name) { calls.push(name); });
            Estado.start("activar");
            Estado.fail("tiempo_agotado");
            const stuck = Estado.action() !== "";
            const callsBefore = calls.length;
            const again = Estado.start("estado");
            return {stuck: stuck, callsBefore: callsBefore, again: again, calls: calls.slice(),
                    running: Estado.action()};
        })()''')
        self.assertEqual(got, {"stuck": False, "callsBefore": 1, "again": True, "calls": ["activar", "estado"],
                               "running": "estado"})

    def test_the_helper_reply_is_validated_before_it_is_shown(self):
        got = self.run_js('''(function () {
            Estado.setRunner(function () {});
            const outcomes = {};
            const cases = {
                valid: ['{"ok": true, "servicio": "active", "dispositivo": "found"}', 0],
                not_json_exit_0: ["not json", 0],
                empty_exit_1: ["", 1],
                killed: ["", -1],
                refused: ['{"ok": false, "error": "root"}', 1],
                refused_without_code: ['{"ok": false}', 1],
                no_service: ['{"ok": true}', 0],
                service_not_text: ['{"ok": true, "servicio": 3}', 0],
                ok_not_boolean: ['{"ok": "yes", "servicio": "active"}', 0],
                array: ["[1]", 0],
                null_reply: ["null", 0]
            };
            for (const name of Object.keys(cases)) {
                Estado.start("estado");
                Estado.finish(cases[name][0], cases[name][1]);
                outcomes[name] = {action: Estado.action(), error: Estado.error(), ok: Estado.get().ok,
                                  servicio: Estado.get().servicio || ""};
            }
            return outcomes;
        })()''')
        free = {"action": ""}
        self.assertEqual(got["valid"], {**free, "error": "", "ok": True, "servicio": "active"})
        expected = {"not_json_exit_0": "salida_invalida", "empty_exit_1": "arranque", "killed": "arranque",
                    "refused": "root", "refused_without_code": "salida_invalida", "no_service": "salida_invalida",
                    "service_not_text": "salida_invalida", "ok_not_boolean": "salida_invalida",
                    "array": "salida_invalida", "null_reply": "salida_invalida"}
        for name, code in expected.items():
            with self.subTest(case=name):
                self.assertEqual(got[name], {**free, "error": code, "ok": False, "servicio": ""})

    def test_listeners_are_told_and_a_broken_one_does_not_stop_the_others(self):
        got = self.run_js('''(function () {
            let told = 0;
            const good = function () { told += 1; };
            Estado.setRunner(function () {});
            Estado.subscribe(function () { throw new Error("unloaded item"); });
            Estado.subscribe(good);
            Estado.subscribe(good);
            Estado.start("estado");
            const afterStart = told;
            Estado.finish('{"ok": true, "servicio": "inactive"}', 0);
            return {afterStart: afterStart, afterFinish: told};
        })()''')
        self.assertEqual(got, {"afterStart": 1, "afterFinish": 2})

    def test_an_action_finishes_and_is_kept_after_the_panel_closed(self):
        got = self.run_js('''(function () {
            let panelCalls = 0;
            let widgetCalls = 0;
            const panel = function () { panelCalls += 1; };
            const widget = function () { widgetCalls += 1; };
            Estado.setRunner(function () {});
            Estado.subscribe(widget);
            Estado.subscribe(panel);
            Estado.start("activar");
            Estado.unsubscribe(panel);
            Estado.finish('{"ok": true, "servicio": "active", "habilitado": "enabled"}', 0);
            return {panelCalls: panelCalls, widgetCalls: widgetCalls, action: Estado.action(),
                    servicio: Estado.get().servicio};
        })()''')
        self.assertEqual(got, {"panelCalls": 1, "widgetCalls": 2, "action": "", "servicio": "active"})

    def test_a_replaced_runner_is_not_cleared_by_the_old_widget(self):
        got = self.run_js('''(function () {
            const old = function () {};
            const current = function () {};
            Estado.setRunner(old);
            Estado.setRunner(current);
            Estado.clearRunner(old);
            const kept = Estado.start("estado");
            Estado.fail("interrumpida");
            Estado.clearRunner(current);
            const cleared = Estado.start("estado");
            return {kept: kept, cleared: cleared, error: Estado.error()};
        })()''')
        self.assertEqual(got, {"kept": True, "cleared": False, "error": "arranque"})

    def test_destroying_the_widget_registered_last_leaves_the_other_widgets_usable(self):
        got = self.run_js('''(function () {
            const launched = [];
            const first = function (name) { launched.push("first:" + name); };
            const second = function (name) { launched.push("second:" + name); };
            const third = function (name) { throw new Error("its helper is busy"); };
            Estado.setRunner(first);
            Estado.setRunner(second);
            Estado.clearRunner(second);
            const started = Estado.start("estado");
            Estado.finish('{"ok": true, "servicio": "active"}', 0);
            Estado.setRunner(third);
            const fellBack = Estado.start("estado");
            Estado.finish('{"ok": true, "servicio": "active"}', 0);
            Estado.clearRunner(first);
            const none = Estado.start("estado");
            return {started: started, fellBack: fellBack, none: none, launched: launched, error: Estado.error()};
        })()''')
        self.assertEqual(got, {"started": True, "fellBack": True, "none": False,
                               "launched": ["first:estado", "first:estado"], "error": "arranque"})

    def test_two_widgets_with_real_run_logic_survive_the_destruction_of_either(self):
        got = self.run_js(LAUNCH_RIG + '''(function () {
            const logA = [], logB = [], logC = [];
            const stateA = {output: '{"ok": true, "servicio": "active"}', beginThrows: false};
            const stateB = {output: "", beginThrows: false};
            const stateC = {output: "", beginThrows: false};
            const a = rig(logA, stateA);
            const b = rig(logB, stateB);
            // The bar that registered last is destroyed while idle: the other one must still work.
            Estado.clearRunner(b.runner);
            b.run.destroyed();
            const started = Estado.start("estado");
            a.run.processExited(a.run.runId(), 0, 0);
            a.run.outputFinished(a.run.runId());
            const afterFirst = {started: started, logA: logA.slice(), logB: logB.slice(),
                                servicio: Estado.get().servicio, action: Estado.action()};
            // A new bar starts an action and is destroyed in the middle of it.
            const c = rig(logC, stateC);
            logA.length = 0;
            Estado.start("activar");
            Estado.clearRunner(c.runner);
            c.run.destroyed();
            const interrupted = {logC: logC.slice(), error: Estado.error(), action: Estado.action()};
            const again = Estado.start("estado");
            return {afterFirst: afterFirst, interrupted: interrupted, again: again, logA: logA.slice()};
        })()''')
        self.assertEqual(got["afterFirst"], {
            "started": True,
            "logA": ["begin:estado:1", "changed:true:30000", "changed:false:30000", "discard:1", "finish:0"],
            "logB": [], "servicio": "active", "action": ""})
        self.assertEqual(got["interrupted"], {
            "logC": ["begin:activar:1", "changed:true:90000", "signal:1:9", "fail:interrumpida"],
            "error": "interrumpida", "action": ""})
        self.assertTrue(got["again"])
        self.assertEqual(got["logA"], ["begin:estado:2", "changed:true:30000"])

    def test_a_refused_action_keeps_the_last_report_of_the_service_and_any_other_failure_does_not(self):
        got = self.run_js('''(function () {
            Estado.setRunner(function () {});
            const outcomes = {};
            const codes = ["root", "no_instalado", "no_autorizado", "copia_distinta", "unidad_enlace",
                           "tiempo_agotado", "systemctl_fallo", "entrada", "arranque", "salida_invalida"];
            for (const code of codes) {
                Estado.start("estado");
                Estado.finish('{"ok": true, "servicio": "active", "dispositivo": "found"}', 0);
                Estado.start("activar");
                Estado.finish(JSON.stringify({ok: false, error: code}), 1);
                const report = Estado.get();
                outcomes[code] = {ok: report.ok, servicio: report.servicio || "", error: Estado.error(),
                                  action: Estado.action()};
            }
            return outcomes;
        })()''')
        for code in ("root", "no_instalado", "no_autorizado", "copia_distinta", "unidad_enlace"):
            with self.subTest(code=code):
                self.assertEqual(got[code], {"ok": True, "servicio": "active", "error": code, "action": ""})
        for code in ("tiempo_agotado", "systemctl_fallo", "entrada", "arranque", "salida_invalida"):
            with self.subTest(code=code):
                self.assertEqual(got[code], {"ok": False, "servicio": "", "error": code, "action": ""})

    def test_a_refusal_before_any_check_stays_unchecked_and_a_new_report_clears_the_refusal(self):
        got = self.run_js('''(function () {
            Estado.setRunner(function () {});
            Estado.start("activar");
            Estado.finish('{"ok": false, "error": "no_autorizado"}', 1);
            const first = {servicio: Estado.get().servicio, error: Estado.error()};
            Estado.start("estado");
            Estado.finish('{"ok": true, "servicio": "inactive"}', 0);
            return {first: first, after: {servicio: Estado.get().servicio, error: Estado.error()}};
        })()''')
        self.assertEqual(got, {"first": {"servicio": "unchecked", "error": "no_autorizado"},
                               "after": {"servicio": "inactive", "error": ""}})

    def test_the_tooltip_still_says_what_the_service_is_doing_after_a_refused_action(self):
        for language in ("es", "en"):
            table = js_table(language)
            for state in ("active", "inactive", "failed", "unchecked"):
                for code in ("no_autorizado", "copia_distinta", "root"):
                    with self.subTest(language=language, state=state, code=code):
                        got = self.run_js(f'Textos.tooltip("{state}", "{code}", "{language}")')
                        self.assertEqual(got, table["tooltip." + state] + " " + table["error." + code])
            with self.subTest(language=language, case="no refusal"):
                self.assertEqual(self.run_js(f'Textos.tooltip("active", "", "{language}")'), table["tooltip.active"])
                self.assertEqual(self.run_js(f'Textos.tooltip("active", null, "{language}")'), table["tooltip.active"])
            with self.subTest(language=language, case="a failed check is not a refusal"):
                self.assertEqual(self.run_js(f'Textos.tooltip("error", "systemctl_fallo", "{language}")'),
                                 table["tooltip.error"])
            with self.subTest(language=language, case="unknown code"):
                self.assertEqual(self.run_js(f'Textos.tooltip("active", "constructor", "{language}")'),
                                 table["tooltip.active"] + " " + table["error.salida_invalida"])

    def test_the_widget_state_after_a_refusal_is_the_state_of_the_service_not_an_error(self):
        got = self.run_js('''(function () {
            Estado.setRunner(function () {});
            Estado.start("estado");
            Estado.finish('{"ok": true, "servicio": "active"}', 0);
            Estado.start("activar");
            Estado.finish('{"ok": false, "error": "copia_distinta"}', 1);
            const report = Estado.get();
            const serviceState = report.ok === true ? report.servicio : "error";
            return {serviceState: serviceState, tooltip: Textos.tooltip(serviceState, Estado.error(), "es")};
        })()''')
        table = js_table("es")
        self.assertEqual(got, {"serviceState": "active",
                               "tooltip": table["tooltip.active"] + " " + table["error.copia_distinta"]})
        self.assertNotIn(table["tooltip.error"], got["tooltip"])

    def test_the_permission_hint_shows_the_real_command_or_names_the_script(self):
        for language in ("es", "en"):
            table = js_table(language)
            for command in ("bash '/data/my config/swayshell/modules/driver-lcd-cyberpowerpc/instalar-permisos.sh'",
                            "bash /a/b$&c/instalar-permisos.sh"):
                with self.subTest(language=language, command=command):
                    got = self.run_js(f"Textos.permissionHint({json.dumps(command)}, {json.dumps(language)})")
                    self.assertEqual(got, table["hint.no_permission"].replace("{command}", command))
                    self.assertNotIn("{command}", got)
                    self.assertNotIn("~/.config", got)
            for command in ("null", '""', "7", "undefined"):
                with self.subTest(language=language, command=command):
                    got = self.run_js(f"Textos.permissionHint({command}, {json.dumps(language)})")
                    self.assertEqual(got, table["hint.no_permission_generic"])
                    self.assertNotIn("{", got)

    def test_both_orders_of_exit_and_output_end_the_run_once_with_the_output(self):
        got = self.run_js(LAUNCH_RIG + '''(function () {
            const log = [];
            const state = {output: '{"ok": true, "servicio": "active"}', beginThrows: false};
            const w = rig(log, state);
            const seen = {};
            Estado.start("estado");
            w.run.processExited(w.run.runId(), 0, 0);
            seen.exitOnly = {action: Estado.action(), busy: w.run.busy(), log: log.slice()};
            w.run.outputFinished(w.run.runId());
            seen.exitFirst = {action: Estado.action(), servicio: Estado.get().servicio, busy: w.run.busy(),
                              log: log.slice()};
            log.length = 0;
            state.output = '{"ok": true, "servicio": "inactive"}';
            Estado.start("estado");
            w.run.outputFinished(w.run.runId());
            seen.outputOnly = {action: Estado.action(), busy: w.run.busy(), log: log.slice()};
            w.run.processExited(w.run.runId(), 0, 0);
            seen.outputFirst = {action: Estado.action(), servicio: Estado.get().servicio, busy: w.run.busy(),
                                log: log.slice()};
            return seen;
        })()''')
        armed = ["begin:estado:1", "changed:true:30000"]
        done = armed + ["changed:false:30000", "discard:1", "finish:0"]
        self.assertEqual(got["exitOnly"], {"action": "estado", "busy": True, "log": armed})
        self.assertEqual(got["exitFirst"], {"action": "", "servicio": "active", "busy": False, "log": done})
        self.assertEqual(got["outputOnly"], {"action": "estado", "busy": True, "log": ["begin:estado:2", "changed:true:30000"]})
        self.assertEqual(got["outputFirst"], {"action": "", "servicio": "inactive", "busy": False,
                                              "log": ["begin:estado:2", "changed:true:30000", "changed:false:30000",
                                                      "discard:2", "finish:0"]})

    def test_the_exit_code_is_the_helpers_own_or_minus_one_when_it_did_not_exit_normally(self):
        direct = self.run_js("[Lanzador.exitCode(0, 0), Lanzador.exitCode(5, 0), Lanzador.exitCode(0, 1), "
                             "Lanzador.exitCode(9, 1), Lanzador.exitCode(3, 2)]")
        self.assertEqual(direct, [0, 5, -1, -1, -1])
        got = self.run_js(LAUNCH_RIG + '''(function () {
            const log = [];
            const state = {output: "", beginThrows: false, lastCode: null};
            const w = rig(log, state);
            const cases = {
                clean: [0, 0, '{"ok": true, "servicio": "active"}'],
                exit_3_not_json: [3, 0, "oops"],
                exit_0_not_json: [0, 0, "oops"],
                crashed: [0, 1, ""],
                signalled: [9, 1, ""]
            };
            const seen = {};
            for (const name of Object.keys(cases)) {
                state.output = cases[name][2];
                Estado.start("estado");
                w.run.processExited(w.run.runId(), cases[name][0], cases[name][1]);
                w.run.outputFinished(w.run.runId());
                seen[name] = {code: state.lastCode, error: Estado.error()};
            }
            return seen;
        })()''')
        self.assertEqual(got, {"clean": {"code": 0, "error": ""}, "exit_3_not_json": {"code": 3, "error": "arranque"},
                               "exit_0_not_json": {"code": 0, "error": "salida_invalida"},
                               "crashed": {"code": -1, "error": "arranque"},
                               "signalled": {"code": -1, "error": "arranque"}})

    def test_the_watchdog_frees_a_stuck_helper_once_and_late_events_change_nothing(self):
        got = self.run_js(LAUNCH_RIG + '''(function () {
            const log = [];
            const state = {output: '{"ok": true, "servicio": "active"}', beginThrows: false};
            const w = rig(log, state);
            const seen = {};
            for (const name of ["estado", "activar", "desactivar"]) {
                log.length = 0;
                Estado.start(name);
                seen["armed_" + name] = log[1];
                w.run.watchdogExpired();
            }
            log.length = 0;
            Estado.start("activar");
            w.run.watchdogExpired();
            seen.expired = {log: log.slice(), action: Estado.action(), error: Estado.error(), busy: w.run.busy()};
            const killed = w.run.runId();
            log.length = 0;
            w.run.processExited(killed, 0, 1);
            w.run.outputFinished(killed);
            w.run.watchdogExpired();
            seen.late = {log: log.slice(), action: Estado.action(), error: Estado.error()};
            seen.again = Estado.start("estado");
            w.run.processExited(w.run.runId(), 0, 0);
            w.run.outputFinished(w.run.runId());
            log.length = 0;
            w.run.watchdogExpired();
            seen.afterNormalEnd = {log: log.slice(), servicio: Estado.get().servicio, error: Estado.error()};
            return seen;
        })()''')
        self.assertEqual([got["armed_estado"], got["armed_activar"], got["armed_desactivar"]],
                         ["changed:true:30000", "changed:true:90000", "changed:true:70000"])
        self.assertEqual(got["expired"], {
            "log": ["begin:activar:4", "changed:true:90000", "changed:false:90000", "signal:4:9",
                    "fail:tiempo_agotado"],
            "action": "", "error": "tiempo_agotado", "busy": False})
        # The killed process is only freed when it reports its end, and only once.
        self.assertEqual(got["late"], {"log": ["discard:4"], "action": "", "error": "tiempo_agotado"})
        self.assertTrue(got["again"])
        self.assertEqual(got["afterNormalEnd"], {"log": [], "servicio": "active", "error": ""})

    def test_destroying_the_widget_during_an_action_reports_it_and_idle_destruction_reports_nothing(self):
        got = self.run_js(LAUNCH_RIG + '''(function () {
            const log = [];
            const state = {output: '{"ok": true, "servicio": "active"}', beginThrows: false};
            const w = rig(log, state);
            const seen = {};
            w.run.destroyed();
            seen.idle = {log: log.slice(), error: Estado.error()};
            Estado.start("activar");
            const id = w.run.runId();
            w.run.destroyed();
            seen.during = {log: log.slice(), action: Estado.action(), error: Estado.error(), busy: w.run.busy()};
            log.length = 0;
            w.run.processExited(id, 0, 1);
            w.run.outputFinished(id);
            w.run.watchdogExpired();
            seen.late = {log: log.slice(), error: Estado.error()};
            return seen;
        })()''')
        self.assertEqual(got["idle"], {"log": [], "error": ""})
        self.assertEqual(got["during"], {
            "log": ["begin:activar:1", "changed:true:90000", "signal:1:9", "fail:interrumpida"],
            "action": "", "error": "interrumpida", "busy": False})
        self.assertEqual(got["late"], {"log": [], "error": "interrumpida"})

    def test_a_helper_that_cannot_start_leaves_the_run_idle_and_the_next_try_works(self):
        got = self.run_js(LAUNCH_RIG + '''(function () {
            const log = [];
            const state = {output: "", beginThrows: true};
            const w = rig(log, state);
            const failed = Estado.start("estado");
            const afterFailure = {failed: failed, log: log.slice(), busy: w.run.busy(), action: Estado.action(),
                                  error: Estado.error()};
            state.beginThrows = false;
            const retried = Estado.start("estado");
            let twice = "no error";
            try { w.run.launch("estado", 30000); } catch (e) { twice = e.message; }
            return {afterFailure: afterFailure, retried: retried, log: log.slice(), twice: twice};
        })()''')
        self.assertEqual(got["afterFailure"], {"failed": False, "log": [], "busy": False, "action": "",
                                               "error": "arranque"})
        self.assertTrue(got["retried"])
        self.assertEqual(got["log"], ["begin:estado:2", "changed:true:30000"])
        self.assertEqual(got["twice"], "helper busy")

    def test_a_factory_that_gives_no_process_or_a_process_that_will_not_run_leaves_the_run_idle(self):
        # The widget's createObject gives null when it cannot make the process; a process that was made
        # but cannot start must be freed (once), not left behind.
        got = self.run_js(LAUNCH_RIG + '''(function () {
            const log = [];
            const state = {output: ""};
            const w = rig(log, state);
            state.spawnNull = true;
            const nullStarted = Estado.start("estado");
            const afterNull = {started: nullStarted, log: log.slice(), busy: w.run.busy(), action: Estado.action(),
                               error: Estado.error()};
            state.spawnNull = false;
            state.startThrows = true;
            const throwStarted = Estado.start("estado");
            const afterThrow = {started: throwStarted, log: log.slice(), busy: w.run.busy(), action: Estado.action(),
                                error: Estado.error(), destroyed: Object.assign({}, state.destroyed),
                                alive: Object.assign({}, state.alive)};  // Copies: the retry below starts run 3.
            state.startThrows = false;
            const retried = Estado.start("estado");
            return {afterNull: afterNull, afterThrow: afterThrow, retried: retried, log: log.slice(),
                    destroyed: state.destroyed};
        })()''')
        self.assertEqual(got["afterNull"], {"started": False, "log": [], "busy": False, "action": "",
                                            "error": "arranque"})
        self.assertEqual(got["afterThrow"], {"started": False, "log": ["discard:2"], "busy": False, "action": "",
                                             "error": "arranque", "destroyed": {"2": 1}, "alive": {}})
        self.assertTrue(got["retried"])
        self.assertEqual(got["log"], ["discard:2", "begin:estado:3", "changed:true:30000"])
        self.assertEqual(got["destroyed"], {"2": 1})

    def test_every_process_is_freed_exactly_once_in_both_orders_and_after_duplicate_events(self):
        # Review finding 3: the old widget freed a process on its exit event and again when the run
        # was discarded from inside that same event; each process must be destroyed once.
        got = self.run_js(LAUNCH_RIG + '''(function () {
            const log = [];
            const state = {output: '{"ok": true, "servicio": "active"}'};
            const w = rig(log, state);
            const seen = {};
            // Exit first, then the end of the output.
            Estado.start("estado");
            state.alive[1] = false;
            w.run.processExited(1, 0, 0);
            w.run.outputFinished(1);
            w.run.processExited(1, 0, 0);
            w.run.outputFinished(1);
            // Output first, then the exit.
            Estado.start("estado");
            w.run.outputFinished(2);
            state.alive[2] = false;
            w.run.processExited(2, 0, 0);
            w.run.processExited(2, 0, 0);
            w.run.outputFinished(2);
            // A run the watchdog ended while its process was already gone, with a stale exit afterwards.
            Estado.start("activar");
            state.alive[3] = false;
            w.run.watchdogExpired();
            w.run.processExited(3, 0, 1);
            w.run.watchdogExpired();
            w.run.destroyed();
            // A run destroyed with its widget: the process is signalled but not freed here (the widget
            // owns it as its child and takes it along).
            Estado.start("estado");
            w.run.destroyed();
            return {destroyed: state.destroyed, log: log.slice(), signals: log.filter(function (line) {
                return line.indexOf("signal") === 0; })};
        })()''')
        self.assertEqual(got["destroyed"], {"1": 1, "2": 1, "3": 1})
        self.assertEqual(got["signals"], ["signal:4:9"])
        self.assertEqual(got["log"].count("discard:4"), 0)

    def test_a_process_the_watchdog_gave_up_on_is_kept_until_it_ends_and_then_freed_once(self):
        got = self.run_js(LAUNCH_RIG + '''(function () {
            const log = [];
            const state = {output: ""};
            const w = rig(log, state);
            Estado.start("activar");
            w.run.watchdogExpired();
            const whileRunning = {destroyed: Object.assign({}, state.destroyed), alive: state.alive[1],
                                  log: log.slice()};
            // A second watchdog or a destruction cannot free or signal it again.
            w.run.watchdogExpired();
            w.run.destroyed();
            const afterSecond = {destroyed: Object.assign({}, state.destroyed), log: log.slice()};
            // Its own events (in both orders and repeated) free it exactly once.
            state.alive[1] = false;
            w.run.outputFinished(1);
            w.run.processExited(1, 0, 1);
            w.run.processExited(1, 0, 1);
            return {whileRunning: whileRunning, afterSecond: afterSecond, destroyed: state.destroyed,
                    log: log.slice()};
        })()''')
        killed = ["begin:activar:1", "changed:true:90000", "changed:false:90000", "signal:1:9", "fail:tiempo_agotado"]
        self.assertEqual(got["whileRunning"], {"destroyed": {}, "alive": True, "log": killed})
        self.assertEqual(got["afterSecond"], {"destroyed": {}, "log": killed})
        self.assertEqual(got["destroyed"], {"1": 1})
        self.assertEqual(got["log"], killed + ["discard:1"])

    def test_the_output_is_read_from_the_process_of_the_run_that_ended(self):
        got = self.run_js(LAUNCH_RIG + '''(function () {
            const log = [];
            const state = {output: '{"ok": true, "servicio": "inactive"}',
                           outputs: {2: '{"ok": true, "servicio": "active"}'}};
            const w = rig(log, state);
            Estado.start("estado");
            w.run.processExited(1, 0, 0);
            w.run.outputFinished(1);
            const first = Estado.get().servicio;
            Estado.start("estado");
            w.run.processExited(2, 0, 0);
            w.run.outputFinished(2);
            return {first: first, second: Estado.get().servicio};
        })()''')
        self.assertEqual(got, {"first": "inactive", "second": "active"})

    def test_the_fixed_command_and_the_module_folder_are_built_by_the_tested_script(self):
        got = self.run_js('''(function () {
            const thrown = function (f) { try { f(); } catch (e) { return e.message; } return "no error"; };
            return {
                command: Lanzador.command("/home/u/m", "activar"),
                unknown: thrown(function () { Lanzador.command("/m", "rm"); }),
                inherited: thrown(function () { Lanzador.command("/m", "toString"); }),
                relative: thrown(function () { Lanzador.command("m", "estado"); }),
                empty: thrown(function () { Lanzador.command("", "estado"); }),
                missing: thrown(function () { Lanzador.command(undefined, "estado"); }),
                plain: Lanzador.directory("file:///home/u/modulos/driver-lcd-cyberpowerpc/"),
                encoded: Lanzador.directory("file:///home/u/mis%20m%C3%B3dulos/x/"),
                noSlash: Lanzador.directory("file:///home/u/x"),
                remote: Lanzador.directory("https://example.invalid/x/"),
                qrc: Lanzador.directory("qrc:/x/"),
                malformed: Lanzador.directory("file:///home/%E0%A4%A/"),
                nothing: Lanzador.directory(undefined)
            };
        })()''')
        self.assertEqual(got["command"], ["/usr/bin/python3", "-I", "-B", "/home/u/m/driver_lcd.py", "activar"])
        self.assertEqual(got["unknown"], "unknown action")
        self.assertEqual(got["inherited"], "unknown action")
        for case in ("relative", "empty", "missing"):
            with self.subTest(case=case):
                self.assertEqual(got[case], "helper unavailable")
        self.assertEqual(got["plain"], "/home/u/modulos/driver-lcd-cyberpowerpc")
        self.assertEqual(got["encoded"], "/home/u/mis módulos/x")
        self.assertEqual(got["noSlash"], "/home/u/x")
        for case in ("remote", "qrc", "malformed", "nothing"):
            with self.subTest(case=case):
                self.assertEqual(got[case], "")

    def test_every_run_starts_the_command_of_its_action_in_the_module_folder(self):
        got = self.run_js(LAUNCH_RIG + '''(function () {
            const log = [];
            const state = {output: '{"ok": true, "servicio": "active"}', directory: "/home/u/m"};
            const w = rig(log, state);
            for (const name of ["estado", "activar", "desactivar"]) {
                Estado.start(name);
                w.run.processExited(w.run.runId(), 0, 0);
                w.run.outputFinished(w.run.runId());
            }
            return state.commands;
        })()''')
        self.assertEqual(got, {str(number): ["/usr/bin/python3", "-I", "-B", "/home/u/m/driver_lcd.py", name]
                               for number, name in ((1, "estado"), (2, "activar"), (3, "desactivar"))})

    def test_a_module_folder_that_is_not_usable_fails_the_start_and_launches_nothing(self):
        got = self.run_js(LAUNCH_RIG + '''(function () {
            const log = [];
            const state = {output: "", directory: ""};
            const w = rig(log, state);
            const started = Estado.start("activar");
            const failed = {started: started, log: log.slice(), busy: w.run.busy(), action: Estado.action(),
                            error: Estado.error()};
            state.directory = "/m";
            return {failed: failed, retried: Estado.start("activar"), log: log.slice()};
        })()''')
        self.assertEqual(got["failed"], {"started": False, "log": [], "busy": False, "action": "", "error": "arranque"})
        self.assertTrue(got["retried"])
        self.assertEqual(got["log"], ["begin:activar:1", "changed:true:90000"])

    def test_late_events_of_a_run_the_watchdog_ended_cannot_touch_the_next_run(self):
        # Review finding 4: events carry the number of their run.
        got = self.run_js(LAUNCH_RIG + '''(function () {
            const log = [];
            const state = {output: '{"ok": true, "servicio": "inactive"}', outputs: {1: '{"ok": true, "servicio": "active"}'}};
            const w = rig(log, state);
            Estado.start("activar");
            const stale = w.run.runId();
            w.run.watchdogExpired();
            const second = Estado.start("estado");
            const fresh = w.run.runId();
            log.length = 0;
            // The killed process of run 1 reports its end now, in both orders, while run 2 is in progress.
            w.run.outputFinished(stale);
            w.run.processExited(stale, 0, 1);
            const afterStale = {log: log.slice(), busy: w.run.busy(), action: Estado.action(),
                                report: Estado.get(), error: Estado.error()};
            // The log is cumulative: only what the exit of run 2 itself adds counts here.
            const before = log.length;
            w.run.processExited(fresh, 0, 0);
            const afterExit = {log: log.slice(before), busy: w.run.busy()};
            w.run.outputFinished(fresh);
            return {second: second, stale: stale, fresh: fresh, afterStale: afterStale, afterExit: afterExit,
                    log: log.slice(), busy: w.run.busy(), action: Estado.action(), servicio: Estado.get().servicio,
                    error: Estado.error(), code: state.lastCode};
        })()''')
        self.assertTrue(got["second"])
        self.assertEqual((got["stale"], got["fresh"]), (1, 2))
        # Still waiting for run 2: the report is still the timeout of run 1 and nothing was finished or failed.
        self.assertEqual(got["afterStale"], {"log": ["discard:1"], "busy": True, "action": "estado",
                                             "report": {"ok": False, "error": "tiempo_agotado"}, "error": ""})
        self.assertEqual(got["afterExit"], {"log": [], "busy": True})
        self.assertEqual(got["log"], ["discard:1", "changed:false:30000", "discard:2", "finish:0"])
        self.assertEqual((got["busy"], got["action"], got["servicio"], got["error"], got["code"]),
                         (False, "", "inactive", "", 0))

    def test_a_new_action_right_after_the_watchdog_launches_even_if_the_old_process_is_still_alive(self):
        # Review finding 5: the stuck process is not waited for.
        got = self.run_js(LAUNCH_RIG + '''(function () {
            const log = [];
            const state = {output: '{"ok": true, "servicio": "active"}'};
            const w = rig(log, state);
            Estado.start("activar");
            w.run.watchdogExpired();
            const stuckStillAlive = state.alive[1];
            const again = Estado.start("estado");
            return {again: again, stuckStillAlive: stuckStillAlive, error: Estado.error(), action: Estado.action(),
                    busy: w.run.busy(), log: log.slice(), alive: state.alive};
        })()''')
        self.assertTrue(got["again"])
        self.assertTrue(got["stuckStillAlive"])
        self.assertEqual((got["error"], got["action"], got["busy"]), ("", "estado", True))
        # The stuck process still runs (it was signalled, not waited for), so it is not freed yet.
        self.assertEqual(got["log"], ["begin:activar:1", "changed:true:90000", "changed:false:90000", "signal:1:9",
                                      "fail:tiempo_agotado", "begin:estado:2", "changed:true:30000"])
        self.assertEqual(got["alive"], {"1": True, "2": True})

    def test_a_process_that_already_ended_is_not_signalled_by_the_watchdog_or_the_destruction(self):
        got = self.run_js(LAUNCH_RIG + '''(function () {
            const log = [];
            const state = {output: ""};
            const w = rig(log, state);
            Estado.start("estado");
            state.alive[1] = false;
            w.run.watchdogExpired();
            const watchdog = log.filter(function (line) { return line.indexOf("signal") === 0; });
            log.length = 0;
            Estado.start("estado");
            state.alive[2] = false;
            w.run.destroyed();
            return {watchdog: watchdog, destroyed: log.filter(function (line) { return line.indexOf("signal") === 0; })};
        })()''')
        self.assertEqual(got, {"watchdog": [], "destroyed": []})

    def test_watchdog_values_come_from_the_table_and_unknown_names_get_none(self):
        got = self.run_js('''(function () {
            return {estado: Estado.watchdogMs("estado"), activar: Estado.watchdogMs("activar"),
                    desactivar: Estado.watchdogMs("desactivar"), other: Estado.watchdogMs("x"),
                    inherited: Estado.watchdogMs("toString")};
        })()''')
        self.assertEqual(got, {"estado": 30000, "activar": 90000, "desactivar": 70000, "other": 0, "inherited": 0})


class PythonRuleTests(unittest.TestCase):
    BANNED_IMPORTS: ClassVar[set] = {"socket", "ssl", "http", "urllib", "requests", "ftplib", "smtplib", "telnetlib",
                      "xmlrpc", "pickle", "ctypes"}

    def test_production_python_compiles_and_avoids_dangerous_constructs(self):
        files = production_python()
        self.assertGreaterEqual(len(files), 8)
        for path in files:
            with self.subTest(path=path.name):
                tree = ast.parse(path.read_text(), filename=str(path))
                for node in ast.walk(tree):
                    if isinstance(node, ast.Import):
                        names = {alias.name.split(".")[0] for alias in node.names}
                    elif isinstance(node, ast.ImportFrom):
                        names = {(node.module or "").split(".")[0]}
                    else:
                        names = set()
                    self.assertFalse(names & self.BANNED_IMPORTS, names)
                    if isinstance(node, ast.Call):
                        function = node.func
                        if isinstance(function, ast.Name):
                            self.assertNotIn(function.id, {"eval", "exec", "compile", "__import__"})
                        if isinstance(function, ast.Attribute):
                            self.assertNotIn(function.attr, {"system", "popen", "spawn", "spawnl"})
                        for keyword in node.keywords:
                            self.assertNotEqual((keyword.arg, getattr(keyword.value, "value", None)), ("shell", True))

    def test_only_scripts_that_need_it_name_sudo(self):
        for path in production_python():
            with self.subTest(path=path.name):
                self.assertNotIn("sudo", path.read_text())

    def test_nvidia_is_never_required(self):
        for path in module_files():
            if path.suffix in {".py", ".json", ".sh"} and path != THIS_FILE and "tests" not in path.parts:
                with self.subTest(path=path.name):
                    self.assertNotRegex(path.read_text().lower(), r"rpmfusion|rpm fusion|akmod|dnf ")


if __name__ == "__main__":
    unittest.main()
