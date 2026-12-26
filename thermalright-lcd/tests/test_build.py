import os
import subprocess
import unittest
from pathlib import Path
from unittest import mock

from tlcd import build, paths

from .support import ROOT, TempHome

TOOLS = {"g++": "/fake/g++", "pkg-config": "/fake/pkg-config"}


class FakeToolchain:
    """Sustituye subprocess.run: ningún compilador real, solo registra las órdenes."""

    def __init__(self, fail_on=None, self_test_output="PASS: simulado\n", self_test_error="", self_test_code=0,
                 hang_on=None, hang_output=None, hang_error=None):
        self.calls = []
        self.fail_on = fail_on
        self.self_test_output = self_test_output
        self.self_test_error = self_test_error
        self.self_test_code = self_test_code
        # Una orden que no termina: subprocess la corta por tiempo y entrega lo que
        # alcanzó a escribir (bytes o None, según la versión de Python y el flujo).
        self.hang_on = hang_on
        self.hang_output = hang_output
        self.hang_error = hang_error

    def __call__(self, command, **options):
        self.calls.append([str(part) for part in command])
        program = os.path.basename(command[0])
        if self.hang_on and program == self.hang_on:
            raise subprocess.TimeoutExpired(command, options["timeout"], output=self.hang_output, stderr=self.hang_error)
        if self.fail_on and program == self.fail_on:
            return subprocess.CompletedProcess(command, 1, "", "boom")
        if program == "pkg-config":
            if "--variable=libexecdir" in command:
                return subprocess.CompletedProcess(command, 0, "/fake/libexec\n", "")
            if "--cflags" in command:
                return subprocess.CompletedProcess(command, 0, "-I/fake/include -lfake\n", "")
            return subprocess.CompletedProcess(command, 0, "", "")
        if program == "rcc":
            Path(command[command.index("-o") + 1]).write_text("// rcc", encoding="utf-8")
        if program == "g++":
            Path(command[command.index("-o") + 1]).write_text("binario", encoding="utf-8")
        if program == "engine" and "--self-test" in command:
            return subprocess.CompletedProcess(command, self.self_test_code, self.self_test_output, self.self_test_error)
        return subprocess.CompletedProcess(command, 0, "", "")


