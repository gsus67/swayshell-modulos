# SPDX-License-Identifier: GPL-3.0-or-later
"""Descubrimiento USB, exclusiones y archivo de dispositivos habilitados."""

import errno
import hashlib
import hmac
import json
import os
import stat
import threading
import time
import unittest
from unittest import mock

from rgblib import common, usb
from rgblib.common import RgbError

from .support import RULES, IsolatedCase, add_usb, call_with_deadline


class RulesTest(unittest.TestCase):
    def test_parse_rules_reads_uaccess_entries(self):
        table = usb.parse_rules(RULES)
        self.assertEqual(table[("1234", "abcd")], "Teclado de prueba")
        self.assertIn(("0416", "5302"), table)

    def test_rules_without_uaccess_are_ignored(self):
        text = '# X\nATTRS{idVendor}=="1111", ATTRS{idProduct}=="2222", MODE="0666"\n'
        self.assertEqual(usb.parse_rules(text), {})

    def test_metadata_exclusion(self):
        self.assertTrue(usb.excluded_metadata("USBDISPLAY"))
        self.assertTrue(usb.excluded_metadata("x", "Trofeo LCD"))
        self.assertTrue(usb.excluded_metadata("HID 0416:5302"))
        self.assertFalse(usb.excluded_metadata("Teclado", "Prueba"))


class ScanTest(IsolatedCase):
    def setUp(self):
        super().setUp()
        self.sys_root = os.path.join(self.root, "sys")
        self.rules = usb.parse_rules(RULES)

    def scan(self):
        return usb.scan(self.sys_root, "/dev", self.rules)

    def test_lists_known_device_without_exposing_serial(self):
        add_usb(self.sys_root, "hidraw3", "1234", "abcd", "SERIE-SECRETA")
        found = self.scan()
        self.assertEqual(len(found), 1)
        item = found[0]
        self.assertEqual(item["nodes"], ["/dev/hidraw3"])
        self.assertTrue(item["unique"])
        self.assertRegex(item["id"], r"[0-9a-f]{16}")
        self.assertNotIn("SERIE", item["id"])
        self.assertEqual(item["id"], common.device_id(item["identity"]))

    def test_identity_never_contains_the_serial(self):
        add_usb(self.sys_root, "hidraw3", "1234", "abcd", "SERIE-SECRETA")
        item = self.scan()[0]
        self.assertNotIn("SERIE", item["identity"])
        self.assertRegex(item["identity"], common.IDENTITY_RE.pattern)
        self.assertEqual(item["identity"], common.usb_identity("1234", "abcd", "SERIE-SECRETA"))

    def test_identity_without_serial_stays_valid(self):
        self.assertEqual(common.usb_identity("1234", "beef", None), "usb:1234:beef:")
        self.assertRegex(common.usb_identity("1234", "beef", None), common.IDENTITY_RE.pattern)

    def test_lcd_and_corsair_are_never_listed(self):
        add_usb(self.sys_root, "hidraw1", "0416", "5302", "A", bus="1-2")
        add_usb(self.sys_root, "hidraw2", "1b1c", "2b0d", "B", bus="1-3")
        add_usb(self.sys_root, "hidraw3", "1234", "abcd", "C", bus="1-4")
        found = self.scan()
        self.assertEqual([item["vendor"] + item["product"] for item in found], ["1234abcd"])
        self.assertTrue(usb.corsair_present(self.sys_root))

    def test_other_corsair_products_are_not_the_keyboard(self):
        add_usb(self.sys_root, "hidraw2", "1b1c", "1b2e", "B", bus="1-3")
        self.assertFalse(usb.corsair_present(self.sys_root))

    def test_other_vendor_with_the_same_product_is_not_the_keyboard(self):
        add_usb(self.sys_root, "hidraw2", "1234", "2b0d", "B", bus="1-3")
        self.assertFalse(usb.corsair_present(self.sys_root))

    def test_unknown_devices_are_ignored(self):
        add_usb(self.sys_root, "hidraw4", "9999", "9999", "Z")
        self.assertEqual(self.scan(), [])
        self.assertFalse(usb.corsair_present(self.sys_root))

    def test_two_devices_with_same_identity_are_not_unique(self):
        add_usb(self.sys_root, "hidraw5", "1234", "beef", None, bus="1-5")
        add_usb(self.sys_root, "hidraw6", "1234", "beef", None, bus="1-6")
        found = self.scan()
        self.assertEqual(len(found), 1)
        self.assertFalse(found[0]["unique"])

    def test_two_nodes_of_the_same_device_stay_unique(self):
        add_usb(self.sys_root, "hidraw7", "1234", "abcd", "K", bus="1-7", interface="0")
        add_usb(self.sys_root, "hidraw8", "1234", "abcd", "K", bus="1-7", interface="1")
        found = self.scan()
        self.assertEqual(len(found), 1)
        self.assertTrue(found[0]["unique"])
        self.assertEqual(found[0]["nodes"], ["/dev/hidraw7", "/dev/hidraw8"])

    def test_invalid_node_names_and_missing_sysfs_are_ignored(self):
        self.assertEqual(self.scan(), [])
        os.makedirs(os.path.join(self.sys_root, "class", "hidraw", "evil..0", "device"))
        self.assertEqual(self.scan(), [])


