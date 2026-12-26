"""A YouTube link whose captions YouTube blocks is saved at once and completed
later (2026-12-26).

Before: a blocked transcript answered "failed" to the phone and was tried only
three more times. Now the link becomes a card with what is certain (title,
channel, link), marked pending; the server tries again on a slow schedule and
completes the same card in place.

No real network: the oEmbed call, the caption library and the model are faked,
and every video id is made up (the repo is public).
Run: python3 -m unittest tests.test_youtube_pending
"""

import contextlib
import importlib.util
import io
import json
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import extractors  # noqa: E402

try:
    import server  # noqa: E402
except Exception:  # pragma: no cover
    server = None

URL = "https://www.youtube.com/watch?v=abcdefghijk"
SHORT = "https://www.youtube.com/shorts/abcdefghijk"
OTHER = "https://www.youtube.com/watch?v=lmnopqrstuv"
TITLE, CHANNEL = "Five kitchen tricks", "Someone Cooks"
CAPTIONS = " ".join(f"Step {n} uses pan{n} and spoon{n * 7} slowly." for n in range(40))
GOOD = {"title": "Kitchen tricks in forty steps", "summary": "Forty steps with a pan and a spoon.",
        "action_points": ["Try one"], "category": "Learning", "tags": ["cooking"], "relevance": 4}


def error(name, base=Exception):
    return type(name, (base,), {})


RequestBlocked, TranscriptsDisabled, NoTranscriptFound, PoTokenRequired = map(
    error, ("RequestBlocked", "TranscriptsDisabled", "NoTranscriptFound", "PoTokenRequired"))
VideoUnavailable, InvalidVideoId, AgeRestricted = map(
    error, ("VideoUnavailable", "InvalidVideoId", "AgeRestricted"))
NOT_YET = "Summary pending: no captions yet."


class Track:
    language_code, is_generated, is_translatable = "en", True, False

    def fetch(self):
        return [types.SimpleNamespace(text=CAPTIONS)]


