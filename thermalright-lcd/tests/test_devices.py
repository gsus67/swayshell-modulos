import re
import unittest

from tlcd import devices

from .support import ROOT

ROW = re.compile(r'\{"([0-9a-f]{4}:[0-9a-f]{4})",\s*"([^"]+)",\s*0x([0-9a-f]{4}),\s*0x([0-9a-f]{4}),\s*(\d+),\s*(\d+),', re.IGNORECASE)


class DeviceTableTest(unittest.TestCase):
    def test_python_table_matches_header(self):
        header = (ROOT / "src" / "devices.hpp").read_text(encoding="utf-8")
        rows = [(m.group(1), m.group(2), int(m.group(3), 16), int(m.group(4), 16), int(m.group(5)), int(m.group(6)))
                for m in ROW.finditer(header)]
        table = [(d["id"], d["name"], d["vendor"], d["product"], d["width"], d["height"]) for d in devices.DEVICES]
        self.assertTrue(rows)
        self.assertEqual(rows, table)

    def test_engine_takes_the_panel_size_from_the_model_row(self):
        engine = (ROOT / "src" / "engine.cpp").read_text(encoding="utf-8")
        self.assertIn("framePacket(const QByteArray &jpeg, int width, int height)", engine)
        self.assertIn("framePacket(jpeg, model.width, model.height)", engine)
        # El tamaño del panel lo decide el montaje (SUB), no el giro del usuario.
        plan = engine[engine.index("static WirePlan wirePlan"):engine.index("static QImage wireFrame")]
        self.assertIn("const bool turned = sub == model.turnedSub;", plan)
        self.assertIn("turned ? QSize(model.height, model.width) : QSize(model.width, model.height)", plan)
        self.assertNotIn("angle % 180", engine)
        # El paquete no usa el lienzo fijo, y ya no se rechaza un modelo por su resolución.
        packet = engine[engine.index("static QByteArray framePacket"):engine.index("static QRect fitRect")]
        self.assertNotRegex(packet, r"\b[WH]\b")
        self.assertNotIn("solo dibuja pantallas", engine)
        self.assertNotRegex(engine, r"selected->(width|height)\s*!=")

    def test_frame_is_fitted_to_the_panel_never_stretched(self):
        engine = (ROOT / "src" / "engine.cpp").read_text(encoding="utf-8")
        send = engine[engine.index("bool send(const QImage &image, int orientation)"):engine.index("struct AutoRate")]
        self.assertIn("wireFrame(image, model, sub, orientation)", send)
        wire = engine[engine.index("static QImage wireFrame"):engine.index("// When the engine retries")]
        self.assertIn("fitToPanel(rotated, plan.panel)", wire)
        for part in (send, wire):
            self.assertNotIn("IgnoreAspectRatio", part)
            self.assertNotIn(".scaled(", part)
        # La autocomprobación del motor ejercita el encaje con proporciones distintas.
        self_test = engine[engine.index('args.contains("--self-test")'):engine.index('args.contains("--metrics")')]
        for needle in ("fitRect(canvas,QSize(800,480))==QRect(0,90,800,300)", "fitRect(canvas,QSize(320,240))", "fitToPanel(white,QSize(800,480))"):
            self.assertIn(needle, self_test)

    def test_self_test_checks_the_four_turns_on_both_mountings(self):
        engine = (ROOT / "src" / "engine.cpp").read_text(encoding="utf-8")
        self_test = engine[engine.index('args.contains("--self-test")'):engine.index('args.contains("--metrics")')]
        # 4 giros × 2 valores de SUB, con el ángulo esperado escrito a mano (no calculado).
        for needle in ("{true, 0, 90}", "{true, 90, 0}", "{true, 180, 270}", "{true, 270, 180}",
                       "{false, 0, 0}", "{false, 90, 270}", "{false, 180, 180}", "{false, 270, 90}",
                       "wireFrame(layout,*selected,sub,item.turn)", "wire.size()==panel"):
            self.assertIn(needle, self_test)
        # No se da por bueno encajar el lienzo apaisado en el panel vertical (miniatura con barras).
        self.assertNotIn("fitRect(canvas,QSize(H,W))", self_test)

    def test_readme_describes_the_real_behaviour_with_other_resolutions(self):
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertNotIn("Hoy el motor solo dibuja", readme)
        # Ya no se afirma que baste con una fila ni que el fotograma se estire.
        self.assertNotIn("No hay que tocar el motor", readme)
        self.assertNotIn("se escala al tamaño", readme)
        for fragment in ("1280×480", "barras negras", "nunca se deforma", "`turnedSub`", "8:3",
                         "El lienzo **no** depende del modelo", "no está hecho"):
            self.assertIn(fragment, readme)
        # El lienzo y los temas siguen fijos en 1280×480; si eso cambiara, el README debe cambiar.
        self.assertIn("static constexpr int W = 1280, H = 480;", (ROOT / "src" / "engine.cpp").read_text(encoding="utf-8"))
        self.assertIn("reader.size()!=QSize(1280,480)", (ROOT / "src" / "themes.cpp").read_text(encoding="utf-8"))
        self.assertNotIn("siempre la pantalla", readme)

    def test_ids_are_consistent(self):
        for device in devices.DEVICES:
            self.assertEqual(device["id"], f"{device['vendor']:04x}:{device['product']:04x}")
        self.assertEqual(len({d["id"] for d in devices.DEVICES}), len(devices.DEVICES))

    def test_find_is_case_insensitive(self):
        self.assertIsNotNone(devices.find("0416:5302"))
        self.assertIsNotNone(devices.find(" 0416:5302 ".upper()))
        self.assertIsNone(devices.find("dead:beef"))

    def test_udev_rules_come_from_the_table(self):
        text = devices.udev_rules()
        lines = [line for line in text.splitlines() if not line.startswith("#")]
        self.assertEqual(len(lines), len(devices.DEVICES))
        for device, line in zip(devices.DEVICES, lines):
            self.assertIn(f'ATTR{{idVendor}}=="{device["vendor"]:04x}"', line)
            self.assertIn(f'ATTR{{idProduct}}=="{device["product"]:04x}"', line)
            self.assertIn('TAG+="uaccess"', line)
        self.assertNotIn("MODE=", text)
        self.assertNotIn("0666", text)


if __name__ == "__main__":
    unittest.main()
