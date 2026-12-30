"""Sistema en memoria para probar el núcleo sin tocar el equipo."""

import contextlib
from pathlib import Path

from core.system import Dialogue, Folders, Missing, System, Unavailable, Untrusted


class FakeDialogue(Dialogue):
    """Devuelve en orden las respuestas preparadas; una excepción en la lista se lanza."""

    def __init__(self, replies):
        self.replies = list(replies)
        self.sent = []

    def send(self, line):
        self.sent.append(line)

    def receive(self):
        if not self.replies:
            raise Unavailable('sin más respuestas')
        reply = self.replies.pop(0)
        if isinstance(reply, BaseException):
            raise reply
        return reply


class FakeSystem(System):
    client_name = 'cliente-simulado'
    terminal_name = 'terminal-simulada'

    def __init__(self, programs=None):
        self.programs = dict(programs or {})  # nombre -> ruta
        self.outputs = {}  # tuple(argv) -> salida
        self.files = {}  # Path -> bytes
        self.untrusted = set()
        self.broken = False  # escribir falla
        self.terminal = True
        self.opens = True
        self.replies = []  # respuestas del siguiente diálogo
        self.dialogues = []  # (argv, FakeDialogue)
        self.captured = []
        self.opened = []  # (argv, carpeta)

    def folders(self):
        base = Path('/simulado')
        return Folders(base, base / 'config' / 'ai-team', base / 'data' / 'ai-team', base / 'state' / 'ai-team',
                       base / 'cache' / 'ai-team')

    def find(self, name):
        return self.programs.get(name, '')

    def read_private(self, path, limit):
        if path in self.untrusted:
            raise Untrusted(str(path))
        if path not in self.files:
            raise Missing(str(path))
        if len(self.files[path]) > limit:
            raise Untrusted(str(path))
        return self.files[path]

    def write_private(self, path, data):
        if self.broken:
            raise Unavailable(str(path))
        self.files[path] = data

    def capture(self, argv, seconds):
        self.captured.append((list(argv), seconds))
        return self.outputs.get(tuple(argv), '')

    @contextlib.contextmanager
    def dialogue(self, argv, seconds):
        talk = FakeDialogue(self.replies)
        self.dialogues.append((list(argv), talk))
        yield talk

    def terminal_ready(self):
        return self.terminal

    def open_terminal(self, argv, folder):
        if not self.opens:
            raise Unavailable('no se pudo abrir')
        self.opened.append((list(argv), folder))
