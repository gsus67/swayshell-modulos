"""Cómo las pruebas del motor real lanzan el motor y qué muestran al fallar. No necesitan
compilador: el «motor» es un script de Python que se comporta como se pida."""

import os
import sys
import unittest
from pathlib import Path

from .support import EngineOutputOnFailure, EngineProcess, TempHome


class EngineProcessTest(TempHome):
    def launch(self, source, name="motor.py"):
        script = self.home / name
        script.write_text(source, encoding="utf-8")
        engine = EngineProcess([sys.executable, "-I", "-B", str(script)], dict(os.environ), self.home / (name + ".log"))
        self.addCleanup(engine.stop)
        return engine

    def test_an_engine_that_dies_explains_itself(self):
        engine = self.launch("import sys\nprint('salida normal')\nprint('FAIL: motor roto', file=sys.stderr)\nsys.exit(3)\n")
        with self.assertRaises(AssertionError) as caught:
            engine.wait_ready(lambda: False, attempts=100, pause=0.05)
        message = str(caught.exception)
        self.assertIn("código 3", message)
        self.assertIn("FAIL: motor roto", message)
        self.assertIn("salida normal", message)

    def test_an_engine_that_never_becomes_ready_shows_what_it_printed(self):
        engine = self.launch("import sys, time\nprint('arrancando', flush=True)\nprint('aviso', file=sys.stderr, flush=True)\ntime.sleep(60)\n")
        with self.assertRaises(AssertionError) as caught:
            engine.wait_ready(lambda: False, attempts=40, pause=0.05)
        message = str(caught.exception)
        self.assertIn("no estuvo listo", message)
        self.assertIn("aviso", message)
        self.assertIn("arrancando", message)

    def test_a_noisy_engine_is_never_blocked_by_its_own_output(self):
        # Con una tubería que nadie lee, 3 MB de stderr bloquearían al motor antes de
        # llegar a «listo»; con un archivo no.
        marker = self.home / "listo"
        engine = self.launch(
            "import sys, pathlib\n"
            "sys.stderr.write('x' * 3_000_000 + '\\n'); sys.stderr.flush()\n"
            f"pathlib.Path({str(marker)!r}).write_text('ok')\n"
            "import time; time.sleep(60)\n")
        engine.wait_ready(marker.exists, attempts=200, pause=0.05)
        self.assertGreater(len(engine.output()), 3_000_000)

    def test_stop_ends_a_running_engine_and_is_repeatable(self):
        engine = self.launch("import time\ntime.sleep(60)\n")
        self.assertIsNone(engine.process.poll())
        engine.stop()
        self.assertIsNotNone(engine.process.poll())
        engine.stop()

    def test_output_of_an_unreadable_log_says_so(self):
        engine = self.launch("pass\n")
        engine.process.wait(10)
        Path(engine.log_path).unlink()
        self.assertIn("no se pudo leer la salida del motor", engine.output())


class EngineOutputOnFailureTest(TempHome):
    """El informe de fallo de una prueba que lanzó motores lleva su salida, falle donde falle."""

    def case(self, body):
        script = self.home / "motor.py"
        script.write_text("import time\nprint('MARCA-DEL-MOTOR', flush=True)\ntime.sleep(60)\n", encoding="utf-8")
        logs = self.home

        class Inner(EngineOutputOnFailure):
            engine_logs = logs

            def test_it(self):
                engine = self.start_engine([sys.executable, "-I", "-B", str(script)], dict(os.environ))
                engine.wait_ready(lambda: "MARCA-DEL-MOTOR" in engine.output(), attempts=100, pause=0.05)
                body(self)

        result = unittest.TestResult()
        Inner("test_it").run(result)
        return result

    def test_a_failure_after_launch_carries_the_engine_output(self):
        result = self.case(lambda test: test.fail("falla después de lanzar"))
        self.assertEqual(len(result.failures), 1, result.errors)
        text = result.failures[0][1]
        self.assertIn("falla después de lanzar", text)
        self.assertIn("MARCA-DEL-MOTOR", text)

    def test_an_error_after_launch_carries_the_engine_output(self):
        def explode(test):
            raise RuntimeError("explota después de lanzar")

        result = self.case(explode)
        self.assertEqual(len(result.errors), 1, result.failures)
        text = result.errors[0][1]
        self.assertIn("explota después de lanzar", text)
        self.assertIn("MARCA-DEL-MOTOR", text)

    def test_a_passing_test_reports_nothing_and_stops_its_engine(self):
        launched = []

        def fine(test):
            launched.extend(test._engines)

        result = self.case(fine)
        self.assertTrue(result.wasSuccessful(), result.errors + result.failures)
        self.assertEqual(len(launched), 1)
        self.assertIsNotNone(launched[0].process.poll())  # el motor se paró al terminar la prueba

    def test_the_output_is_not_repeated_when_the_message_already_has_it(self):
        def wait_forever(test):
            test._engines[0].wait_ready(lambda: False, attempts=3, pause=0.01)

        result = self.case(wait_forever)
        self.assertEqual(len(result.failures), 1, result.errors)
        self.assertEqual(result.failures[0][1].count("--- salida del motor"), 1)

    def test_an_earlier_failure_of_the_same_result_is_left_alone(self):
        marker = unittest.TestResult()
        marker.failures.append(("otra prueba", "fallo anterior"))

        class Inner(EngineOutputOnFailure):
            def test_it(self):
                pass

        Inner("test_it").run(marker)
        self.assertEqual(marker.failures, [("otra prueba", "fallo anterior")])


if __name__ == "__main__":
    unittest.main()
