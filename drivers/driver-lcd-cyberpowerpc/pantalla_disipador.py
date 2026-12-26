"""Entry point: python3 -I -B pantalla_disipador.py servicio RUTA_REGISTRO|estado|activar|desactivar.

This file is the trust anchor of the module, so it uses only the standard library. Before it
imports anything from the package (cooler_lcd), the commands that start or enable the service
(servicio and activar) compare the SHA-256 of every file of this copy with the one swayshell
authorized. A copy edited by hand is refused without running a single line of it, whichever file
of the package was edited. The one file this check cannot cover is this launcher itself: whoever
can rewrite it can rewrite the record too.

Each file is read from disk exactly once: the bytes that are hashed are the bytes that run. For
servicio and activar the package is imported from those bytes (VerifiedFinder), never from the disk
again, so an edit made between the check and the import changes nothing that runs. estado and
desactivar are not checked (see VERIFIED), so they import the package from disk as usual.

servicio receives the path of swayshell's authorization record from the unit (control.unit_content
writes the same path in ConditionPathExists=), so the service reads exactly the file systemd tested,
whatever its own environment says. The other commands take the path from the environment.

Isolated mode (-I) does not put the script directory on sys.path, so the package next to this file
is made importable explicitly: for the checked commands through the verified bytes, only after the
check; for the others by adding the directory to sys.path. With -B nothing is written inside the
module, which keeps the authorized copy byte for byte (the verified importer never writes bytecode).
"""
import hashlib
import importlib.machinery
import importlib.util
import json
import os
from pathlib import Path
import stat
import sys

MODULE_ID = "driver-lcd-cyberpowerpc"
MAX_BYTES = 5 * 1024 * 1024  # The module installer's own size limit.
METADATA = ".source.json"  # Installer metadata, excluded from the fingerprint like the installer does.
TRUST_MAX_BYTES = 65536  # swayshell's own size limit for an authorization record.
# Exit status of the service when its code is not the authorized one; the unit does not restart on it.
REFUSED = 3
ACTIONS = ("estado", "activar", "desactivar")
# Commands that run or enable the service: they check the code before importing the package and import
# exactly the bytes they checked. desactivar and estado do not: removing the service must work after
# swayshell revoked the module.
VERIFIED = ("servicio", "activar")
# The only top-level names the verified importer serves: this launcher (the package imports it) and the package.
VERIFIED_ROOTS = ("pantalla_disipador", "cooler_lcd")

# The texts the launcher can show before it trusts anything of the package; textos.py reuses them.
TEXTOS = {
    "es": {
        "uso": "Uso: pantalla_disipador.py servicio RUTA_REGISTRO|estado|activar|desactivar",
        "error.no_instalado": "El módulo no está instalado en el perfil del usuario.",
        "error.copia_distinta": "La copia instalada no coincide con la autorizada; vuelve a instalar y autorizar el módulo.",
        "error.no_autorizado": "El módulo no está autorizado en swayshell; autorízalo con swayshellctl module trust.",
    },
    "en": {
        "uso": "Usage: pantalla_disipador.py servicio RECORD_PATH|estado|activar|desactivar",
        "error.no_instalado": "The module is not installed in the user profile.",
        "error.copia_distinta": "The installed copy differs from the trusted one; install and trust the module again.",
        "error.no_autorizado": "The module is not trusted in swayshell; trust it with swayshellctl module trust.",
    },
}


