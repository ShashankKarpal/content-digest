"""No saved URL in the server log, not even its first characters.

The request log never named the URL being saved, but other lines of
server.py and extractors.py printed its first 60 characters, some errors
carry it in their text, and a save without a title gets the start of the URL
as its title. Each path runs here with a marked URL and captured output.
Run: python3 -m unittest tests.test_no_url_in_logs
"""

import contextlib
import http.client
import io
import json
import re
import sys
import tempfile
import unittest
import urllib.error
import warnings
from email.message import Message
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import extractors  # noqa: E402

try:
    import server  # noqa: E402
except Exception as e:  # pragma: no cover
    server = None
    IMPORT_ERROR = e

URL = "https://marked-host.example.org/never-log-me?k=never-log-me"
TEXT = " ".join(f"Step {n} of the Widget 3000 uses part{n} and tool{n * 7}." for n in range(40))
GOOD = {"title": "A fine title", "summary": "The Widget 3000 is built in 42 steps.",
        "action_points": ["Read it"], "category": "Learning", "tags": ["widgets"], "relevance": "high"}


def http_error(url):
    """What urllib raises for a refused redirect: the message names the URL."""
    return urllib.error.HTTPError(url, 302, f"Found - Redirection to url '{url}' is not allowed", Message(), None)


def errors_with_a_url(url):
    return [http_error(url),
            http.client.InvalidURL(f"URL can't contain control characters. '{url}' (found at least ' ')"),
            ValueError(f"unknown url type: '{url}'"),
            OSError("refused: marked-host.example.org resolves to an internal address at connect time")]


class StopLoop(BaseException):
    """Ends the endless retry loop after one sweep."""


class LogCase(unittest.TestCase):
    def logged(self, call, *args, **kwargs):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out), warnings.catch_warnings():
            warnings.simplefilter("ignore", ResourceWarning)   # off in the server too; unittest turns it on
            try:
                call(*args, **kwargs)
            except StopLoop:
                pass
        text = out.getvalue()
        self.assertTrue(text.strip(), "this path logs nothing, so the test proves nothing")
        for piece in ("never-log-me", "marked-host", "://"):
            self.assertNotIn(piece, text)
        return text