class CorsairRuleTest(IsolatedCase):
    def write(self, text, name="rule.rules"):
        path = os.path.join(self.root, name)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(text)
        return path

    def test_exact_rule_line_counts(self):
        path = self.write("# comentario\n" + usb.CORSAIR_RULE_LINE + "\n")
        self.assertTrue(usb.corsair_rule_installed(path))

    def test_file_name_alone_is_not_enough(self):
        wide = 'SUBSYSTEM=="hidraw", ATTRS{idVendor}=="1b1c", TAG+="uaccess"\n'
        other = 'SUBSYSTEM=="hidraw", ATTRS{idVendor}=="1b1c", ATTRS{idProduct}=="1b2e", TAG+="uaccess"\n'
        for text in ("", "# vacío\n", wide, other):
            self.assertFalse(usb.corsair_rule_installed(self.write(text)), text)

    def test_missing_symlink_and_directory_are_not_installed(self):
        self.assertFalse(usb.corsair_rule_installed(os.path.join(self.root, "no-existe")))
        real = self.write(usb.CORSAIR_RULE_LINE + "\n", "real.rules")
        link = os.path.join(self.root, "enlace.rules")
        os.symlink(real, link)
        self.assertFalse(usb.corsair_rule_installed(link))
        self.assertFalse(usb.corsair_rule_installed(self.root))

    def test_rule_line_targets_only_the_exact_device(self):
        self.assertIn('ATTRS{idVendor}=="1b1c"', usb.CORSAIR_RULE_LINE)
        self.assertIn('ATTRS{idProduct}=="2b0d"', usb.CORSAIR_RULE_LINE)