class ControlError(Exception):
    """Carries a short code; the widget maps it to its own es/en text."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


def idioma(entorno=None):
    entorno = os.environ if entorno is None else entorno
    for variable in ("LC_ALL", "LC_MESSAGES", "LANG"):
        valor = entorno.get(variable, "")
        if valor and valor not in ("C", "POSIX"):
            return "en" if valor.lower().startswith("en") else "es"
    return "es"


def texto(clave, entorno=None):
    return TEXTOS[idioma(entorno)][clave]


def state_home(environment=None):
    """Same rule as swayshell: an absolute XDG_STATE_HOME, otherwise ~/.local/state."""
    environment = os.environ if environment is None else environment
    configured = environment.get("XDG_STATE_HOME", "")
    return Path(configured) if configured.startswith("/") else Path.home() / ".local/state"


def trust_record(environment=None):
    """Where swayshell keeps the authorization of this module; it deletes it on update, change or removal."""
    return state_home(environment) / "swayshell" / "module-trust" / (MODULE_ID + ".json")


def read_trust(path=None):
    """swayshell's authorization record as a dict, or None unless it passes swayshell's own checks.

    A regular file (never a link) with mode 0600 under the size limit, in a directory that is not
    a link, holding a JSON object. Without a path, the one the environment gives (trust_record).
    """
    path = trust_record() if path is None else Path(path)
    if not path.is_absolute():
        return None
    try:
        if path.parent.is_symlink():
            return None
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(descriptor, "rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode) != 0o600 or info.st_size > TRUST_MAX_BYTES:
                return None
            record = json.loads(stream.read(TRUST_MAX_BYTES + 1))
    except (OSError, ValueError, RecursionError):
        return None
    return record if isinstance(record, dict) else None


def authorized_fingerprint(path=None):
    """The SHA-256 swayshell authorized for this module, or ControlError("no_autorizado")."""
    record = read_trust(path)
    digest = record.get("sha256") if record else None
    if not isinstance(digest, str) or not digest:
        raise ControlError("no_autorizado")
    return digest


def read_tree(directory):
    """(SHA-256, {relative name: bytes}) of the copy; every file is read exactly once.

    The digest is over relative names and bytes, in the same order the installer uses. The bytes
    returned are the very ones that were hashed, so whoever runs them runs what was checked.
    """
    directory = Path(directory)
    if directory.is_symlink() or not directory.is_dir():
        raise ControlError("no_instalado")
    digest = hashlib.sha256()
    remaining = MAX_BYTES
    paths = []
    files = {}
    def walk_error(error):
        # A folder that cannot be listed is a copy that cannot be measured, never one to skip.
        raise ControlError("copia_distinta")

    for parent, directories, filenames in os.walk(directory, onerror=walk_error):
        directories[:] = sorted(name for name in directories
                                if name != ".git" and not (Path(parent) == directory and name == METADATA))
        # os.walk lists a link to a folder among the folders and does not enter it: it would be
        # neither hashed nor refused. Links of any kind are not part of an authorized copy.
        if any((Path(parent) / name).is_symlink() for name in directories):
            raise ControlError("copia_distinta")
        paths.extend(Path(parent) / name for name in filenames)
    for path in sorted(paths):
        relative = path.relative_to(directory)
        if ".git" in relative.parts or relative == Path(METADATA):
            continue
        try:
            descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(descriptor, "rb") as stream:
                if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                    raise ControlError("copia_distinta")
                content = stream.read(remaining + 1)
        except OSError:
            raise ControlError("copia_distinta") from None
        if len(content) > remaining:
            raise ControlError("copia_distinta")
        remaining -= len(content)
        name = relative.as_posix()
        try:
            encoded = name.encode("utf-8")
        except UnicodeEncodeError:
            # A name that is not UTF-8 cannot be in the record's digest: refuse, do not crash.
            raise ControlError("copia_distinta") from None
        digest.update(len(encoded).to_bytes(4, "big") + encoded)
        digest.update(len(content).to_bytes(8, "big") + content)
        files[name] = content
    return digest.hexdigest(), files


def fingerprint(directory):
    """SHA-256 over relative names and bytes, in the same order the installer uses."""
    return read_tree(directory)[0]


def verified_tree(directory, record=None):
    """(authorized SHA-256, {name: bytes}) if directory holds exactly that code, otherwise ControlError.

    record is the authorization file to read; without it, the one the environment gives.
    """
    digest = authorized_fingerprint(record)
    found, files = read_tree(directory)
    if found != digest:
        raise ControlError("copia_distinta")
    return digest, files


def verify_authorized(directory, record=None):
    """The authorized SHA-256 if directory holds exactly that code, otherwise ControlError."""
    return verified_tree(directory, record)[0]


class VerifiedLoader(importlib.machinery.SourceFileLoader):
    """Runs the bytes that were hashed. It never opens the file and never reads or writes bytecode."""

    def __init__(self, fullname, path, content):
        super().__init__(fullname, path)
        self.content = content

    def get_data(self, path):
        if path != self.path:
            raise OSError(path)
        return self.content

    def path_stats(self, path):
        raise OSError(path)  # No stat of the disk, so no cached bytecode is compared or trusted.


class VerifiedFinder:
    """Serves the package and this launcher from the verified bytes; any other name is not found."""

    def __init__(self, directory, files):
        self.directory = Path(directory)
        self.files = files

    def find_spec(self, fullname, path=None, target=None):
        if fullname.partition(".")[0] not in VERIFIED_ROOTS:
            return None
        base = fullname.replace(".", "/")
        for name, is_package in ((base + "/__init__.py", True), (base + ".py", False)):
            content = self.files.get(name)
            if content is None:
                continue
            location = str(self.directory / name)
            spec = importlib.util.spec_from_file_location(fullname, location,
                                                          loader=VerifiedLoader(fullname, location, content))
            if is_package:
                spec.submodule_search_locations = []  # Not the folder: a file added later is not found either.
            return spec
        return None


def refuse(command, code):
    """Reports a refusal in the way the caller expects, before any code of the package ran."""
    if command == "servicio":
        print(texto("error." + code), file=sys.stderr)
        return REFUSED
    print(json.dumps({"ok": False, "error": code}))
    print(texto("error." + code), file=sys.stderr)
    return 1


def main(arguments):
    directory = Path(os.path.realpath(__file__)).parent
    command = arguments[0] if arguments else ""
    if command == "servicio" and len(arguments) == 2:
        record = arguments[1]
    elif command in ACTIONS and len(arguments) == 1:
        record = None
    else:
        print(texto("uso"), file=sys.stderr)
        return 2
    if command in VERIFIED:
        try:
            _, files = verified_tree(directory, record)
        except ControlError as error:
            return refuse(command, error.code)
        # From now on the package comes from the bytes just checked, not from the disk.
        sys.meta_path.insert(0, VerifiedFinder(directory, files))
    else:
        sys.path.insert(0, str(directory))
    # Only now is anything of the package imported (and so run).
    from cooler_lcd.control import main as control_main
    return control_main([command])


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
