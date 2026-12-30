"""Lo que el núcleo pide a un sistema. Cada sistema lo cumple en su carpeta; el núcleo no sabe cuál es."""

from abc import ABC, abstractmethod
from collections.abc import Sequence
from contextlib import AbstractContextManager
from pathlib import Path
from typing import NamedTuple


class SystemFailure(Exception):
    """Base de los fallos que un sistema comunica al núcleo."""


class Missing(SystemFailure):
    """El archivo no existe."""


class Untrusted(SystemFailure):
    """Existe, pero no es de fiar: enlace, otro dueño, no es archivo normal, ilegible o pasa del límite."""


class TimedOut(SystemFailure):
    """Se agotó el plazo."""


class Unavailable(SystemFailure):
    """No se pudo escribir, arrancar o continuar."""


class Folders(NamedTuple):
    home: Path
    config: Path
    data: Path
    state: Path
    cache: Path


class Dialogue(ABC):
    """Un programa en marcha con el que se habla línea a línea. El plazo es el de toda la conversación."""

    @abstractmethod
    def send(self, line: str) -> None:
        """Envía una línea (sin salto final). Unavailable si no se puede."""

    @abstractmethod
    def receive(self) -> str:
        """La siguiente línea (sin salto final). TimedOut al agotar el plazo; Unavailable si se corta o es enorme."""


class System(ABC):
    @property
    @abstractmethod
    def client_name(self) -> str:
        """Con qué nombre se presenta el módulo a los programas con los que habla."""

    @property
    @abstractmethod
    def terminal_name(self) -> str:
        """La terminal en la que se abren los agentes, para nombrarla en la interfaz."""

    @abstractmethod
    def folders(self) -> Folders:
        """La carpeta personal y las carpetas propias del módulo (config, datos, estado y caché)."""

    @abstractmethod
    def find(self, name: str) -> str:
        """La ruta absoluta de un programa instalado, o ''."""

    @abstractmethod
    def read_private(self, path: Path, limit: int) -> bytes:
        """El contenido de un archivo propio de como mucho `limit` bytes. Missing o Untrusted si no se puede."""

    @abstractmethod
    def write_private(self, path: Path, data: bytes) -> None:
        """Escribe de forma atómica un archivo solo legible por su dueño. Unavailable si no se puede."""

    @abstractmethod
    def capture(self, argv: Sequence[str], seconds: int) -> str:
        """La salida de un programa que termina solo, sin dejar procesos; '' ante cualquier fallo o plazo agotado."""

    @abstractmethod
    def dialogue(self, argv: Sequence[str], seconds: int) -> AbstractContextManager[Dialogue]:
        """Arranca un programa para hablar con él; al salir del `with` no queda en marcha."""

    @abstractmethod
    def terminal_ready(self) -> bool:
        """Si se puede abrir una terminal ahora."""

    @abstractmethod
    def open_terminal(self, argv: Sequence[str], folder: Path) -> None:
        """Abre una terminal aparte que ejecuta `argv` en `folder`. Unavailable si no se puede."""