class BuildTest(TempHome):
    def run_build(self, toolchain, tools=None):
        which = {**TOOLS, **(tools or {})}
        real_isfile = os.path.isfile
        with mock.patch("tlcd.build.shutil.which", side_effect=lambda name: which.get(name)), \
                mock.patch("tlcd.build.os.path.isfile", side_effect=lambda p: str(p) == "/fake/libexec/rcc" or real_isfile(p)), \
                mock.patch("tlcd.build.os.access", return_value=True), \
                mock.patch("tlcd.build.subprocess.run", toolchain):
            return build.build(ROOT)

    def test_nothing_runs_on_import_or_status(self):
        with mock.patch("tlcd.build.subprocess.run") as run:
            state = build.status(ROOT)
        run.assert_not_called()
        self.assertFalse(state["built"])
        self.assertFalse(state["current"])

    def test_binary_goes_to_user_cache_outside_the_module(self):
        toolchain = FakeToolchain()
        result = self.run_build(toolchain)
        self.assertTrue(result["ok"], result)
        binary = paths.engine_path()
        self.assertTrue(binary.is_file())
        self.assertEqual(binary.parent, self.home / ".cache" / "swayshell" / "thermalright-lcd")
        self.assertNotIn(str(ROOT), str(binary))
        self.assertEqual(oct(binary.stat().st_mode & 0o777), "0o700")

    def test_temporary_files_are_removed_and_module_untouched(self):
        before = sorted(str(p) for p in ROOT.rglob("*"))
        self.run_build(FakeToolchain())
        self.assertEqual(sorted(p.name for p in paths.cache_dir().iterdir()), ["engine.json", "thermalright-lcd-engine"])
        self.assertEqual(before, sorted(str(p) for p in ROOT.rglob("*")))

    def test_commands_use_fedora_pieces_and_no_extras(self):
        toolchain = FakeToolchain()
        self.run_build(toolchain)
        compile_call = next(call for call in toolchain.calls if call[0] == "/fake/g++")
        self.assertIn("-std=c++17", compile_call)
        self.assertIn("-DTLCD_VERSION=\"%s\"" % build.VERSION, compile_call)
        self.assertIn(str(ROOT / "src" / "engine.cpp"), compile_call)
        self.assertIn("-lfake", compile_call)
        joined = " ".join(" ".join(call) for call in toolchain.calls)
        self.assertNotIn("sudo", joined)
        self.assertNotIn("dnf", joined)

    def test_qrc_embeds_the_catalog_as_alias(self):
        text = build.qrc_text(ROOT / "i18n" / "messages.json")
        self.assertIn('alias="i18n/messages.json"', text)
        self.assertIn("<RCC>", text)

    def test_status_is_current_after_build_and_stale_after_change(self):
        self.run_build(FakeToolchain())
        self.assertTrue(build.status(ROOT)["current"])
        build.stamp_path().write_text('{"fingerprint": "otra"}', encoding="utf-8")
        state = build.status(ROOT)
        self.assertTrue(state["built"])
        self.assertFalse(state["current"])

    def test_missing_compiler_is_explained(self):
        result = self.run_build(FakeToolchain(), tools={"g++": None})
        self.assertFalse(result["ok"])
        self.assertIn("compilador C++", result["message"])
        self.assertFalse(paths.engine_path().exists())

    def test_missing_pkg_config_is_explained(self):
        result = self.run_build(FakeToolchain(), tools={"pkg-config": None})
        self.assertFalse(result["ok"])
        self.assertIn("pkg-config", result["message"])

    def test_failed_compile_keeps_no_leftovers(self):
        result = self.run_build(FakeToolchain(fail_on="g++"))
        self.assertFalse(result["ok"])
        self.assertIn("Falló la orden", result["message"])
        self.assertFalse(paths.engine_path().exists())
        self.assertEqual([p.name for p in paths.cache_dir().iterdir()], [])

    def test_self_test_runs_on_the_new_binary_before_it_is_installed(self):
        toolchain = FakeToolchain()
        result = self.run_build(toolchain)
        self.assertTrue(result["ok"], result)
        names = [os.path.basename(call[0]) for call in toolchain.calls]
        self.assertIn("engine", names)
        self.assertGreater(names.index("engine"), names.index("g++"))
        call = toolchain.calls[names.index("engine")]
        self.assertEqual(call[1:], ["--self-test"])
        # Se prueba el binario temporal, no el instalado en la caché.
        self.assertNotEqual(call[0], str(paths.engine_path()))

    def test_self_test_runs_with_the_offscreen_platform_and_no_shell(self):
        seen = {}

        class Recorder(FakeToolchain):
            def __call__(self, command, **options):
                if os.path.basename(command[0]) == "engine":
                    seen.update(options)
                return super().__call__(command, **options)

        self.run_build(Recorder())
        self.assertEqual(seen["env"]["QT_QPA_PLATFORM"], "offscreen")
        self.assertNotIn("shell", seen)

    def test_failed_self_test_keeps_the_previous_engine_and_leaves_no_leftovers(self):
        self.assertTrue(self.run_build(FakeToolchain())["ok"])
        paths.engine_path().write_text("anterior", encoding="utf-8")
        stamp = build.stamp_path().read_text(encoding="utf-8")
        for toolchain in (FakeToolchain(self_test_output="FAIL\n"), FakeToolchain(fail_on="engine")):
            result = self.run_build(toolchain)
            self.assertFalse(result["ok"])
            self.assertEqual(paths.engine_path().read_text(encoding="utf-8"), "anterior")
            self.assertEqual(build.stamp_path().read_text(encoding="utf-8"), stamp)
            self.assertEqual(sorted(p.name for p in paths.cache_dir().iterdir()),
                             ["engine.json", "thermalright-lcd-engine"])

    def test_failed_self_test_message_carries_every_line_the_engine_printed(self):
        # El motor explica cada comprobación fallida en stderr; la primera queda muy
        # por encima de los últimos 600 caracteres y aun así debe llegar al mensaje.
        lines = ["FAIL: comprobación %02d -> «%s»" % (number, "x" * 60) for number in range(30)]
        error = "\n".join(lines) + "\nFAIL: self-test: 30 check(s) failed, each one listed above\n"
        self.assertGreater(len(error), 1800)
        result = self.run_build(FakeToolchain(self_test_output="FAIL\n", self_test_error=error, self_test_code=1))
        self.assertFalse(result["ok"])
        for line in lines:
            self.assertIn(line, result["message"])
        self.assertIn("30 check(s) failed, each one listed above", result["message"])
        self.assertIn("La autocomprobación del motor falló.", result["message"])
        self.assertFalse(paths.engine_path().exists())

    def test_self_test_that_exits_zero_without_pass_still_shows_its_output(self):
        result = self.run_build(FakeToolchain(self_test_output="algo raro\n", self_test_error="FAIL: una comprobación\n"))
        self.assertFalse(result["ok"])
        self.assertIn("FAIL: una comprobación", result["message"])
        self.assertIn("algo raro", result["message"])
        self.assertFalse(paths.engine_path().exists())

    def test_self_test_with_a_nonzero_exit_fails_even_if_it_printed_pass(self):
        result = self.run_build(FakeToolchain(self_test_output="PASS: simulado\n", self_test_error="FAIL: tarde\n", self_test_code=1))
        self.assertFalse(result["ok"])
        self.assertIn("FAIL: tarde", result["message"])
        self.assertFalse(paths.engine_path().exists())

    def test_self_test_output_is_capped_but_keeps_the_first_lines(self):
        error = "FAIL: primera\n" + "y" * (build.SELF_TEST_OUTPUT_LIMIT * 2)
        result = self.run_build(FakeToolchain(self_test_output="FAIL\n", self_test_error=error, self_test_code=1))
        self.assertFalse(result["ok"])
        self.assertIn("FAIL: primera", result["message"])
        self.assertLess(len(result["message"]), build.SELF_TEST_OUTPUT_LIMIT + 200)

    def test_a_self_test_that_hangs_keeps_what_the_engine_had_written(self):
        # Pasó el tiempo: el motor se corta, pero lo que alcanzó a escribir (en stderr y
        # en stdout, como bytes) llega al mensaje junto con la causa.
        result = self.run_build(FakeToolchain(hang_on="engine", hang_output=b"hecho: geometria\n",
                                              hang_error="FAIL: una comprobacion -> «x»\n".encode("utf-8")))
        self.assertFalse(result["ok"])
        self.assertIn("La autocomprobación del motor falló.", result["message"])
        self.assertIn("Se agotó el tiempo (%d s) de la orden:" % build.TIMEOUT, result["message"])
        self.assertIn("--self-test", result["message"])
        self.assertIn("FAIL: una comprobacion -> «x»", result["message"])
        self.assertIn("hecho: geometria", result["message"])
        self.assertFalse(paths.engine_path().exists())
        self.assertEqual([p.name for p in paths.cache_dir().iterdir()], [])

    def test_a_self_test_that_hangs_without_output_still_says_why(self):
        result = self.run_build(FakeToolchain(hang_on="engine"))
        self.assertFalse(result["ok"])
        self.assertIn("La autocomprobación del motor falló.", result["message"])
        self.assertIn("Se agotó el tiempo", result["message"])
        self.assertFalse(paths.engine_path().exists())

    def test_a_hung_self_test_output_is_capped_but_keeps_the_first_lines(self):
        error = ("FAIL: primera\n" + "y" * (build.SELF_TEST_OUTPUT_LIMIT * 2)).encode("utf-8")
        result = self.run_build(FakeToolchain(hang_on="engine", hang_error=error))
        self.assertFalse(result["ok"])
        self.assertIn("FAIL: primera", result["message"])
        self.assertLess(len(result["message"]), build.SELF_TEST_OUTPUT_LIMIT + 400)

    def test_a_compiler_that_hangs_keeps_the_end_of_what_it_wrote(self):
        result = self.run_build(FakeToolchain(hang_on="g++", hang_error=b"x" * 1000 + b"ultima linea del compilador\n"))
        self.assertFalse(result["ok"])
        self.assertIn("Se agotó el tiempo", result["message"])
        self.assertIn("ultima linea del compilador", result["message"])
        self.assertFalse(paths.engine_path().exists())
        self.assertEqual([p.name for p in paths.cache_dir().iterdir()], [])

    def test_hang_message_follows_language(self):
        os.environ["LC_ALL"] = "en_US.UTF-8"
        result = self.run_build(FakeToolchain(hang_on="engine", hang_error=b"FAIL: x\n"))
        self.assertIn("The engine self-test failed.", result["message"])
        self.assertIn("The command timed out (%d s):" % build.TIMEOUT, result["message"])
        self.assertIn("FAIL: x", result["message"])

    def test_failed_self_test_message_follows_language(self):
        os.environ["LC_ALL"] = "en_US.UTF-8"
        result = self.run_build(FakeToolchain(self_test_output="FAIL\n"))
        self.assertIn("self-test failed", result["message"])

    def test_a_running_build_blocks_a_second_one_without_compiling(self):
        paths.cache_dir().mkdir(parents=True)
        guard = build._lock(paths.cache_dir())
        self.assertIsNotNone(guard)
        try:
            toolchain = FakeToolchain()
            result = self.run_build(toolchain)
        finally:
            os.close(guard)
        self.assertFalse(result["ok"])
        self.assertIn("compilación en curso", result["message"])
        self.assertFalse([call for call in toolchain.calls if call[0] == "/fake/g++"])
        self.assertFalse(paths.engine_path().exists())
        # Liberado el bloqueo, la compilación vuelve a ser posible.
        self.assertTrue(self.run_build(FakeToolchain())["ok"])

    def test_lock_is_exclusive_and_released_on_close(self):
        paths.cache_dir().mkdir(parents=True)
        first = build._lock(paths.cache_dir())
        self.assertIsNone(build._lock(paths.cache_dir()))
        os.close(first)
        second = build._lock(paths.cache_dir())
        self.assertIsNotNone(second)
        os.close(second)

    def test_stamp_is_written_after_the_binary_and_atomically(self):
        order = []
        real_replace = os.replace

        def replace(source, destination):
            order.append(os.path.basename(str(destination)))
            real_replace(source, destination)

        with mock.patch("tlcd.build.os.replace", side_effect=replace):
            self.assertTrue(self.run_build(FakeToolchain())["ok"])
        self.assertEqual(order, ["thermalright-lcd-engine", "engine.json"])
        self.assertTrue(build.status(ROOT)["current"])

    def test_failure_message_follows_language(self):
        os.environ["LC_ALL"] = "en_US.UTF-8"
        result = self.run_build(FakeToolchain(), tools={"g++": None})
        self.assertIn("No C++ compiler", result["message"])


if __name__ == "__main__":
    unittest.main()
