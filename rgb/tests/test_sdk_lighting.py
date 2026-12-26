# SPDX-License-Identifier: GPL-3.0-or-later
"""Protocolo SDK (decodificación estricta) e iluminación contra un servidor simulado."""

import os
import shutil
import socket
import struct
import tempfile
import unittest

from rgblib import lighting, sdk
from rgblib.common import RgbError
from rgblib.sdk import Client, Controller, Reader, text, word

from .support import FakeOpenRGB, closed_port, encode_controller, make_controller


class ReaderTest(unittest.TestCase):
    def test_strings_need_single_trailing_nul(self):
        self.assertEqual(Reader(text("hola")).string(), "hola")
        for raw in (b"\x00\x00", b"\x03\x00a\x00b",b"\x03\x00a\x00\x00", b"\x02\x00ab"):
            with self.assertRaises(RgbError, msg=raw):
                Reader(raw).string()

    def test_truncated_data_fails(self):
        with self.assertRaises(RgbError):
            Reader(b"\x01\x00").u32()

    def test_invalid_utf8_fails(self):
        with self.assertRaises(RgbError):
            Reader(b"\x03\x00\xff\xfe\x00").string()


class ControllerDecodeTest(unittest.TestCase):
    def test_round_trip_for_every_protocol(self):
        for version in (1, 3, 4, 5, 6):
            controller = make_controller(version=version)
            decoded = Controller.decode(encode_controller(controller, version), version)
            self.assertEqual(decoded.name, controller.name)
            self.assertEqual([m.name for m in decoded.modes], [m.name for m in controller.modes])
            self.assertEqual(decoded.colors, controller.colors)
            self.assertEqual(decoded.serial, "S-1")

    def test_trailing_bytes_are_rejected(self):
        data = encode_controller(make_controller(), 3) + b"\0"
        with self.assertRaises(RgbError):
            Controller.decode(data, 3)

    def test_wrong_length_prefix_is_rejected(self):
        data = bytearray(encode_controller(make_controller(), 3))
        data[0] ^= 1
        with self.assertRaises(RgbError):
            Controller.decode(bytes(data), 3)

    def test_unknown_protocol_is_rejected(self):
        with self.assertRaises(RgbError):
            Controller.decode(encode_controller(make_controller(), 3), 7)

    def test_active_mode_must_exist(self):
        controller = make_controller()
        controller.active = 99
        with self.assertRaises(RgbError):
            Controller.decode(encode_controller(controller, 3), 3)

    def test_static_mode_selection(self):
        self.assertEqual(make_controller().static_mode(), 1)
        self.assertEqual(make_controller(only_direct=True).static_mode(), -1)


class ClientTest(unittest.TestCase):
    def test_only_loopback_is_accepted(self):
        with self.assertRaises(RgbError):
            Client(6742, host="192.0.2.1")

    def test_closed_port_means_server_stopped(self):
        with closed_port() as port:
            with self.assertRaises(RgbError) as raised:
                Client(port, timeout=1.0)
        self.assertEqual(raised.exception.code, "server_stopped")

    def test_missing_unix_socket_means_server_stopped(self):
        with self.assertRaises(RgbError) as raised:
            Client(os.path.join(tempfile.gettempdir(), "no-existe-swayshell-rgb.sock"), timeout=1.0)
        self.assertEqual(raised.exception.code, "server_stopped")

    def test_unix_socket_endpoint(self):
        directory = tempfile.mkdtemp(prefix="rgb-")
        self.addCleanup(shutil.rmtree, directory, True)
        path = os.path.join(directory, "sdk.sock")
        listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.addCleanup(listener.close)
        listener.bind(path)
        listener.listen(1)
        with Client(path, timeout=2.0) as client:
            peer, _ = listener.accept()
            self.addCleanup(peer.close)
            self.assertIsNotNone(client)

    def test_handshake_and_read_for_each_version(self):
        for version in (3, 5, 6):
            with FakeOpenRGB([make_controller(version=version)], version=version) as server:
                with Client(server.port, timeout=3.0) as client:
                    self.assertEqual(client.handshake(), version)
                    controllers = client.read_all()
                    self.assertEqual(len(controllers), 1)
                    self.assertEqual(controllers[0].name, "Teclado de prueba")

    def test_server_newer_than_supported_is_limited(self):
        with FakeOpenRGB([make_controller(version=6)], version=9) as server:
            with Client(server.port, timeout=3.0) as client:
                self.assertEqual(client.handshake(), 6)


