import json
import os
import socket
import threading
import unittest

from tlcd import client, paths

from .support import TempHome


class FakeEngine:
    """Servidor de socket local que responde una línea JSON por conexión."""

    def __init__(self, path, reply):
        self.path = path
        self.reply = reply
        self.requests = []
        self.server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.server.bind(str(path))
        self.server.listen(1)
        self.thread = threading.Thread(target=self.serve, daemon=True)
        self.thread.start()

    def serve(self):
        try:
            connection, _ = self.server.accept()
        except OSError:
            return
        with connection:
            data = b""
            while b"\n" not in data:
                chunk = connection.recv(4096)
                if not chunk:
                    break
                data += chunk
            self.requests.append(json.loads(data.decode("utf-8")))
            try:
                if self.reply is not None:
                    connection.sendall(self.reply)
            except OSError:
                pass  # el cliente cortó a propósito (respuesta demasiado grande)

    def close(self):
        self.server.close()
        self.thread.join(2)


class ClientTest(TempHome):
    def engine(self, reply):
        fake = FakeEngine(paths.socket_path(), reply)
        self.addCleanup(fake.close)
        return fake

    def test_round_trip_uses_runtime_socket(self):
        fake = self.engine(b'{"ok": true, "brightness": 40}\n')
        result = client.request("brightness", [40])
        self.assertEqual(result, {"ok": True, "brightness": 40})
        self.assertEqual(fake.requests, [{"command": "brightness", "args": ["40"], "lang": "es"}])
        self.assertEqual(str(paths.socket_path()), os.path.join(os.environ["XDG_RUNTIME_DIR"], "thermalright-lcd.sock"))

    def test_request_carries_the_language_of_the_panel(self):
        os.environ["LC_ALL"] = "en_US.UTF-8"
        fake = self.engine(b'{"ok": true}\n')
        client.request("status")
        self.assertEqual(fake.requests[0]["lang"], "en")

    def test_client_recovers_after_the_engine_restarts(self):
        first = self.engine(b'{"ok": true, "n": 1}\n')
        self.assertEqual(client.request("status")["n"], 1)
        first.close()
        # Con el motor parado la petición falla con una explicación, sin colgarse.
        self.assertFalse(client.request("status", timeout=0.5)["ok"])
        # Un socket viejo sin nadie escuchando no impide el siguiente arranque.
        os.unlink(paths.socket_path())
        second = self.engine(b'{"ok": true, "n": 2}\n')
        self.assertEqual(client.request("status")["n"], 2)
        self.assertEqual(len(second.requests), 1)

    def test_reconnect_is_an_ordinary_request(self):
        fake = self.engine(b'{"ok": true}\n')
        self.assertTrue(client.request("reconnect")["ok"])
        self.assertEqual(fake.requests[0]["command"], "reconnect")
        self.assertEqual(fake.requests[0]["args"], [])

    def test_arguments_are_sent_as_text_and_never_as_nested_data(self):
        fake = self.engine(b'{"ok": true}\n')
        client.request("palette", ['{"a": 1}', 2, None])
        self.assertEqual(fake.requests[0]["args"], ['{"a": 1}', "2", "None"])

    def test_engine_error_reply_is_returned_unchanged(self):
        self.engine(b'{"ok": false, "message": "Acci\xc3\xb3n o valor no v\xc3\xa1lido"}\n')
        self.assertEqual(client.request("brightness", ["101"]),
                         {"ok": False, "message": "Acción o valor no válido"})

    def test_stopped_engine_explains_how_to_start(self):
        result = client.request("status")
        self.assertFalse(result["ok"])
        self.assertIn("systemctl --user start swayshell-thermalright-lcd", result["message"])

    def test_stopped_engine_message_in_english(self):
        os.environ["LC_ALL"] = "en_US.UTF-8"
        result = client.request("status")
        self.assertIn("The engine is stopped", result["message"])

    def test_connection_closed_without_answer(self):
        self.engine(None)
        result = client.request("status")
        self.assertFalse(result["ok"])
        self.assertIn("cerró la conexión", result["message"])

    def test_invalid_json_is_reported(self):
        self.engine(b"esto no es json\n")
        self.assertFalse(client.request("status")["ok"])

    def test_non_object_json_is_rejected(self):
        self.engine(b"[1, 2]\n")
        self.assertFalse(client.request("status")["ok"])

    def test_oversized_answer_is_refused(self):
        self.engine(b"x" * (client.LIMIT + 70000))
        result = client.request("status")
        self.assertFalse(result["ok"])

    def test_timeout_does_not_hang(self):
        path = paths.socket_path()
        server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        server.bind(str(path))
        server.listen(1)
        self.addCleanup(server.close)
        result = client.request("status", timeout=0.2)
        self.assertFalse(result["ok"])
        self.assertIn("no respondió", result["message"])


if __name__ == "__main__":
    unittest.main()
