"""Which captions a YouTube save is made from (owner, 2026-12-17): English;
otherwise another language translated to English by YouTube; otherwise the
original language as it is. No captions at all still fails.

Before: only English was asked for, so a video with Hindi captions failed
like a video with none. YouTube can refuse a translation (429) while it still
serves the same video's own captions, so a refused translation falls through
to the original language and is no reason to wait.

No real network: the oEmbed call and the transcript library are faked.
Run: python3 -m unittest tests.test_youtube_captions
"""

import json
import sys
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


class IpBlocked(Exception):
    """Same name as the youtube_transcript_api exception (a 429)."""


class TranscriptsDisabled(Exception):
    """A video with no captions at all."""


class NoTranscriptFound(Exception):
    """Captions, but none in the language asked for."""


class PoTokenRequired(Exception):
    """One track that cannot be read; another one can."""


class Timeout(Exception):
    """Same name as the requests exception."""


class ConnectionError(Exception):   # noqa: A001, the requests name
    """Same name as the requests exception for an answer that stops halfway."""


class Track:
    """The parts of youtube_transcript_api's Transcript that are used."""

    def __init__(self, code, auto=False, translated=None, error=None, says=None):
        self.language_code, self.is_generated, self.says = code, auto, says
        self.is_translatable = translated is not None
        self.translated, self.error, self.fetched = translated, error, 0

    def fetch(self):
        self.fetched += 1
        if self.error:
            raise self.error("refused")
        if self.says is not None:
            return [types.SimpleNamespace(text=self.says)]
        return [types.SimpleNamespace(text=f"{self.language_code}-text"), types.SimpleNamespace(text="more")]

    def translate(self, code):
        assert code == "en", code
        if isinstance(self.translated, Track):
            return self.translated
        raise self.translated("refused")


def track_that_says(text):
    t = Track("en", auto=True)
    t.fetch = lambda: [types.SimpleNamespace(text=text)]
    return t


class CaptionChoiceTests(unittest.TestCase):
    def transcript(self, *tracks, error=None):
        """The saved text after "Transcript:", or None when there is none."""
        class Api:
            def __init__(self, http_client=None):
                pass

            def list(self, vid):
                if error:
                    raise error("refused")
                return iter(tracks)   # the library gives manual tracks first

            def fetch(self, vid):   # the library's shortcut: "en" or nothing
                english = [t for t in self.list(vid) if t.language_code == "en"]
                if not english:
                    raise NoTranscriptFound("en")
                return english[0].fetch()
        fake = types.SimpleNamespace(YouTubeTranscriptApi=Api)
        oembed = json.dumps({"title": "A short", "author_name": "Someone"})
        with mock.patch.dict(sys.modules, {"youtube_transcript_api": fake}), \
                mock.patch.object(extractors, "_get", lambda *a, **k: (oembed, URL)):
            text = extractors.fetch_youtube_content(URL)
        return text and text.split("Transcript:\n", 1)[1]

    # 1. English first
    def test_english_wins_over_every_other_language(self):
        hindi = Track("hi", translated=track_that_says("translated"))
        self.assertEqual(self.transcript(hindi, Track("en", auto=True)), "en-text more")
        self.assertEqual(hindi.fetched, 0)

    def test_manual_english_wins_over_auto_generated(self):
        auto = Track("en", auto=True)
        self.assertEqual(self.transcript(Track("en"), auto), "en-text more")
        self.assertEqual(auto.fetched, 0)

    def test_a_regional_english_counts_as_english(self):
        self.assertEqual(self.transcript(Track("de"), Track("en-GB")), "en-GB-text more")

    def test_plain_english_wins_over_a_regional_one(self):
        self.assertEqual(self.transcript(Track("en-GB"), Track("en", auto=True)), "en-text more")

    # 2. translated to English
    def test_another_language_is_translated_to_english(self):
        hindi = Track("hi", auto=True, translated=track_that_says("translated"))
        self.assertEqual(self.transcript(hindi), "translated")

    def test_any_translatable_language_will_do(self):
        german = Track("de", translated=track_that_says("from German"))
        self.assertEqual(self.transcript(german, Track("hi", auto=True)), "from German")

    def test_the_spoken_language_is_translated_before_another(self):
        german = Track("de", translated=track_that_says("from German"))
        hindi = Track("hi", auto=True, translated=track_that_says("from Hindi"))
        self.assertEqual(self.transcript(german, hindi), "from Hindi")

    def test_an_unreadable_translation_gives_way_to_another(self):
        hindi = Track("hi", auto=True, translated=PoTokenRequired, error=PoTokenRequired)
        german = Track("de", translated=track_that_says("from German"))
        self.assertEqual(self.transcript(german, hindi), "from German")

    def test_one_refused_translation_is_enough(self):
        german = Track("de", translated=IpBlocked)
        german.translate = mock.Mock(side_effect=AssertionError("a second translation was asked for"))
        self.assertEqual(self.transcript(german, Track("hi", auto=True, translated=IpBlocked)), "hi-text more")
        self.assertFalse(german.translate.called)

    # 3. the original language as it is
    def test_no_translation_offered_gives_the_original(self):
        self.assertEqual(self.transcript(Track("hi", auto=True)), "hi-text more")

    def test_a_refused_translation_gives_the_original_now(self):
        self.assertEqual(self.transcript(Track("hi", auto=True, translated=IpBlocked)), "hi-text more")

    def test_an_empty_translation_gives_the_original(self):
        self.assertEqual(self.transcript(Track("hi", auto=True, translated=track_that_says(" "))), "hi-text more")

    def test_the_original_is_the_spoken_language(self):
        # The auto-generated track is in the language spoken; German here is
        # someone's translation.
        self.assertEqual(self.transcript(Track("de"), Track("hi", auto=True)), "hi-text more")

    def test_a_blocked_original_is_retried_later(self):
        for translated in (None, IpBlocked):
            with self.subTest(translated=translated), self.assertRaises(extractors.RetryLater):
                self.transcript(Track("hi", auto=True, translated=translated, error=IpBlocked))

    def test_a_slow_translation_gives_the_original(self):
        self.assertEqual(self.transcript(Track("hi", auto=True, translated=Timeout)), "hi-text more")

    # A track that cannot be read, or is empty, gives way to the next one
    def test_a_broken_english_track_gives_way(self):
        # "[Music]" alone is a track of sound labels, with nothing said in it.
        for broken in (Track("en", error=PoTokenRequired), Track("en", says=""), Track("en", says="[Music] [Applause] ♪")):
            with self.subTest(says=broken.says):
                self.assertEqual(self.transcript(broken, Track("en-GB")), "en-GB-text more")
                self.assertEqual(self.transcript(broken, Track("de")), "de-text more")

    def test_a_broken_original_gives_way(self):
        self.assertEqual(self.transcript(Track("de"), Track("hi", auto=True, says="")), "de-text more")

    def test_a_blocked_english_track_is_retried_not_replaced(self):
        for error in (IpBlocked, Timeout, ConnectionError):
            german = Track("de")
            with self.subTest(error=error), self.assertRaises(extractors.RetryLater):
                self.transcript(Track("en", error=error), german)
            self.assertEqual(german.fetched, 0)

    def test_the_real_errors_of_a_passing_fault_are_retried(self):
        import requests
        from youtube_transcript_api._transcripts import _raise_http_errors

        def http(status):
            answer = requests.Response()
            answer.status_code = status
            try:
                _raise_http_errors(answer, "abcdefghijk")
            except Exception as e:
                return e
        for error in (requests.exceptions.ReadTimeout(), requests.exceptions.ConnectTimeout(),
                      requests.exceptions.ConnectionError(), requests.exceptions.ChunkedEncodingError(),
                      http(429), http(500), http(503)):
            with self.subTest(error=error.__class__.__name__):
                self.assertTrue(extractors._is_youtube_block(error))
        self.assertFalse(extractors._is_youtube_block(http(404)))   # that track is gone: take the next

    def test_every_request_has_a_time_limit(self):
        with mock.patch("requests.Session.request") as request:
            extractors._youtube_session().get("https://www.youtube.com/")
        self.assertGreater(request.call_args.kwargs["timeout"], 0)

    # 4. no captions at all
    def test_no_captions_still_fails(self):
        self.assertIsNone(self.transcript(error=TranscriptsDisabled))
        self.assertIsNone(self.transcript())