class IdentityKeyTest(IsolatedCase):
    def key_path(self):
        return os.path.join(common.config_dir(), common.KEY_NAME)

    def test_key_is_random_private_and_stable(self):
        key = common.identity_key()
        self.assertEqual(len(key), common.KEY_BYTES)
        self.assertEqual(stat.S_IMODE(os.stat(self.key_path()).st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(os.stat(common.config_dir()).st_mode), 0o700)
        self.assertEqual(common.identity_key(), key)

    def test_each_user_gets_a_different_key_and_identity(self):
        first = common.identity_key()
        first_identity = common.usb_identity("1234", "abcd", "SERIE")
        os.environ["XDG_CONFIG_HOME"] = os.path.join(self.home, "otro")
        self.assertNotEqual(common.identity_key(), first)
        self.assertNotEqual(common.usb_identity("1234", "abcd", "SERIE"), first_identity)

    def test_identity_is_a_keyed_hmac_not_a_plain_hash(self):
        serial = "SERIE-SECRETA"
        identity = common.usb_identity("1234", "abcd", serial)
        digest = identity.rsplit(":", 1)[1]
        plain = hashlib.sha256(serial.encode("utf-8")).hexdigest()
        self.assertNotEqual(digest, plain)
        expected = hmac.new(common.identity_key(), serial.encode("utf-8"), hashlib.sha256).hexdigest()
        self.assertEqual(digest, expected)
        # Con la clave pública conocida no se reproduce la huella: hace falta la del usuario.
        self.assertNotEqual(common.usb_identity("1234", "abcd", serial, key=b"\0" * 32), identity)

    def test_identity_without_serial_needs_no_key(self):
        self.assertEqual(common.usb_identity("1234", "beef", ""), "usb:1234:beef:")
        self.assertFalse(os.path.exists(self.key_path()))

    def test_corrupt_key_is_replaced(self):
        os.makedirs(common.config_dir(), mode=0o700)
        fd = os.open(self.key_path(), os.O_WRONLY | os.O_CREAT, 0o600)
        with os.fdopen(fd, "wb") as handle:
            handle.write(b"corta")
        key = common.identity_key()
        self.assertEqual(len(key), common.KEY_BYTES)
        self.assertEqual(common.identity_key(), key)

    def test_unsafe_key_files_are_rejected(self):
        os.makedirs(common.config_dir(), mode=0o700)
        target = os.path.join(self.root, "otra.key")
        with open(target, "wb") as handle:
            handle.write(b"k" * common.KEY_BYTES)
        os.chmod(target, 0o600)
        os.symlink(target, self.key_path())
        with self.assertRaises(RgbError):
            common.identity_key()
        os.unlink(self.key_path())
        with open(self.key_path(), "wb") as handle:
            handle.write(b"k" * common.KEY_BYTES)
        os.chmod(self.key_path(), 0o644)
        with self.assertRaises(RgbError) as raised:
            common.identity_key()
        self.assertEqual(raised.exception.code, "unsafe_file")

    def test_key_creation_does_not_need_hard_links(self):
        # Sistemas de archivos sin enlaces duros (os.link falla con EPERM/ENOTSUP).
        for code in (errno.EPERM, errno.ENOTSUP):
            with mock.patch.object(os, "link", side_effect=OSError(code, "sin enlaces duros")) as link:
                key = common.identity_key()
                self.assertEqual(len(key), common.KEY_BYTES)
                self.assertEqual(common.identity_key(), key)
                self.assertEqual(stat.S_IMODE(os.stat(self.key_path()).st_mode), 0o600)
                link.assert_not_called()
            os.unlink(self.key_path())

    def test_no_temporary_files_are_left_behind(self):
        common.identity_key()
        names = sorted(os.listdir(common.config_dir()))
        self.assertEqual(names, sorted([common.KEY_NAME, common.KEY_LOCK_NAME]))

    def corrupt_key(self):
        directory = common.secure_directory(common.config_dir())
        fd = os.open(self.key_path(), os.O_WRONLY | os.O_CREAT, 0o600)
        with os.fdopen(fd, "wb") as handle:
            handle.write(b"corta")
        return directory

    def test_key_saved_meanwhile_is_not_replaced_by_a_waiting_process(self):
        directory = self.corrupt_key()
        lock = common._key_lock(directory)  # otro proceso crea la clave ahora
        released = []

        def release():
            if not released:
                released.append(True)
                os.close(lock)

        self.addCleanup(release)
        original = common._read_key
        results = []
        with mock.patch.object(common, "_read_key", wraps=original) as spy:
            thread = threading.Thread(target=lambda: results.append(common.identity_key()), daemon=True)
            thread.start()
            deadline = time.monotonic() + 10
            while spy.call_count < 1 and time.monotonic() < deadline:  # ya vio la clave corrupta
                time.sleep(0.01)
            self.assertGreaterEqual(spy.call_count, 1)
            time.sleep(0.1)
            self.assertTrue(thread.is_alive())  # espera al cerrojo
            saved = b"K" * common.KEY_BYTES
            common._store_key(directory, self.key_path(), saved)
            release()
            thread.join(10)
        self.assertFalse(thread.is_alive())
        self.assertEqual(results, [saved])
        self.assertEqual(common.identity_key(), saved)

    def test_concurrent_processes_agree_on_one_key(self):
        self.corrupt_key()
        count = 8
        barrier = threading.Barrier(count)
        results = []
        errors = []

        def worker():
            try:
                barrier.wait(10)
                results.append(common.identity_key())
            except BaseException as error:  # noqa: BLE001 - se comprueba abajo
                errors.append(error)

        threads = [threading.Thread(target=worker, daemon=True) for _ in range(count)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(20)
        self.assertEqual(errors, [])
        self.assertEqual(len(results), count)
        self.assertEqual(len(set(results)), 1)
        self.assertEqual(common.identity_key(), results[0])

    def test_lock_held_too_long_is_a_clear_error(self):
        directory = common.secure_directory(common.config_dir())
        lock = common._key_lock(directory)
        self.addCleanup(os.close, lock)
        with mock.patch.object(common, "LOCK_SECONDS", 0.2):
            with self.assertRaises(RgbError) as raised:
                common.identity_key()
        self.assertEqual(raised.exception.code, "key_busy")
        self.assertFalse(os.path.exists(self.key_path()))

    def test_unsafe_lock_file_is_rejected(self):
        directory = common.secure_directory(common.config_dir())
        target = os.path.join(self.root, "otro.lock")
        with open(target, "wb"):
            pass
        os.symlink(target, os.path.join(directory, common.KEY_LOCK_NAME))
        with self.assertRaises(RgbError) as raised:
            common.identity_key()
        self.assertEqual(raised.exception.code, "unsafe_file")

    def test_scan_creates_the_key_only_when_a_serial_exists(self):
        sys_root = os.path.join(self.root, "sys")
        add_usb(sys_root, "hidraw5", "1234", "beef", None, bus="1-5")
        usb.scan(sys_root, "/dev", usb.parse_rules(RULES))
        self.assertFalse(os.path.exists(self.key_path()))
        add_usb(sys_root, "hidraw3", "1234", "abcd", "K1", bus="1-3")
        found = usb.scan(sys_root, "/dev", usb.parse_rules(RULES))
        self.assertTrue(os.path.exists(self.key_path()))
        self.assertIn(common.usb_identity("1234", "abcd", "K1"), [item["identity"] for item in found])


class FifoTest(IsolatedCase):
    """Una FIFO en lugar de un archivo no debe bloquear nunca la lectura."""

    def make_fifo(self, path):
        common.secure_directory(os.path.dirname(path))
        os.mkfifo(path, 0o600)

    def assert_rejected(self, path, function):
        finished, _, error = call_with_deadline(self, function, fifo=path)
        self.assertTrue(finished, "la lectura se quedó bloqueada en una FIFO")
        self.assertIsInstance(error, RgbError)
        self.assertEqual(error.code, "unsafe_file")

    def test_fifo_as_devices_file(self):
        path = common.devices_file()
        self.make_fifo(path)
        self.assert_rejected(path, common.enabled_identities)
        self.assert_rejected(path, lambda: common.save_enabled(set(), []))

    def test_fifo_as_json_file(self):
        path = os.path.join(self.root, "datos.json")
        os.mkfifo(path, 0o600)
        self.assert_rejected(path, lambda: common.read_json(path))

    def test_fifo_as_identity_key(self):
        path = os.path.join(common.config_dir(), common.KEY_NAME)
        self.make_fifo(path)
        self.assert_rejected(path, common.identity_key)

    def test_fifo_as_key_lock(self):
        path = os.path.join(common.config_dir(), common.KEY_LOCK_NAME)
        self.make_fifo(path)
        self.assert_rejected(path, common.identity_key)

    def test_fifo_in_the_key_slot_does_not_hang_the_scan(self):
        sys_root = os.path.join(self.root, "sys")
        add_usb(sys_root, "hidraw3", "1234", "abcd", "K1", bus="1-3")
        path = os.path.join(common.config_dir(), common.KEY_NAME)
        self.make_fifo(path)
        self.assert_rejected(path, lambda: usb.scan(sys_root, "/dev", usb.parse_rules(RULES)))


class DevicesFileTest(IsolatedCase):
    def setUp(self):
        super().setUp()
        self.IDENTITY = common.usb_identity("1234", "abcd", "S1")

    def test_missing_file_means_nothing_enabled(self):
        self.assertEqual(common.enabled_identities(), set())

    def test_save_and_load_round_trip_with_private_mode(self):
        common.save_enabled({self.IDENTITY}, [self.IDENTITY, "usb:1234:beef:"])
        self.assertEqual(common.enabled_identities(), {self.IDENTITY})
        path = common.devices_file()
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(os.stat(os.path.dirname(path)).st_mode), 0o700)

    def test_disabling_keeps_other_known_entries(self):
        common.save_enabled({self.IDENTITY}, [self.IDENTITY])
        common.save_enabled(set(), ["usb:1234:beef:"])
        self.assertEqual(common.enabled_identities(), {self.IDENTITY})

    def write(self, content):
        os.makedirs(os.path.dirname(common.devices_file()), mode=0o700, exist_ok=True)
        with open(common.devices_file(), "w", encoding="utf-8") as handle:
            handle.write(content)

    def test_strict_schema(self):
        bad = (
            "[]",
            "{}",
            '{"v":2,"enabled":{}}',
            '{"v":true,"enabled":{}}',
            '{"v":1,"enabled":{},"extra":1}',
            '{"v":1,"enabled":{"nope":true}}',
            '{"v":1,"enabled":{"usb:1234:abcd:S1":true}}',  # serie en claro
            '{"v":1,"enabled":{"usb:1234:abcd:%s":"yes"}}' % ("a" * 64),
            '{"v":1,"v":1,"enabled":{}}',
            "{not json",
        )
        for content in bad:
            self.write(content)
            with self.assertRaises(RgbError, msg=content):
                common.enabled_identities()

    def test_current_format_is_accepted(self):
        self.write('{"v":1,"enabled":{"%s":true,"usb:1234:beef:":false}}' % self.IDENTITY)
        self.assertEqual(common.enabled_identities(), {self.IDENTITY})

    def test_saved_file_has_no_clear_serial(self):
        common.save_enabled({self.IDENTITY}, [self.IDENTITY])
        with open(common.devices_file(), encoding="utf-8") as handle:
            text = handle.read()
        self.assertEqual(json.loads(text), {"v": 1, "enabled": {self.IDENTITY: True}})
        self.assertNotIn("S1", text.replace(self.IDENTITY, ""))

    def test_lost_key_disables_devices_instead_of_matching_others(self):
        common.save_enabled({self.IDENTITY}, [self.IDENTITY])
        os.unlink(os.path.join(common.config_dir(), common.KEY_NAME))
        new_identity = common.usb_identity("1234", "abcd", "S1")
        self.assertNotEqual(new_identity, self.IDENTITY)
        self.assertNotIn(new_identity, common.enabled_identities())

    def test_invalid_file_is_replaced_on_save(self):
        self.write("{not json")
        common.save_enabled({self.IDENTITY}, [self.IDENTITY])
        self.assertEqual(common.enabled_identities(), {self.IDENTITY})

    def test_symlinked_file_is_rejected(self):
        self.write("{}")
        os.unlink(common.devices_file())
        target = os.path.join(self.root, "target.json")
        with open(target, "w", encoding="utf-8") as handle:
            json.dump({"v": 1, "enabled": {}}, handle)
        os.symlink(target, common.devices_file())
        with self.assertRaises(RgbError):
            common.enabled_identities()

    def test_oversized_file_is_rejected(self):
        self.write(" " * (common.MAX_JSON_BYTES + 1))
        with self.assertRaises(RgbError):
            common.enabled_identities()

    def test_paths_need_absolute_home(self):
        os.environ["HOME"] = "relativo"
        os.environ.pop("XDG_CONFIG_HOME")
        with self.assertRaises(RgbError):
            common.config_dir()

    def test_runtime_dir_required(self):
        os.environ.pop("XDG_RUNTIME_DIR")
        with self.assertRaises(RgbError):
            common.runtime_dir()

    def test_clean_name_removes_control_and_markup(self):
        self.assertEqual(common.clean_name("Tec\x00lado <b>X</b>\n"), "Teclado bX/b")

    def test_display_text_removes_invisible_characters_and_keeps_letters(self):
        self.assertEqual(common.display_text("Tec\x00l\u202eado\u200b\n\u2028 "), "Teclado")
        self.assertEqual(common.display_text("Teclado ñ é ™"), "Teclado ñ é ™")
        self.assertEqual(common.display_text("\ud800x\ue000y\u0378"), "xy")  # sustituto, uso privado, sin asignar
        self.assertEqual(common.display_text("<b>X</b> & Y"), "<b>X</b> & Y")  # el marcado lo neutraliza la interfaz
        self.assertEqual(common.display_text("\u200b\n"), "")
        self.assertEqual(common.display_text(None), "")
        self.assertEqual(common.display_text("x" * 200), "x" * 80)
        self.assertEqual(common.display_text("a" * 79 + " b"), "a" * 79)  # sin espacio final tras cortar


if __name__ == "__main__":
    unittest.main()
