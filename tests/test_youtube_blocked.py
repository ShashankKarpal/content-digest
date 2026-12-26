"""A YouTube transcript refused by YouTube (RequestBlocked, IpBlocked) is a
retryable fetch failure, not a quality failure (2026-12-17).

Since 2026-12-26 such a link becomes a pending card when its title is known
(tests/test_youtube_pending.py); the failure below is what is left when the
title lookup is refused too.

Before: the transcript call failed, the generic page fetch found only
YouTube's footer (169 chars), and the link was recorded as "quality", which
the retry sweep never tries again. The same Short saved fine minutes later
once the block lifted. Now a block raises extractors.RetryLater, process_url
records "fetch", and the sweep retries it up to MAX_AUTO_RETRIES times.

No real network: the oEmbed call and the transcript library are faked.
Run: python3 -m unittest tests.test_youtube_blocked
"""

import json
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import extractors  # noqa: E402

try:
    import server  # noqa: E402
except Exception:  # pragma: no cover
    server = None

URL = "https://www.youtube.com/watch?v=abcdefghijk"   # made up, never a saved link: the repo is public


class RequestBlocked(Exception):
    """Same name as the youtube_transcript_api exception."""


class IpBlocked(RequestBlocked):
    """Subclass in youtube_transcript_api 1.x."""


class NoTranscriptFound(Exception):
    """A video without captions: not a block."""


def fake_api(exc):
    class Api:
        def __init__(self, http_client=None):
            pass

        def list(self, vid):
            raise exc("refused")
        fetch = list
    return types.SimpleNamespace(YouTubeTranscriptApi=Api)


def fake_get(url, timeout=20, headers=None):
    return json.dumps({"title": "A short", "author_name": "Someone"}), url


class ExtractorTests(unittest.TestCase):
    def run_with(self, exc):
        with mock.patch.dict(sys.modules, {"youtube_transcript_api": fake_api(exc)}), \
                mock.patch.object(extractors, "_get", fake_get):
            return extractors.fetch_youtube_content(URL)

    def test_request_blocked_is_retry_later(self):
        with self.assertRaises(extractors.RetryLater):
            self.run_with(RequestBlocked)

    def test_ip_blocked_subclass_is_retry_later(self):
        with self.assertRaises(extractors.RetryLater):
            self.run_with(IpBlocked)

    def test_the_block_carries_the_title_and_the_channel(self):
        with self.assertRaises(extractors.RetryLater) as caught:
            self.run_with(RequestBlocked)
        self.assertEqual((caught.exception.title, caught.exception.channel), ("A short", "Someone"))

    def test_no_captions_keeps_the_old_path(self):
        self.assertIsNone(self.run_with(NoTranscriptFound))


@unittest.skipIf(server is None, "server.py could not be imported here")
class ProcessUrlTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = Path(self.tmp.name)
        self._saved = {}
        for name in dir(server):
            value = getattr(server, name)
            if name.endswith("_FILE") and isinstance(value, Path):
                self._saved[name] = value
                setattr(server, name, d / value.name)
        server.DATA_FILE.write_text(json.dumps({"items": []}))
        server.FAILURES_FILE.write_text(json.dumps({"items": []}))

    def tearDown(self):
        for name, value in self._saved.items():
            setattr(server, name, value)
        self.tmp.cleanup()

    def failures(self):
        return json.loads(server.FAILURES_FILE.read_text())["items"]

    def test_a_blocked_transcript_without_a_title_is_a_fetch_failure_the_sweep_retries(self):
        generic = mock.Mock(side_effect=AssertionError("generic page fetch must not run on a block"))
        with mock.patch.dict(sys.modules, {"youtube_transcript_api": fake_api(RequestBlocked)}), \
                mock.patch.object(extractors, "_get", mock.Mock(side_effect=OSError("refused"))), \
                mock.patch.object(server, "guarded_urlopen", generic):
            result = server.process_url(URL)
        self.assertFalse(generic.called, "the generic page fetch ran after a transcript block")
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["error_type"], "fetch")
        self.assertEqual([f["error_type"] for f in self.failures()], ["fetch"])
        # The sweep's own filter picks it up.
        retryable = [f for f in self.failures()
                     if f.get("error_type") in ("fetch", "ai")
                     and f.get("retry_count", 0) < server.MAX_AUTO_RETRIES]
        self.assertEqual(len(retryable), 1)


if __name__ == "__main__":
    unittest.main()