class ModeLabelTest(unittest.TestCase):
    """Dos nombres que el saneado vuelve iguales no se confunden (etiquetas únicas)."""

    ZWSP = "\u200b"

    def decoded(self, names):
        """Controlador que pasa por la decodificación real, con los modos renombrados."""
        controller = make_controller()
        extra = controller.modes[2]  # Breathing: color único
        controller.modes = [controller.modes[0], controller.modes[1]]
        for name in names:
            mode = extra.copy()
            mode.name = name
            controller.modes.append(mode)
        return Controller.decode(encode_controller(controller, 3), 3)

    def test_look_alike_names_get_distinct_labels(self):
        decoded = self.decoded(["Sta" + self.ZWSP + "tic", self.ZWSP, self.ZWSP + self.ZWSP])
        labels = [mode.label for mode in decoded.modes]
        self.assertEqual(labels, ["Direct", "Static", "Static (2)", "?", "? (2)"])
        self.assertEqual(len(set(labels)), len(labels))
        listed = [item["name"] for item in lighting.modes(decoded)]
        self.assertEqual(listed, ["Static", "Static (2)", "?", "? (2)"])

    def test_the_genuine_name_keeps_its_label_whatever_the_order(self):
        # El nombre disfrazado va antes que el auténtico y aun así no se lo queda.
        controller = make_controller()
        fake = controller.modes[2].copy()
        fake.name = "Sta" + self.ZWSP + "tic"
        controller.modes = [controller.modes[0], fake, controller.modes[1]]
        decoded = Controller.decode(encode_controller(controller, 3), 3)
        self.assertEqual([mode.label for mode in decoded.modes], ["Direct", "Static (2)", "Static"])

    def test_names_equal_in_their_first_80_characters_stay_distinct(self):
        decoded = self.decoded(["A" * 80 + "x", "A" * 80 + "y", "A" * 80 + "z"])
        labels = [mode.label for mode in decoded.modes[2:]]
        self.assertEqual(labels, ["A" * 80, "A" * 76 + " (2)", "A" * 76 + " (3)"])
        self.assertTrue(all(len(label) <= 80 for label in labels))

    def test_each_label_selects_exactly_its_own_mode(self):
        decoded = self.decoded(["Sta" + self.ZWSP + "tic", self.ZWSP, self.ZWSP + self.ZWSP])
        expected = {"Static": 1, "Static (2)": 2, "?": 3, "? (2)": 4}
        for label, index in expected.items():
            plan = lighting.plan_write(decoded, 3, {"mode": label, "color": "#102030"})
            self.assertEqual(plan.index, index, label)
            # El paquete lleva el modo elegido, no uno que se le parezca.
            self.assertEqual(plan.mode.name, decoded.modes[index].name, label)

    def test_a_look_alike_of_direct_is_not_offered_or_written(self):
        decoded = self.decoded(["Dir" + self.ZWSP + "ect"])
        self.assertEqual([item["name"] for item in lighting.modes(decoded)], ["Static"])
        for wanted in ("Direct", "Direct (2)"):
            with self.assertRaises(RgbError) as raised:
                lighting.plan_write(decoded, 3, {"mode": wanted, "color": "#102030"})
            self.assertEqual(raised.exception.code, "bad_mode", wanted)

    def test_a_disguised_static_is_never_the_static_mode(self):
        # Solo existe el disfrazado: aunque su etiqueta sea «Static», no vale.
        controller = make_controller()
        controller.modes[1].name = "Sta" + self.ZWSP + "tic"
        decoded = Controller.decode(encode_controller(controller, 3), 3)
        self.assertEqual(decoded.modes[1].label, "Static")
        self.assertFalse(decoded.modes[1].genuine)
        self.assertEqual(decoded.static_mode(), -1)
        self.assertFalse(lighting.writable(decoded, 3))
        with self.assertRaises(RgbError) as raised:
            lighting.plan_write(decoded, 3, {"color": "#102030"})
        self.assertEqual(raised.exception.code, "blocked")

    def test_the_genuine_static_wins_whatever_the_order(self):
        # Con el auténtico detrás, el disfrazado delante no se lleva la puerta...
        controller = make_controller()
        fake = controller.modes[1].copy()
        fake.name = "Sta" + self.ZWSP + "tic"
        controller.modes = [controller.modes[0], fake, controller.modes[1], controller.modes[2]]
        decoded = Controller.decode(encode_controller(controller, 3), 3)
        self.assertEqual([mode.label for mode in decoded.modes][:3], ["Direct", "Static (2)", "Static"])
        self.assertEqual(decoded.static_mode(), 2)
        # ...ni al escribir sin modo con Direct activo (no se escribe «Static (2)»).
        decoded.active = 0
        plan = lighting.plan_write(decoded, 3, {"color": "#102030"})
        self.assertEqual(plan.index, 2)
        self.assertEqual(plan.mode.name, "Static")
        # Y con el auténtico delante, igual.
        controller.modes = [controller.modes[0], controller.modes[2], fake]
        decoded = Controller.decode(encode_controller(controller, 3), 3)
        self.assertEqual(decoded.static_mode(), 1)

    def test_only_a_disguised_static_after_direct_blocks_writing(self):
        controller = make_controller()
        fake = controller.modes[1].copy()
        fake.name = "Sta" + self.ZWSP + "tic"
        controller.modes = [controller.modes[0], fake, controller.modes[2]]
        decoded = Controller.decode(encode_controller(controller, 3), 3)
        decoded.active = 0
        for params in ({"color": "#102030"}, {"mode": "Static", "color": "#102030"}):
            with self.assertRaises(RgbError) as raised:
                lighting.plan_write(decoded, 3, params)
            self.assertEqual(raised.exception.code, "blocked")

    def test_labels_survive_a_copy_and_describe_uses_them(self):
        decoded = self.decoded(["Sta" + self.ZWSP + "tic"])
        self.assertEqual(decoded.modes[2].copy().label, "Static (2)")
        self.assertEqual(decoded.modes[2].describe()["name"], "Static (2)")