@unittest.skipIf(server is None, "server.py could not be imported here")
class PendingCase(unittest.TestCase):
    """YouTube as the server sees it: self.captions is what the caption
    library answers (an exception class or a list of tracks), self.oembed
    whether the title lookup works, self.model what the model answers."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.captions, self.oembed, self.model = RequestBlocked, True, GOOD
        self.lookups, self.out = [], io.StringIO()
        case = self

        class Api:
            def __init__(self, http_client=None):
                pass

            def list(self, vid):
                case.lookups.append(vid)
                answer = case.captions() if callable(case.captions) and not isinstance(case.captions, type) \
                    else case.captions
                if isinstance(answer, type):
                    raise answer("refused " + URL)
                return answer

        def get(url, timeout=20, headers=None):
            if not case.oembed:
                raise OSError("oEmbed refused " + url)
            return json.dumps({"title": TITLE, "author_name": CHANNEL}), url

        def ollama(prompt):
            if isinstance(case.model, Exception):
                raise case.model
            return json.dumps(case.model)
        self.patch(server, **{n: self.dir / getattr(server, n).name for n in dir(server)
                              if n.endswith("_FILE") and isinstance(getattr(server, n), Path)})
        self.patch(server, _try_ollama=ollama, embed_text=lambda text: [1.0, 0.0],
                   guarded_urlopen=mock.Mock(side_effect=AssertionError("no page fetch for a YouTube link")),
                   YOUTUBE_SPACING_SECONDS=0)
        self.patch(extractors, _get=get)
        p = mock.patch.dict(sys.modules, {"youtube_transcript_api": types.SimpleNamespace(YouTubeTranscriptApi=Api)})
        p.start()
        self.addCleanup(p.stop)
        server._save_data({"items": []})
        server._save_failures({"items": []})
        redirect = contextlib.redirect_stdout(self.out)
        redirect.__enter__()
        self.addCleanup(redirect.__exit__, None, None, None)
        self.addCleanup(self.join)

    def patch(self, target, **values):
        for name, value in values.items():
            p = mock.patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)

    def join(self):
        for t in threading.enumerate():
            if t.daemon and t is not threading.current_thread():
                t.join(5)

    def items(self):
        return server._load_data()["items"]

    def failures(self):
        return server._load_failures()["items"]

    def move(self, **ago):
        """Make the card as if it had been saved this long ago, and due."""
        data = server._load_data()
        past = datetime.now(server.TZ) - timedelta(**ago)
        data["items"][0]["saved_at"] = past.isoformat()
        data["items"][0]["pending"]["next_try_at"] = (past + timedelta(hours=1)).isoformat()
        server._save_data(data)
        return data["items"][0]["saved_at"]


class SaveTests(PendingCase):
    def test_a_blocked_link_is_saved_with_only_what_is_certain(self):
        answer = server.process_url(SHORT)
        [card] = self.items()
        self.assertEqual((card["url"], card["title"], card["channel"], card["category"]),
                         (URL, TITLE, CHANNEL, "Video"))
        self.assertEqual((card["summary"], card["tags"], card["action_points"]), ("", [], []))
        self.assertNotIn("relevance", card)
        self.assertEqual(card["pending"]["note"], "Summary pending: YouTube blocked the captions.")
        wait = datetime.fromisoformat(card["pending"]["next_try_at"]) - datetime.fromisoformat(card["saved_at"])
        self.assertEqual(wait, timedelta(hours=1))
        self.assertEqual(self.failures(), [])
        self.assertEqual((answer["status"], answer["pending"], answer["title"], answer["message"]),
                         ("saved", True, TITLE, "Saved. The summary will follow."))

    def test_sharing_it_again_looks_nothing_up_and_adds_nothing(self):
        server.process_url(URL)
        again = server.process_url(SHORT)
        self.assertEqual((again["status"], again.get("pending")), ("already_saved", True))
        self.assertEqual(len(self.lookups), 1)
        self.assertEqual(len(self.items()), 1)

    def test_no_title_from_oembed_keeps_todays_failure(self):
        self.oembed = False
        answer = server.process_url(URL)
        self.assertEqual((answer["status"], answer["error_type"]), ("failed", "fetch"))
        self.assertEqual(self.items(), [])
        self.assertEqual([f["error_type"] for f in self.failures()], ["fetch"])

    def test_an_earlier_failure_of_the_link_goes(self):
        server._record_failure(URL, "fetch", "RetryLater: earlier")
        server.process_url(URL)
        self.assertEqual((len(self.items()), self.failures()), (1, []))

    def test_a_saved_card_is_answered_saved_when_the_page_cannot_be_written(self):
        for broken in ("_write_html", "_remove_failure"):
            server._save_data({"items": []})
            with mock.patch.object(server, broken, mock.Mock(side_effect=OSError("disk full"))):
                self.assertEqual(server.process_url(URL)["status"], "saved", broken)
            self.assertEqual(len(self.items()), 1)

    def test_captions_that_arrive_save_as_before(self):
        self.captions = [Track()]
        answer = server.process_url(URL)
        self.assertEqual(answer, {"status": "saved", "title": GOOD["title"], "category": "Learning"})
        self.assertNotIn("pending", self.items()[0])

    def test_page_text_from_the_browser_completes_the_card(self):
        server.process_url(URL)
        saved_at = self.items()[0]["saved_at"]
        answer = server.process_url(URL, content=CAPTIONS)
        [card] = self.items()
        self.assertEqual((answer["status"], card["title"], card["saved_at"]), ("saved", GOOD["title"], saved_at))
        self.assertNotIn("pending", card)
        self.assertEqual(len(self.lookups), 1)

    def test_page_text_that_cannot_be_used_leaves_the_card_alone(self):
        server.process_url(URL)
        before = self.items()
        for text, model in (("Just a moment...", GOOD), (CAPTIONS, OSError("model down")), (CAPTIONS, {"unusable": True})):
            self.model = model
            answer = server.process_url(URL, content=text)
            # Not "already_saved": the sender must learn that the text was not used.
            self.assertEqual((answer["status"], answer["reason"]),
                             ("failed", "The page text could not be summarized. The card stays as it was."))
        self.assertEqual((self.items(), self.failures(), len(self.lookups)), (before, [], 1))


class CompleteTests(PendingCase):
    def test_the_same_card_is_completed_in_place(self):
        server.process_url(OTHER)
        server.process_url(URL)
        saved_at = self.move(hours=2)
        self.captions = [Track()]
        server.pending_sweep()
        self.join()
        self.assertEqual([i["url"] for i in self.items()], [URL, OTHER])   # same place, no duplicate
        card = self.items()[0]
        self.assertEqual({k: card[k] for k in GOOD}, GOOD)
        self.assertEqual((card["saved_at"], card["channel"]), (saved_at, CHANNEL))
        self.assertNotIn("pending", card)
        self.assertGreater(card["summarized_at"], saved_at)
        self.assertIn("summary_checked", card)
        self.assertIn(URL, server._load_embeddings())
        self.assertEqual(self.failures(), [])

    def test_a_card_that_is_not_due_is_left_alone(self):
        server.process_url(URL)
        server.pending_sweep()
        self.assertEqual(len(self.lookups), 1)

    def test_one_sweep_tries_one_card(self):
        server.process_url(OTHER)
        server.process_url(URL)
        data = server._load_data()
        for item in data["items"]:
            item["pending"]["next_try_at"] = item["saved_at"]
        server._save_data(data)
        server.pending_sweep()
        self.assertEqual(self.lookups[2:], ["lmnopqrstuv"])   # the one that waited longest

    def test_still_blocked_moves_to_the_next_time(self):
        server.process_url(URL)
        saved = datetime.fromisoformat(self.move(hours=8))
        server.pending_sweep()
        [card] = self.items()
        self.assertEqual(datetime.fromisoformat(card["pending"]["next_try_at"]), saved + timedelta(hours=12))
        self.assertEqual(card["pending"]["tries"], 2)
        self.assertEqual(self.failures(), [])

    def test_after_the_last_try_the_card_stays_and_says_so(self):
        server.process_url(URL)
        self.move(days=14, minutes=5)
        server.pending_sweep()
        [card] = self.items()
        self.assertIsNone(card["pending"]["next_try_at"])
        self.assertEqual(card["pending"]["note"], "No captions could be read.")
        server.pending_sweep()
        self.assertEqual(len(self.lookups), 2)   # nothing tries it again

    def pend_and_try(self, captions, **ago):
        """A fresh pending card, saved this long ago, after one try."""
        server._save_data({"items": []})
        self.captions = RequestBlocked
        server.process_url(URL)
        self.move(**ago)
        self.captions = captions
        server.pending_sweep()
        return self.items()[0]["pending"]

    def test_no_captions_keeps_trying_for_the_first_day(self):
        """A new upload: YouTube has not made its captions yet."""
        for captions in (TranscriptsDisabled, NoTranscriptFound):
            for ago in ({"hours": 2}, {"hours": 23, "minutes": 59}):
                pending = self.pend_and_try(captions, **ago)
                self.assertEqual(pending["note"], NOT_YET, (captions, ago))
                self.assertGreater(pending["next_try_at"], datetime.now(server.TZ).isoformat())

    def test_no_captions_after_the_first_day_ends_the_tries(self):
        for captions in (TranscriptsDisabled, NoTranscriptFound):
            pending = self.pend_and_try(captions, hours=24, minutes=1)
            self.assertEqual((pending["note"], pending["next_try_at"]), ("No captions could be read.", None), captions)

    def test_a_video_that_cannot_be_read_ends_the_tries_at_once(self):
        for captions in (VideoUnavailable, InvalidVideoId, AgeRestricted):
            pending = self.pend_and_try(captions, hours=2)
            self.assertEqual((pending["note"], pending["next_try_at"]), ("No captions could be read.", None), captions)

    def test_a_card_without_captions_yet_never_says_blocked_unless_it_is(self):
        self.pend_and_try(TranscriptsDisabled, hours=2)
        seen = []

        def captions():
            seen.append(self.items()[0]["pending"]["note"])   # what the page shows during a try
            return answer
        self.captions = captions
        for answer, note in ((PoTokenRequired, NOT_YET), (RequestBlocked, server.NOTE_BLOCKED),
                             (TranscriptsDisabled, NOT_YET)):
            server.retry_link(URL)
            self.assertEqual(self.items()[0]["pending"]["note"], note)
        self.assertEqual(seen[0], NOT_YET)

    def test_captions_that_cannot_be_read_now_are_not_the_end(self):
        server.process_url(URL)
        self.move(hours=2)
        self.captions = PoTokenRequired
        server.pending_sweep()
        self.assertIsNotNone(self.items()[0]["pending"]["next_try_at"])

    def test_a_model_that_is_down_is_tried_again_within_six_hours(self):
        server.process_url(URL)
        self.move(days=5)
        self.captions, self.model = [Track()], OSError("model down")
        server.pending_sweep()
        [card] = self.items()
        wait = datetime.fromisoformat(card["pending"]["next_try_at"]) - datetime.now(server.TZ)
        self.assertLessEqual(wait, timedelta(hours=6))
        self.assertGreater(wait, timedelta(hours=5))
        self.assertEqual(self.failures(), [])

    def test_a_model_that_is_down_at_the_last_try_does_not_blame_the_captions(self):
        server.process_url(URL)
        self.move(days=15)
        self.captions, self.model = [Track()], OSError("model down")
        server.pending_sweep()
        self.assertEqual(self.items()[0]["pending"]["note"], "No summary could be made from the captions.")

    def test_captions_the_quality_gate_refuses_end_the_tries(self):
        server.process_url(URL)
        self.move(hours=2)
        self.captions, self.model = [Track()], {"unusable": True, "reason": "noise"}
        server.pending_sweep()
        [card] = self.items()
        self.assertIsNone(card["pending"]["next_try_at"])
        self.assertEqual(card["pending"]["note"], "No summary could be made from the captions.")
        self.assertEqual((card["title"], self.failures()), (TITLE, []))

    def test_a_model_answer_without_a_title_keeps_youtubes(self):
        server.process_url(URL)
        self.move(hours=2)
        self.captions, self.model = [Track()], {**GOOD, "title": ""}
        server.pending_sweep()
        self.assertEqual(self.items()[0]["title"], TITLE)

    def test_the_next_time_is_stored_before_the_lookup(self):
        """A restart in the middle of a try must not repeat it at once."""
        server.process_url(URL)
        self.move(hours=2)
        seen = []

        def captions():
            seen.append(self.items()[0]["pending"])
            return RequestBlocked
        self.captions = captions
        server.pending_sweep()
        self.assertGreater(seen[0]["next_try_at"], datetime.now(server.TZ).isoformat())

    def test_a_restart_in_between_goes_on_from_the_file(self):
        server.process_url(URL)
        saved_at = self.move(hours=2)
        spec = importlib.util.spec_from_file_location("server_after_restart", ROOT / "server.py")
        fresh = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(fresh)
        self.patch(fresh, _try_ollama=server._try_ollama, embed_text=server.embed_text,
                   **{n: getattr(server, n) for n in dir(server) if n.endswith("_FILE")})
        self.captions = [Track()]
        fresh.pending_sweep()
        self.join()
        [card] = self.items()
        self.assertEqual((card["title"], card["saved_at"]), (GOOD["title"], saved_at))


class ScheduleTests(PendingCase):
    def test_the_whole_schedule(self):
        saved = datetime(2026, 12, 26, 18, 0, tzinfo=server.TZ)
        now, hours = saved, []
        while (now := server._next_try(saved, now)) and len(hours) < 100:
            hours.append((now - saved).total_seconds() / 3600)
        self.assertEqual(hours, [1] + list(range(6, 73, 6)) + list(range(96, 337, 24)))

    def test_missed_times_are_not_made_up(self):
        saved = datetime(2026, 12, 26, 18, 0, tzinfo=server.TZ)
        self.assertEqual(server._next_try(saved, saved + timedelta(hours=50)), saved + timedelta(hours=54))

    def test_background_lookups_keep_their_distance_from_any_lookup(self):
        server.process_url(URL)   # a share: looks up at once
        slept, clock = [], [time.monotonic()]
        self.patch(server, YOUTUBE_SPACING_SECONDS=60, time=types.SimpleNamespace(
            monotonic=lambda: clock[0], sleep=lambda s: (slept.append(s), clock.__setitem__(0, clock[0] + s))))
        self.move(hours=2)
        server.pending_sweep()
        self.assertTrue(55 < sum(slept) <= 60.1, slept)
        slept.clear()
        server.process_url(OTHER)   # a new share never waits
        self.assertEqual(slept, [])

    def test_the_sweep_of_failures_keeps_the_distance_too(self):
        server._save_failures({"items": [{"url": u, "error_type": "fetch", "retry_count": 0} for u in (URL, OTHER)]})
        self.oembed = False
        turns = []

        class Stop(BaseException):
            pass
        self.patch(server, _wait_youtube_turn=lambda: turns.append(1),
                   time=types.SimpleNamespace(monotonic=time.monotonic,
                                              sleep=mock.Mock(side_effect=[None, None, None, Stop()])))
        with self.assertRaises(Stop):
            server.retry_loop()
        self.assertEqual((len(turns), len(self.lookups)), (2, 2))


class DeleteAndRetryTests(PendingCase):
    def delete(self, url):
        data = server._load_data()
        data["items"] = [i for i in data["items"] if i["url"] != url]
        server._save_data(data)
        server._dismiss(url)

    def test_a_deleted_pending_card_never_comes_back(self):
        two_h_ago = (datetime.now(server.TZ) - timedelta(hours=2)).isoformat()
        server.INBOX_FILE.write_text(json.dumps({"items": [{"url": SHORT, "received_at": two_h_ago, "authed": True}]}))
        server.process_url(URL)
        self.delete(URL)
        self.captions = [Track()]
        server.pending_sweep()
        self.assertEqual((self.items(), server._reconcile_inbox(), len(self.lookups)), ([], [], 1))

    def test_a_card_deleted_during_the_try_stays_deleted(self):
        server.process_url(URL)
        self.move(hours=2)

        def captions():
            self.delete(URL)
            return [Track()]
        self.captions = captions
        server.pending_sweep()
        self.join()
        self.assertEqual((self.items(), self.failures()), ([], []))

    def test_a_card_deleted_while_its_try_waits_its_turn_stays_deleted(self):
        server.process_url(URL)
        self.captions = [Track()]
        self.patch(server, _wait_youtube_turn=lambda: self.delete(URL))
        server.retry_link(URL)
        self.assertEqual((self.items(), len(self.lookups)), ([], 1))

    def test_a_failure_deleted_while_its_try_waits_its_turn_stays_deleted(self):
        server._record_failure(URL, "fetch", "RetryLater: earlier")

        def delete():
            server._remove_failure(URL)
            server._dismiss(URL)
        self.patch(server, _wait_youtube_turn=delete)
        server.retry_link(URL)
        self.assertEqual((self.items(), self.failures(), self.lookups), ([], [], []))

    def test_a_failure_deleted_while_the_sweep_is_at_another_link_stays_deleted(self):
        server._save_failures({"items": [{"url": u, "error_type": "fetch", "retry_count": 0} for u in (URL, OTHER)]})

        class Stop(BaseException):
            pass

        def captions():
            if len(self.lookups) == 1:   # during the first link's lookup only
                server._remove_failure(OTHER)
                server._dismiss(OTHER)
            return RequestBlocked
        self.captions = captions
        self.patch(server, time=types.SimpleNamespace(
            monotonic=time.monotonic, sleep=mock.Mock(side_effect=[None, None, None, Stop()])))
        with self.assertRaises(Stop):
            server.retry_loop()
        self.assertEqual(([i["url"] for i in self.items()], len(self.lookups)), ([URL], 1))

    def test_a_card_deleted_while_its_page_text_is_summarized_stays_deleted(self):
        server.process_url(URL)

        def ollama(prompt):
            self.delete(URL)
            return json.dumps(GOOD)
        self.patch(server, _try_ollama=ollama)
        answer = server.process_url(URL, content=CAPTIONS)
        self.assertEqual((answer["status"], self.items(), self.failures()), ("failed", [], []))

    def test_a_card_completed_while_its_page_text_is_summarized_is_left_alone(self):
        server.process_url(URL)
        done = {"url": URL, "title": "Done meanwhile", "saved_at": self.items()[0]["saved_at"]}

        def ollama(prompt):
            server._save_data({"items": [done]})
            return json.dumps(GOOD)
        self.patch(server, _try_ollama=ollama)
        self.assertEqual(server.process_url(URL, content=CAPTIONS)["status"], "already_saved")
        self.assertEqual(self.items(), [done])

    def test_a_failure_deleted_during_its_try_stays_deleted(self):
        for captions, oembed in ((RequestBlocked, True), (RequestBlocked, False), ([Track()], True)):
            server._record_failure(URL, "fetch", "RetryLater: earlier")
            self.oembed = oembed

            def answer(captions=captions):
                server._remove_failure(URL)
                server._dismiss(URL)
                return captions
            self.captions = answer
            server.retry_link(URL)
            self.assertEqual((self.items(), self.failures()), ([], []))

    def test_a_new_share_after_a_delete_is_saved(self):
        server.process_url(URL)
        self.delete(URL)
        self.assertEqual(server.process_url(URL)["status"], "saved")
        self.assertEqual(len(self.items()), 1)

    def test_a_delete_is_remembered_before_the_link_goes(self):
        """A try that starts between the two writes must already see it."""
        server.process_url(URL)
        server._record_failure(OTHER, "fetch", "RetryLater: earlier")
        for route, url, writer in (("/delete", URL, "_save_data"), ("/failures/delete", OTHER, "_remove_failure")):
            seen, real = [], getattr(server, writer)

            def write(value, url=url, seen=seen, real=real):
                seen.append(url in server._load_dismissed())
                return real(value)
            body = json.dumps({"url": url}).encode()
            handler = mock.MagicMock(spec=server.Handler)
            handler.path, handler.rfile, handler.wfile = route, io.BytesIO(body), io.BytesIO()
            handler.headers = {"Content-Length": str(len(body)), "Content-Type": "application/json"}
            handler.client_address, handler._authed.return_value = ("127.0.0.1", 1), True
            with mock.patch.object(server, writer, write):
                server.Handler.do_POST(handler)
            self.assertEqual(seen, [True], route)
        self.assertEqual((self.items(), self.failures()), ([], []))

    def test_page_text_completes_a_card_that_appeared_meanwhile(self):
        def ollama(prompt):
            if not self.items():
                server.process_url(URL)   # the phone shares it while the model runs
            return json.dumps(GOOD)
        self.patch(server, _try_ollama=ollama)
        answer = server.process_url(URL, content=CAPTIONS)
        [card] = self.items()
        self.assertEqual((answer["status"], card["title"]), ("saved", GOOD["title"]))
        self.assertNotIn("pending", card)

    def test_a_failed_save_beside_a_new_pending_card_leaves_no_failure(self):
        def ollama(prompt):
            server.process_url(URL)   # the phone shares it while the model runs
            raise OSError("model down")
        self.patch(server, _try_ollama=ollama)
        self.assertEqual(server.process_url(URL, content=CAPTIONS)["status"], "failed")
        self.assertEqual((len(self.items()), self.failures()), (1, []))

    def test_a_failure_left_beside_a_pending_card_goes_at_its_next_try(self):
        server.process_url(URL)
        server._record_failure(URL, "fetch", "RetryLater: left over")
        server.retry_link(URL)
        self.assertEqual((len(self.items()), self.failures()), (1, []))

    def test_a_card_deleted_and_shared_again_during_the_try_is_not_overwritten(self):
        server.process_url(URL)
        self.move(hours=2)
        again = {"url": URL, "title": "The new save", "saved_at": datetime.now(server.TZ).isoformat()}

        def captions():
            server._save_data({"items": [again]})
            return [Track()]
        self.captions = captions
        server.pending_sweep()
        self.assertEqual(self.items(), [again])

    def test_the_retry_button_tries_once_and_keeps_the_schedule(self):
        server.process_url(URL)
        due = self.items()[0]["pending"]["next_try_at"]
        server.retry_link(URL)
        self.assertEqual((len(self.lookups), self.items()[0]["pending"]["next_try_at"]), (2, due))
        self.captions = [Track()]
        server.retry_link(URL)
        self.join()
        self.assertEqual(self.items()[0]["title"], GOOD["title"])

    def test_the_retry_button_after_the_end_is_one_try(self):
        server.process_url(URL)
        self.move(hours=2)
        self.captions = VideoUnavailable
        server.pending_sweep()
        self.captions = RequestBlocked
        server.retry_link(URL)
        [card] = self.items()
        self.assertEqual((len(self.lookups), card["pending"]["next_try_at"], card["pending"]["note"]),
                         (3, None, "No captions could be read."))

    def test_the_retry_button_on_a_failed_link_makes_the_card(self):
        server._record_failure(URL, "fetch", "RetryLater: earlier")
        server.retry_link(URL)
        self.assertEqual((len(self.items()), self.failures()), (1, []))

    def test_taps_while_a_try_of_the_link_runs_are_dropped(self):
        server.process_url(URL)

        def captions():
            server.retry_link(URL)   # a second tap, in the middle of the first
            return RequestBlocked
        self.captions = captions
        server.retry_link(URL)
        self.assertEqual(len(self.lookups), 2)


class ShowTests(PendingCase):
    def test_ask_leaves_a_pending_card_out(self):
        server.process_url(URL)
        server.backfill_embeddings()
        self.assertEqual(server._load_embeddings(), {})
        self.assertEqual(server.answer_question("kitchen tricks")["sources"], [])
        self.patch(server, embed_text=lambda text: None)   # the keyword search
        self.assertEqual(server.answer_question("kitchen tricks")["sources"], [])

    def test_no_url_and_no_title_in_the_log(self):
        server.process_url(URL)
        server.process_url(URL)
        for captions in (RequestBlocked, PoTokenRequired, TranscriptsDisabled, VideoUnavailable, [Track()]):
            self.captions = captions
            server.retry_link(URL)
        self.join()
        text = self.out.getvalue()
        self.assertIn("[pending]", text)
        for piece in ("abcdefghijk", "://", TITLE, CHANNEL):
            self.assertNotIn(piece, text)

    @unittest.skipIf(shutil.which("node") is None, "node is not installed")
    def test_the_card_on_the_page(self):
        self.patch(extractors, _get=lambda url, **k: (json.dumps(
            {"title": "Tricks <b>&", "author_name": "Someone <i>"}), url))
        server.process_url(URL)
        self.move(hours=2)
        page = server.build_html(self.items())
        script = page.split("<script>")[1].split("</script>")[0]
        harness = """