@unittest.skipIf(server is None, "server.py could not be imported here")
class ServerLogTests(LogCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        for name in ("DATA_FILE", "FAILURES_FILE", "HTML_FILE", "INBOX_FILE", "EMB_FILE", "DISMISSED_FILE"):
            p = mock.patch.object(server, name, base / getattr(server, name).name)
            p.start()
            self.addCleanup(p.stop)
        for name, value in {"_blocked_url_reason": lambda u, resolve=True: None, "embed_item": lambda item: None,
                            "enrich_item": lambda *a, **k: None, "normalize_url": lambda u: u,
                            "guarded_urlopen": mock.Mock(side_effect=AssertionError("no network in tests")),
                            }.items():
            p = mock.patch.object(server, name, value)
            p.start()
            self.addCleanup(p.stop)

    def process(self, content=TEXT, **patches):
        with contextlib.ExitStack() as stack:
            for name, value in patches.items():
                stack.enter_context(mock.patch.object(server, name, value))
            return self.logged(server.process_url, URL, content=content)

    def ai(self, **changes):
        return mock.patch.object(server, "_try_ollama", lambda prompt: json.dumps({**GOOD, **changes}))

    def test_a_capture_and_a_failure(self):
        self.assertIn("[inbox] Captured", self.logged(server._record_inbox, URL, authed=True))
        self.assertIn("[failure] Recorded fetch", self.logged(server._record_failure, URL, "fetch", "x"))

    def test_every_refusal(self):
        self.assertIn("[reject]", self.process(
            _blocked_url_reason=lambda u, resolve=True: "Placeholder/test domain: marked-host.example.org"))
        self.assertIn("[reject] feed page", self.process(container_page_reason=lambda u: "A feed page"))
        self.assertIn("[reject]", self.process(content=None, is_short_link=lambda u: True))
        self.assertIn("[error] Could not fetch", self.process(content=None, fetch_url_content=lambda u: None))
        self.assertIn("[reject]", self.process(content=None, fetch_url_content=lambda u: "x",
                                               _junk_content_reason=lambda t: "Too short"))
        with self.ai():
            self.assertIn("[reject]", self.process(
                _junk_analysis_reason=lambda a: f"Junk title detected: '{URL[:60]}'"))

    def test_a_save_and_a_second_save(self):
        with self.ai():
            text = self.process()
            self.assertRegex(text, r"\[saved\] link [0-9a-f]{8} \(Learning\)")
            self.assertIn("[ai] Processed via Ollama", text)
            self.assertIn("[skip] Already saved", self.process())

    def test_a_save_that_lost_the_race(self):
        real, calls = server._load_data, []

        def load():
            calls.append(1)
            return real() if len(calls) == 1 else {"items": [{"url": URL}]}
        with self.ai():
            self.assertIn("[skip] Saved meanwhile", self.process(_load_data=load))

    def test_a_title_that_is_the_url_or_its_host_is_not_logged(self):
        for title, stored in (("", URL[:60]), (URL.split("//")[1], URL.split("//")[1])):
            with self.subTest(title=title), self.ai(title=title):
                server._save_data({"items": []})
                self.assertIn("[saved] ", self.process())
                self.assertEqual(server._load_data()["items"][0]["title"], stored)   # the data is as before

    def test_a_url_that_changes_on_the_way_is_followed_by_its_ids(self):
        final = URL + "&final=1"
        with self.ai():
            text = self.logged(server._record_inbox, URL, authed=True) + self.process(normalize_url=lambda u: final)
        self.assertIn(f"[inbox] Captured: {extractors.log_id(URL)}\n", text)
        self.assertIn(f"[link] {extractors.log_id(URL)} is saved as {extractors.log_id(final)}\n", text)
        self.assertIn(f"[saved] {extractors.log_id(final)} ", text)
        self.assertNotIn("[link]", self.process())   # nothing to say when it did not change

    def test_the_enrich_step(self):
        server._save_data({"items": [{"url": URL, "saved_at": "s"}]})
        self.assertIn("[enrich] 0 artifact", self.logged(REAL_ENRICH, URL, TEXT, "The Widget 3000.", "s"))
        for error in errors_with_a_url(URL):
            with mock.patch.object(server, "artifact_urls", mock.Mock(side_effect=error)):
                self.assertIn("links skipped", self.logged(REAL_ENRICH, URL, TEXT, "x", "s"))

    def test_errors_that_carry_the_url(self):
        for error in errors_with_a_url(URL):
            with self.subTest(error=type(error).__name__):
                boom = mock.Mock(side_effect=error)
                with mock.patch.object(server, "get_extractor", lambda u: (boom, True)):
                    self.assertIn("extractor error", self.logged(server.fetch_url_content, URL))
                with mock.patch.object(server, "get_extractor", lambda u: (None, False)), \
                        mock.patch.object(server, "guarded_urlopen", boom):
                    text = self.logged(server.fetch_url_content, URL)
                    self.assertIn("direct:", text)
                    self.assertIn("reader proxy:", text)
                self.assertIn("[error] Fetch failed", self.process(content=None, fetch_url_content=boom))

    def test_the_retry_sweep(self):
        for error in errors_with_a_url(URL):
            with mock.patch.object(server.time, "sleep", mock.Mock(side_effect=[None, StopLoop()])), \
                    mock.patch.object(server, "_load_failures", mock.Mock(side_effect=error)):
                self.assertRegex(self.logged(server.retry_loop), r"\[retry\] Sweep error: \w+.* in \w+, line \d+")

    def test_the_kind_of_error_is_still_logged(self):
        for error, want in ((http_error(URL), "HTTPError 302;"), (TimeoutError("timed out"), "TimeoutError;"),
                            (urllib.error.URLError(ConnectionRefusedError(61, "refused")),
                             "URLError (ConnectionRefusedError 61);"),
                            (urllib.error.URLError("redirect refused: Local/private address: marked-host.example.org"),
                             "URLError, refused by the address guard;"),
                            (urllib.error.URLError(OSError("refused: marked-host.example.org resolves to an internal")),
                             "URLError, refused by the address guard;"),
                            (ValueError("redirected to a blocked address (marked-host.example.org)"),
                             "ValueError, refused by the address guard;")):
            with mock.patch.object(server, "get_extractor", lambda u: (None, False)), \
                    mock.patch.object(server, "guarded_urlopen", mock.Mock(side_effect=error)):
                self.assertIn("direct: " + want, self.logged(server.fetch_url_content, URL))

    def test_the_lines_of_one_link_share_an_id_that_is_not_a_hash_of_the_url(self):
        import hashlib
        ids = re.findall(r"link ([0-9a-f]{8})\b", self.logged(server._record_inbox, URL)
                         + self.logged(server._record_failure, URL, "fetch", "x"))
        self.assertEqual(len(ids), 2)
        self.assertEqual(ids[0], ids[1])
        for name in ("md5", "sha1", "sha256"):
            self.assertFalse(hashlib.new(name, URL.encode()).hexdigest().startswith(ids[0]))
        with mock.patch.object(extractors, "_LOG_KEY", b"another run"):
            self.assertNotIn(ids[0], self.logged(server._record_inbox, URL))


class ExtractorLogTests(LogCase):
    def test_reddit(self):
        with mock.patch.object(extractors, "_resolve_reddit_url", lambda u: u + "/final"):
            with mock.patch.object(extractors, "_reddit_via_old", lambda u: "text"):
                self.assertIn("old.reddit ok: " + extractors.log_id(URL),
                              self.logged(extractors.fetch_reddit_content, URL))
            with mock.patch.object(extractors, "_reddit_via_old", lambda u: None), \
                    mock.patch.object(extractors, "_reddit_via_arctic", lambda u: "text"):
                self.assertIn("arctic-shift ok: " + extractors.log_id(URL),
                              self.logged(extractors.fetch_reddit_content, URL))
            for error in errors_with_a_url(URL):
                boom = mock.Mock(side_effect=error)
                with mock.patch.object(extractors, "_reddit_via_old", boom), \
                        mock.patch.object(extractors, "_reddit_via_arctic", boom):
                    text = self.logged(extractors.fetch_reddit_content, URL)
                    self.assertIn("old.reddit failed", text)
                    self.assertIn("arctic-shift failed", text)

    def test_x(self):
        post = "https://x.com/never-log-me/status/123"
        answer = json.dumps({"tweet": {"text": "hello", "author": {"name": "n", "screen_name": "s"}}})
        with mock.patch.object(extractors, "_get", lambda u, **k: (answer, u)):
            self.assertIn("fxtwitter ok", self.logged(extractors.fetch_x_content, post))
        for error in errors_with_a_url(post):
            with mock.patch.object(extractors, "_get", mock.Mock(side_effect=error)):
                self.assertIn("fxtwitter failed", self.logged(extractors.fetch_x_content, post))

    def test_linkedin(self):
        post = "https://www.linkedin.com/posts/never-log-me"
        page = ('<script type="application/ld+json">' + json.dumps(
            {"@type": "SocialMediaPosting", "headline": "h", "articleBody": TEXT}) + "</script>")
        with mock.patch.object(extractors, "_resolve_short_link", lambda u: None):
            self.assertIn("short link did not resolve",
                          self.logged(extractors.fetch_linkedin_content, "https://lnkd.in/never-log-me"))
        for body, final, want in ((page, post, "extracted ok"), ("", post, "no public content"),
                                  ("", "https://www.linkedin.com/authwall?session_redirect=" + post, "authwall")):
            with mock.patch.object(extractors, "_get", lambda u, **k: (body, final)):
                text = self.logged(extractors.fetch_linkedin_content, post)
                self.assertIn(want, text)
                self.assertIn(extractors.log_id(post), text)   # the id of the link it was given
        for error in errors_with_a_url(post):
            with mock.patch.object(extractors, "_get", mock.Mock(side_effect=error)):
                self.assertIn("fetch failed", self.logged(extractors.fetch_linkedin_content, post))


class SourceTests(unittest.TestCase):
    def test_no_log_line_cuts_a_url(self):
        """A new line that prints url[:60] fails here, also on a path no test runs."""
        for name in ("server.py", "extractors.py"):
            for n, line in enumerate((ROOT / name).read_text().splitlines(), 1):
                if "title" in line:
                    continue   # the title fallback is data, not a log line
                with self.subTest(file=name, line=n):
                    self.assertNotRegex(line, r"\b(url|final|resolved)\[:\d+\]")


REAL_ENRICH = server.enrich_item if server else None

if __name__ == "__main__":
    unittest.main()