class LightingPlanTest(unittest.TestCase):
    def test_static_color_and_native_brightness(self):
        controller = make_controller()
        plan = lighting.plan_write(controller, 3, {"mode": "Static", "color": "#ff0000", "brightness": 50})
        self.assertEqual(plan.index, 1)
        self.assertEqual(plan.color, "#ff0000")
        self.assertEqual(plan.mode.brightness, 50)
        commands = [command for command, _ in lighting.commands(plan)]
        self.assertEqual(commands, [sdk.CMD_UPDATE_MODE, sdk.CMD_UPDATE_LEDS])
        self.assertNotIn(1152, commands)  # nunca guardar en el aparato

    def test_direct_is_never_written(self):
        controller = make_controller()
        with self.assertRaises(RgbError) as raised:
            lighting.plan_write(controller, 3, {"mode": "Direct", "color": "#ff0000"})
        self.assertEqual(raised.exception.code, "bad_mode")
        self.assertNotIn("Direct", [mode["name"] for mode in lighting.modes(controller)])

    def test_active_direct_is_replaced_by_static(self):
        plan = lighting.plan_write(make_controller(), 3, {"color": "#00ff00"})
        self.assertEqual(plan.mode.name, "Static")

    def test_blocked_without_static_or_with_old_protocol(self):
        for controller, protocol in ((make_controller(only_direct=True), 3), (make_controller(), 2)):
            with self.assertRaises(RgbError) as raised:
                lighting.plan_write(controller, protocol, {"color": "#ffffff"})
            self.assertEqual(raised.exception.code, "blocked")

    def test_bad_requests(self):
        controller = make_controller()
        cases = (
            {"nombre": 1},
            {"color": "rojo"},
            {"color": "#12345"},
            {"color": "#gggggg"},
            {"brightness": True, "color": "#ffffff"},
            {"brightness": 101, "color": "#ffffff"},
            {"brightness": -1, "color": "#ffffff"},
            {"mode": 5},
            {"mode": "Inexistente"},
        )
        for params in cases:
            with self.assertRaises(RgbError, msg=params) as raised:
                lighting.plan_write(controller, 3, params)
            self.assertIn(raised.exception.code, ("bad_request", "bad_mode"))

    def test_unsupported_parameters(self):
        controller = make_controller()
        for params in (
            {"mode": "Rainbow", "color": "#ffffff"},
            {"mode": "Static", "speed": 10},
            {"mode": "Static", "random": True},
            {"mode": "Rainbow", "brightness": 10},
        ):
            with self.assertRaises(RgbError, msg=params) as raised:
                lighting.plan_write(controller, 3, params)
            self.assertEqual(raised.exception.code, "unsupported_parameter")

    def test_speed_and_random_on_breathing(self):
        plan = lighting.plan_write(
            make_controller(), 3, {"mode": "Breathing", "color": "#0000ff", "speed": 100, "random": False}
        )
        self.assertEqual(plan.mode.speed, 5)
        self.assertEqual(plan.mode.color_mode, 2)
        self.assertEqual(plan.mode.colors, [0xFF0000])
        random = lighting.plan_write(make_controller(), 3, {"mode": "Breathing", "random": True})
        self.assertEqual(random.mode.color_mode, 3)
        self.assertEqual(random.color, "")

    def test_mode_with_speed_chosen_from_a_mode_without_speed(self):
        # El modo activo («Direct») no tiene velocidad: no puede romper el plan
        # ni dejar la velocidad a None.
        controller = make_controller()
        self.assertIsNone(lighting.read(controller)["speed"])
        rainbow = lighting.plan_write(controller, 3, {"mode": "Rainbow"})
        self.assertEqual(rainbow.mode.speed, 5)
        breathing = lighting.plan_write(make_controller(), 3, {"mode": "Breathing", "color": "#ff0000"})
        self.assertEqual(breathing.mode.speed, 3)

    def test_emulated_brightness_scales_color(self):
        controller = make_controller()
        controller.modes[1].flags &= ~sdk.FLAG_BRIGHTNESS
        plan = lighting.plan_write(controller, 3, {"mode": "Static", "color": "#ffffff", "brightness": 50})
        self.assertEqual(plan.color, "#808080")
        with self.assertRaises(RgbError) as raised:
            lighting.plan_write(controller, 3, {"mode": "Static", "brightness": 50})
        self.assertEqual(raised.exception.code, "color_required")

    def test_percent_helpers(self):
        self.assertEqual(lighting.mode_range(0, 1, 5), 1)
        self.assertEqual(lighting.mode_range(100, 1, 5), 5)
        self.assertEqual(lighting.mode_percent(3, 1, 5), 50)
        self.assertEqual(lighting.mode_percent(9, 4, 4), 100)
        self.assertEqual(lighting.hex_color(0x0000FF), "#ff0000")

    def test_read_reports_state(self):
        controller = make_controller()
        controller.active = 1
        controller.colors = [0x00FF00] * 3
        state = lighting.read(controller)
        self.assertEqual(state["mode"], "Static")
        self.assertEqual(state["color"], "#00ff00")
        self.assertEqual(state["brightness"], 100)
        self.assertFalse(state["brightness_emulated"])
        controller.colors = [1, 2, 3]
        self.assertIsNone(lighting.read(controller))