const els = {}; const el = (id) => els[id] || (els[id] = {id, style: {}, dataset: {}, classList: {add(){}, remove(){}},
  addEventListener(){}, textContent: "", innerHTML: ""});
globalThis.document = {getElementById: el, querySelectorAll: () => [], querySelector: () => null};
""" + script + """
const shown = (q) => { currentSearch = q; render(); return el("items-container").innerHTML; };
const first = shown(""); DATA[0].pending.next_try_at = null; DATA[0].pending.note = "No captions could be read.";
console.log(JSON.stringify({waiting: first, ended: shown(""), title: shown("tricks") !== "", channel: shown("someone") !== "",
  video: shown("video") !== "", other: shown("zebra") !== ""}));
"""
        run = subprocess.run(["node", "-"], input=harness, capture_output=True, text=True, timeout=30)
        self.assertEqual(run.returncode, 0, run.stderr)
        got = json.loads(run.stdout)
        self.assertRegex(got["waiting"], r"Summary pending: YouTube blocked the captions\. Next try: \d\d/\d\d \d\d:\d\d\.")
        self.assertIn("Someone &lt;i&gt;", got["waiting"])
        self.assertIn("Tricks &lt;b&gt;&amp;", got["waiting"])
        self.assertIn("No captions could be read.", got["ended"])
        self.assertNotIn("Next try", got["ended"])
        for state in ("waiting", "ended"):
            self.assertIn("retryLink(this)", got[state])
            self.assertNotIn('class="summary"', got[state])
        self.assertEqual([got[k] for k in ("title", "channel", "video", "other")], [True, True, True, False])


if __name__ == "__main__":
    unittest.main()
