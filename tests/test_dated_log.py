"""Every line the running server writes to its request log starts with the
local date and time, e.g. "2026-12-19 19:12:03 [req] POST /add_sync 200
client=shortcut".

The request log (stdout of the server job) had no dates, so a lost share
could be dated only by matching log lines to inbox.json captures (round Q1-4,
2026-12-19). The unit tests drive the stamping stream with a fixed clock;
the end-to-end test runs the real server.py in a temp copy of the app (like
test_startup), sends one request and reads its stdout: every line dated, the
token warning printed at import included, and the made-up URL it sends is in
no line (round T1's rule). The URL below is made up; the repo is public.
Run: python3 -m unittest tests.test_dated_log
"""

import gc
import io
import json
import os
import queue
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

try:
    import server  # noqa: E402
except Exception as e:  # pragma: no cover
    server = None
    IMPORT_ERROR = e

STAMP = r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d "
DATED = re.compile("^" + STAMP + r"\S")
MADE_UP_URL = "https://example.org/made-up-page-never-logged"


def fixed_clock():
    return datetime(2026, 12, 19, 19, 12, 3, tzinfo=server.TZ)


@unittest.skipIf(server is None, "server.py could not be imported here")
class DatedLinesTests(unittest.TestCase):
    def stream(self, clock=fixed_clock):
        buf = io.StringIO()
        return buf, server._DatedLines(buf, clock=clock)

    def test_a_printed_line_starts_with_the_date_and_time(self):
        buf, out = self.stream()
        print("[req] POST /add_sync 200 client=shortcut", file=out, flush=True)
        self.assertEqual(buf.getvalue(),
                         "2026-12-19 19:12:03 [req] POST /add_sync 200 client=shortcut\n")

    def test_every_line_of_a_message_with_line_breaks_is_dated(self):
        buf, out = self.stream()
        print("[server] WARNING: first part\nsecond part", file=out)
        print("", file=out)
        self.assertEqual(buf.getvalue().splitlines(), [
            "2026-12-19 19:12:03 [server] WARNING: first part",
            "2026-12-19 19:12:03 second part",
            "2026-12-19 19:12:03 ",
        ])

    def test_a_line_is_written_when_its_newline_arrives(self):
        buf, out = self.stream()
        out.write("[fetch] part one, ")
        self.assertEqual(buf.getvalue(), "")
        out.write("part two\n[retry] next")
        self.assertEqual(buf.getvalue(), "2026-12-19 19:12:03 [fetch] part one, part two\n")
        out.write("\n")
        self.assertEqual(buf.getvalue().splitlines()[-1], "2026-12-19 19:12:03 [retry] next")

    def test_a_flush_writes_an_unfinished_line_as_a_line(self):
        buf, out = self.stream()
        out.write("[fetch] partial")
        out.flush()
        self.assertEqual(buf.getvalue(), "2026-12-19 19:12:03 [fetch] partial\n")
        print("[fetch] next", file=out, flush=True)
        self.assertEqual(buf.getvalue().splitlines()[-1], "2026-12-19 19:12:03 [fetch] next")

    def test_an_unfinished_line_is_written_when_its_thread_ends(self):
        buf, out = self.stream()
        t = threading.Thread(target=out.write, args=("[fetch] thread ended mid-line",))
        t.start()
        t.join()
        del t
        gc.collect()
        self.assertEqual(buf.getvalue(), "2026-12-19 19:12:03 [fetch] thread ended mid-line\n")

    def test_an_unfinished_line_is_written_when_the_process_exits(self):
        with tempfile.TemporaryDirectory() as d:
            for name in ("server.py", "extractors.py"):
                shutil.copy2(ROOT / name, Path(d) / name)
            (Path(d) / "secrets.json").write_text(json.dumps({"auth_token": "t" * 40}))
            code = ("import sys, server\n"
                    "out = server._DatedLines(sys.stdout)\n"
                    "out.write('[server] last words')\n")
            env = {k: v for k, v in os.environ.items() if k not in ("PYTHONHOME", "PYTHONPATH")}
            env["PYTHONDONTWRITEBYTECODE"] = "1"
            done = subprocess.run([sys.executable, "-c", code], cwd=d, env=env,
                                  capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertRegex(done.stdout, "^" + STAMP + r"\[server\] last words\n$")

    def test_lines_from_many_threads_never_mix(self):
        buf, out = self.stream()
        old = sys.getswitchinterval()
        sys.setswitchinterval(1e-6)
        self.addCleanup(sys.setswitchinterval, old)

        def worker(n):
            for i in range(300):
                print(f"[t{n}] line {i} end", file=out)   # two writes per print

        threads = [threading.Thread(target=worker, args=(n,)) for n in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        lines = buf.getvalue().splitlines()
        self.assertEqual(len(lines), 8 * 300)
        bad = [l for l in lines if not re.fullmatch(r"2026-12-19 19:12:03 \[t\d\] line \d+ end", l)]
        self.assertEqual(bad, [])

    def test_the_default_clock_is_the_servers_time_zone(self):
        buf, out = self.stream(clock=None)
        before = datetime.now(server.TZ).replace(tzinfo=None, microsecond=0)
        print("[req] - - 400 client=-", file=out)
        after = datetime.now(server.TZ).replace(tzinfo=None, microsecond=0)
        stamp = datetime.strptime(buf.getvalue()[:19], "%Y-%m-%d %H:%M:%S")
        self.assertTrue(before <= stamp <= after, (before, stamp, after))

    def test_other_stream_attributes_are_the_wrapped_streams(self):
        buf, out = self.stream()
        self.assertEqual(out.getvalue, buf.getvalue)   # the same method of the same stream

    def test_an_imported_server_leaves_stdout_alone(self):
        # The tests capture plain stdout; only the running server dates it.
        self.assertNotIsInstance(sys.stdout, server._DatedLines)


class RunningServerLogTests(unittest.TestCase):
    """The real server.py, run as the job runs it (python -u server.py)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        app = Path(self.tmp.name)
        for name in ("server.py", "extractors.py", "daily_brief.py", "migrations.py"):
            if (ROOT / name).exists():
                shutil.copy2(ROOT / name, app / name)
        # A placeholder token: the server prints its token warning at import.
        (app / "secrets.json").write_text(json.dumps({"auth_token": "NEW_TOKEN"}))
        (app / "config.json").write_text(json.dumps({"bind_addresses": ["127.0.0.1"]}))
        (app / "knowledge.json").write_text(json.dumps({"items": []}))
        (app / "failures.json").write_text(json.dumps({"items": []}))
        env = {k: v for k, v in os.environ.items() if k not in ("PYTHONHOME", "PYTHONPATH")}
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        self.err = open(app / "stderr.txt", "w+")
        self.addCleanup(self.err.close)
        self.proc = subprocess.Popen([sys.executable, "-u", "server.py", "0"], cwd=app, env=env,
                                     stdout=subprocess.PIPE, stderr=self.err, text=True)
        self.addCleanup(self._stop)
        self.lines = queue.Queue()
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        for line in self.proc.stdout:
            self.lines.put(line.rstrip("\n"))
        self.lines.put(None)

    def _stop(self):
        self.proc.terminate()
        try:
            self.proc.wait(timeout=10)
        except subprocess.TimeoutExpired:  # pragma: no cover
            self.proc.kill()
            self.proc.wait(timeout=10)

    def _until(self, needle, seen, timeout=30):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                line = self.lines.get(timeout=max(0.1, deadline - time.monotonic()))
            except queue.Empty:
                break
            if line is None:
                break
            seen.append(line)
            if needle in line:
                return line
        self.err.seek(0)
        self.fail(f"no line with {needle!r}; stdout {seen!r}; stderr {self.err.read()[-2000:]!r}")

    def test_every_line_of_the_running_server_is_dated(self):
        seen = []
        start = self._until("starting on", seen)
        port = int(start.rsplit(":", 1)[1])
        body = json.dumps({"url": MADE_UP_URL}).encode()
        with socket.create_connection(("127.0.0.1", port), timeout=10) as s:
            s.sendall(b"POST /add HTTP/1.1\r\nHost: x\r\nContent-Type: application/json\r\n"
                      b"Content-Length: " + str(len(body)).encode() + b"\r\n\r\n" + body)
            s.shutdown(socket.SHUT_WR)
            answer = b""
            while chunk := s.recv(65536):
                answer += chunk
        self.assertIn(b" 401 ", answer.split(b"\r\n", 1)[0] + b" ")
        req = self._until("[req]", seen)
        self.assertRegex(req, "^" + STAMP + r"\[req\] POST /add 401 client=-$")
        self.assertTrue(any("[server] WARNING: auth_token" in l for l in seen), seen)
        self.assertEqual([l for l in seen if not DATED.match(l)], [])
        self.assertFalse(any("example.org" in l or "made-up-page" in l for l in seen), seen)


if __name__ == "__main__":
    unittest.main()