class WriteThroughServerTest(unittest.TestCase):
    def write(self, version, **flags):
        controller = make_controller(version=version)
        with FakeOpenRGB([controller], version=version) as server:
            for key, value in flags.items():
                setattr(server, key, value)
            with Client(server.port, timeout=3.0) as client:
                client.handshake()
                current = client.read_controller(0)
                plan = lighting.plan_write(current, client.version, {"mode": "Static", "color": "#102030"})
                expected = []
                for command, payload in lighting.commands(plan):
                    client.send(0, command, payload)
                    expected.append((0, command))
                acked = client.collect_acks(expected)
                after = client.read_controller(0)
            return controller, acked, lighting.verify(plan, after)

    def test_write_is_applied_and_verified(self):
        for version in (3, 5, 6):
            controller, acked, verified = self.write(version)
            self.assertTrue(acked)
            self.assertTrue(verified, version)
            self.assertEqual(controller.active, 1)
            self.assertEqual(controller.colors, [0x302010] * 3)

    def test_failed_ack_is_reported(self):
        _, acked, _ = self.write(6, fail_acks=True)
        self.assertFalse(acked)

    def test_ignored_write_fails_verification(self):
        controller, _, verified = self.write(3, ignore_writes=True)
        self.assertFalse(verified)
        self.assertEqual(controller.active, 0)

    def test_list_changed_interrupts_requests(self):
        with FakeOpenRGB([make_controller()]) as server:
            server.list_changed = True
            with Client(server.port, timeout=3.0) as client:
                client.handshake()
                with self.assertRaises(RgbError) as raised:
                    client.request(0, sdk.CMD_REQUEST_COUNT, b"", 0, sdk.CMD_REQUEST_COUNT)
                self.assertEqual(raised.exception.code, "list_changed")

    def test_ack_payload_must_have_eight_bytes(self):
        with FakeOpenRGB([make_controller()]) as server:
            with Client(server.port, timeout=3.0) as client:
                client._absorb(0, sdk.CMD_ACK, b"\0")
                client._absorb(0, sdk.CMD_ACK, struct.pack("<II", 1101, 0))
                self.assertEqual(client.acks, [(0, 1101, 0)])
        self.assertEqual(word(1), b"\x01\x00\x00\x00")


if __name__ == "__main__":
    unittest.main()
