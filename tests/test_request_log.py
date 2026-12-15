"""The request log never crashes a request and never holds its content.

http.server answers a request line it cannot parse (400, 414) before it sets
self.path, and an over-long header line (431) before it sets self.headers.
log_request read both, so such a request ended in an AttributeError traceback
in the error log and the client got no answer (two in the serving host's log,
last 2026-12-05). Requests go over a raw socket, because http.client only
writes correct ones.
Run: python3 -m unittest tests.test_request_log
"""

import io
import re
import socket
import sys
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

try:
    import server  # noqa: E402
except Exception as e:  # pragma: no cover
    server = None
    IMPORT_ERROR = e

SECRET = "never-log-me"


class RecordingServer(ThreadingHTTPServer):
    """Keeps a handler exception instead of printing its traceback."""

    def __init__(self, *args):
        self.errors = []
        super().__init__(*args)

    def handle_error(self, request, client_address):
        self.errors.append(repr(sys.exc_info()[1]))


@unittest.skipIf(server is None, "server.py could not be imported here")
class RequestLogTests(unittest.TestCase):
    def setUp(self):
        self.httpd = RecordingServer(("127.0.0.1", 0), server.Handler)
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def _send(self, raw):
        """(first line of the answer, the log lines) for one raw request."""
        out = io.StringIO()
        with mock.patch.object(sys, "stdout", out):
            with socket.create_connection(self.httpd.server_address, timeout=10) as s:
                s.sendall(raw)
                s.shutdown(socket.SHUT_WR)
                answer = b""
                while chunk := s.recv(65536):
                    answer += chunk
        self.assertNotIn(SECRET, out.getvalue())
        return (answer.split(b"\r\n", 1)[0].decode("latin-1"),
                [line for line in out.getvalue().splitlines() if line.startswith("[req]")])

    def test_a_request_line_that_does_not_parse_is_answered_and_logged(self):
        cases = {
            "one word": b"never-log-me\r\n\r\n",
            "bad version": b"GET /add?url=never-log-me HTTP/x.y\r\n\r\n",
            "four words": b"GET /never-log-me a HTTP/1.1 b\r\n\r\n",
            "a TLS hello on the plain port": b"\x16\x03\x01\x02\x00\x01\x00\r\n\r\n",
        }
        for name, raw in cases.items():
            with self.subTest(case=name):
                self.httpd.errors.clear()
                status, log = self._send(raw)
                self.assertEqual(self.httpd.errors, [])
                self.assertIn(" 400 ", status + " ")
                self.assertEqual(log, ["[req] - - 400 client=-"])

    def test_a_header_line_that_is_too_long_is_answered_and_logged(self):
        status, log = self._send(b"GET /add?url=never-log-me HTTP/1.1\r\nX-Long: "
                                 + b"a" * 65530 + b"\r\n")
        self.assertEqual(self.httpd.errors, [])
        self.assertIn(" 431 ", status + " ")
        self.assertEqual(log, ["[req] GET /add 431 client=-"])

    def test_a_request_line_that_is_too_long_is_answered_and_logged(self):
        status, log = self._send((b"GET /never-log-me" + b"a" * 65537)[:65537])
        self.assertEqual(self.httpd.errors, [])
        self.assertIn(" 414 ", status + " ")
        self.assertEqual(log, ["[req] - - 414 client=-"])

    def test_a_word_that_is_not_a_method_is_not_logged(self):
        for raw in (b"never-log-me /view HTTP/1.1\r\n\r\n",
                    b"\x1b[31mGET /view HTTP/1.1\r\n\r\n"):
            with self.subTest(raw=raw):
                status, log = self._send(raw)
                self.assertEqual(self.httpd.errors, [])
                self.assertIn(" 501 ", status + " ")
                self.assertEqual(log, ["[req] - /view 501 client=-"])

    def test_a_target_the_server_does_not_serve_is_not_logged(self):
        for raw, line in (
                (b"GET http://u:never-log-me@a.example/b HTTP/1.1\r\n\r\n", "GET - 404"),
                (b"CONNECT never-log-me.example:443 HTTP/1.1\r\n\r\n", "- - 501"),
                (b"GET /never-log-me HTTP/1.1\r\n\r\n", "GET - 404"),
                (b"GET /a.example/never-log-me HTTP/1.1\r\n\r\n", "GET - 404"),
                (b"GET //a.example/never-log-me HTTP/1.1\r\n\r\n", "GET - 404"),
                (b"GET //u:never-log-me@a.example/b HTTP/1.1\r\n\r\n", "GET - 404"),
                (b"GET /https://a.example/never-log-me HTTP/1.1\r\n\r\n", "GET - 404"),
                (b"GET /view&token=never-log-me HTTP/1.1\r\n\r\n", "GET - 404"),
                (b"GET /view%3Ftoken=never-log-me HTTP/1.1\r\n\r\n", "GET - 404"),
                (b"GET /\x1b[31mnever-log-me HTTP/1.1\r\n\r\n", "GET - 404")):
            with self.subTest(raw=raw):
                _, log = self._send(raw)
                self.assertEqual(self.httpd.errors, [])
                self.assertEqual(log, ["[req] %s client=-" % line])

    def test_a_normal_request_is_logged_as_before(self):
        raw = b"GET /failures?url=never-log-me HTTP/1.1\r\nHost: localhost\r\n%s\r\n"
        for header, client in ((b"", "-"), (b"X-Client: never-log-me\r\n", "other"),
                               (b"X-Client: %s\r\n" % sorted(server.KNOWN_CLIENTS)[0].encode(),
                                sorted(server.KNOWN_CLIENTS)[0])):
            with self.subTest(client=client):
                status, log = self._send(raw % header)
                self.assertEqual(self.httpd.errors, [])
                self.assertEqual(log, ["[req] GET /failures %s client=%s"
                                       % (status.split(" ")[1], client)])

    def test_every_path_the_server_names_is_logged_by_name(self):
        source = Path(server.__file__).read_text()
        paths = set(re.findall(r'(?:path|route) == "(/[^"]*)"', source))
        paths |= server.RETIRED_POST_PATHS | {"/", "/add"}
        self.assertIn("/add_sync", paths)
        for path in sorted(paths - {"/health"}):
            with self.subTest(path=path):
                _, log = self._send(b"OPTIONS %s HTTP/1.1\r\n\r\n" % path.encode())
                self.assertEqual([line.split()[2] for line in log], [path])

    def test_health_polls_stay_out_of_the_log(self):
        _, log = self._send(b"GET /health HTTP/1.1\r\nHost: localhost\r\n\r\n")
        self.assertEqual((self.httpd.errors, log), ([], []))


if __name__ == "__main__":
    unittest.main()