JAPANESE = "水を入れて昆布を三十分ほど浸しておきます " * 4 + "弱火で温めて沸騰する前に取り出します " * 4 + "豆腐は小さく切って最後に葱を乗せます " * 3
HINDI = "गूगल ने पांच नए टूल फ्री कर दिए हैं और नोशन के साथ 250 लोग इन्हें इस्तेमाल कर रहे हैं "


@unittest.skipIf(server is None, "server.py could not be imported here")
class OriginalLanguageTests(unittest.TestCase):
    """What the rest of the save does with text that is not English."""

    def test_a_script_without_spaces_is_not_too_short(self):
        self.assertGreater(len(JAPANESE), 200)
        self.assertLess(len(JAPANESE.split()), 40)
        self.assertIsNone(server._junk_content_reason("YouTube video: T\nChannel: C\n\nTranscript:\n" + JAPANESE))
        # These scripts say more per character: 100 of them are enough.
        self.assertIsNone(server._junk_content_reason("YouTube video: T\nChannel: C\n\nTranscript:\n" + JAPANESE[:100]))
        # Only for captions: a page in that script can be a login wall.
        self.assertIn("words", server._junk_content_reason(JAPANESE))

    def test_few_words_are_still_too_short(self):
        self.assertIn("words", server._junk_content_reason("YouTube video: " + "extraordinarily " * 15))
        self.assertIn("chars", server._junk_content_reason("YouTube video: 水を入れて昆布を浸しておきます"))

    def test_the_model_is_told_to_write_english(self):
        prompt = server._build_prompt(URL, HINDI)
        self.assertIn("written in English", prompt)
        self.assertTrue(prompt.endswith("Write every value in English, even when the content is in another language."))

    def test_names_are_not_looked_up_in_another_script(self):
        summary = "The video shows how Google and Notion reach 250 people, or 9900."
        check = server.check_summary(summary, HINDI)
        self.assertEqual((check["names"], check["missing"]), (0, ["9900"]))
        check = server.check_summary(summary, "It shows how Google reaches 250 people.")
        self.assertEqual(check["missing"], ["Notion", "9900"])

    def test_an_english_title_does_not_make_hindi_captions_latin(self):
        source = ("YouTube video: Five free tools that every beginner should try this year\n"
                  "Channel: Someone\n\nTranscript:\n" + HINDI)
        self.assertEqual(server.check_summary("It shows Google and Notion.", source)["names"], 0)

    def test_digits_of_another_script_are_the_same_number(self):
        check = server.check_summary("It reaches 250 people, or 9900.", HINDI.replace("250", "२५०"))
        self.assertEqual(check["missing"], ["9900"])
        check = server.check_summary("It reaches २५० people.", HINDI)
        self.assertEqual(check["missing"], [])


if __name__ == "__main__":
    unittest.main()
