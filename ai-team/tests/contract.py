"""Lo que todo adaptador de sistema debe cumplir.

No es un TestCase: cada sistema hereda de SystemContract y de unittest.TestCase, y da
`make_system()` (con HOME y carpetas temporales) y `make_program(nombre, código)`, que crea un
programa de Python encontrable por `find` y devuelve su ruta.
"""

import tempfile
import time
from pathlib import Path

from core.system import Folders, Missing, TimedOut, Unavailable, Untrusted

LIMIT = 64 * 1024


def alive(pid):
    try:
        text = Path(f'/proc/{pid}/stat').read_text(encoding='utf-8')
    except OSError:
        return False
    return text.rsplit(')', 1)[1].split()[0] != 'Z'


class SystemContract:
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.scratch = Path(temp.name)
        self.system = self.make_system()

    def make_system(self):
        raise NotImplementedError

    def make_program(self, name, code):
        raise NotImplementedError

    def test_folders_are_absolute_distinct_and_not_created(self):
        folders = self.system.folders()
        self.assertIsInstance(folders, Folders)
        self.assertTrue(all(path.is_absolute() for path in folders))
        self.assertEqual(len(set(folders)), len(folders))
        for path in folders[1:]:
            self.assertEqual(path.name, 'ai-team')
            self.assertFalse(path.exists())

    def test_find_gives_an_absolute_path_or_nothing(self):
        path = self.make_program('programa', 'pass\n')
        self.assertEqual(self.system.find('programa'), path)
        self.assertTrue(Path(path).is_absolute())
        self.assertEqual(self.system.find('no-existe-en-ningun-sitio'), '')

    def test_private_files_round_trip_and_leave_no_temporaries(self):
        path = self.system.folders().config / 'dato.json'
        for data in (b'uno', b'dos\x00'):
            self.system.write_private(path, data)
            self.assertEqual(self.system.read_private(path, LIMIT), data)
        self.assertEqual([p.name for p in path.parent.iterdir()], ['dato.json'])

    def test_a_missing_file_is_told_apart_from_an_untrusted_one(self):
        path = self.system.folders().config / 'dato.json'
        with self.assertRaises(Missing):  # ni la carpeta existe
            self.system.read_private(path, LIMIT)
        self.system.write_private(path, b'12345')
        with self.assertRaises(Missing):
            self.system.read_private(path.with_name('otro.json'), LIMIT)
        self.assertEqual(self.system.read_private(path, 5), b'12345')
        with self.assertRaises(Untrusted):
            self.system.read_private(path, 4)

    def test_a_write_that_cannot_be_done_is_unavailable(self):
        blocker = self.scratch / 'archivo'
        blocker.write_text('x', encoding='utf-8')
        with self.assertRaises(Unavailable):
            self.system.write_private(blocker / 'ai-team' / 'dato', b'x')

    def test_capture_gives_the_output_or_nothing(self):
        cases = {'bien': ("print('hola')\n", 'hola\n'), 'falla': ("print('hola')\nraise SystemExit(3)\n", ''),
                 'mucho': ("print('x' * 70000)\n", '')}
        for name, (code, expected) in cases.items():
            with self.subTest(case=name):
                self.assertEqual(self.system.capture([self.make_program(name, code)], 5), expected)
        self.assertEqual(self.system.capture([str(self.scratch / 'no-existe')], 5), '')

    def test_capture_gives_nothing_after_the_deadline(self):
        slow = self.make_program('lento', 'import time\ntime.sleep(60)\n')
        started = time.monotonic()
        self.assertEqual(self.system.capture([slow], 1), '')
        self.assertLess(time.monotonic() - started, 10)

    def test_a_dialogue_answers_line_by_line_in_an_empty_folder(self):
        code = '''import os, sys
for line in sys.stdin:
    print(f'{line.rstrip()} {len(os.listdir("."))}', flush=True)
'''
        with self.system.dialogue([self.make_program('eco', code)], 5) as talk:
            for word in ('uno', 'dos'):
                talk.send(word)
                self.assertEqual(talk.receive(), f'{word} 0')

    def test_a_silent_program_times_out(self):
        silent = self.make_program('mudo', 'import time\ntime.sleep(60)\n')
        with self.assertRaises(TimedOut), self.system.dialogue([silent], 1) as talk:
            talk.receive()

    def test_an_ended_program_or_a_huge_line_is_unavailable(self):
        for name, code in (('fin', 'pass\n'), ('enorme', "import time\nprint('x' * 70000, flush=True)\ntime.sleep(60)\n")):
            with self.subTest(case=name), self.assertRaises(Unavailable), self.system.dialogue(
                    [self.make_program(name, code)], 5) as talk:
                talk.receive()

    def test_nothing_stays_running_after_a_dialogue(self):
        code = 'import os, time\nprint(os.getpid(), flush=True)\ntime.sleep(60)\n'
        with self.system.dialogue([self.make_program('duerme', code)], 5) as talk:
            pid = int(talk.receive())
        deadline = time.monotonic() + 8
        while alive(pid) and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertFalse(alive(pid))

    def test_a_terminal_that_cannot_be_opened_is_unavailable(self):
        self.assertFalse(self.system.terminal_ready())  # sin programa de terminal
        with self.assertRaises(Unavailable):
            self.system.open_terminal([str(self.scratch / 'agente')], self.system.folders().home)
