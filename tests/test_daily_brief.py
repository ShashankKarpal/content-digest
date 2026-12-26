"""Unit tests for the slim morning brief (decision 14, 2026-10) and its
host-health line.

No network and no SMTP: send_email is replaced by a recorder and every data
file daily_brief.py names points into a temp folder.
Run: python3 -m unittest tests.test_daily_brief
"""

import json
import ssl
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import daily_brief as db  # noqa: E402

TZ = timezone(timedelta(hours=4))
NOW = datetime(2026, 9, 7, 7, 0, tzinfo=TZ)
LONG = ("This post explains how a small team moved their build from one machine to a fleet "
        "of runners, what it cost, which three mistakes they made on the way, and the one "
        "setting that halved their queue time. It ends with a checklist.")


def _item(url, saved_days_ago=30, **fields):
    it = {"url": url, "title": url, "category": "Work", "state": "",
          "saved_at": (NOW - timedelta(days=saved_days_ago)).isoformat()}
    it.update(fields)
    return it


class SmtpTlsTests(unittest.TestCase):
    """The Gmail login must run over TLS that checks the server certificate:
    smtplib's default context verifies nothing, which would hand the app
    password to anyone who can intercept the connection."""

    def test_send_email_verifies_the_server_certificate(self):
        config = {"smtp_user": "sender@example.invalid", "recipient": "reader@example.invalid",
                  "smtp_password": "abcd efgh"}
        with mock.patch.object(db.smtplib, "SMTP_SSL") as smtp:
            db.send_email(config, "subject", "<p>body</p>")
        smtp.assert_called_once()
        kwargs = smtp.call_args.kwargs
        context = kwargs.get("context")
        self.assertIsInstance(context, ssl.SSLContext)
        self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(context.check_hostname)
        self.assertGreater(context.cert_store_stats()["x509_ca"], 0, "no trusted root certificates loaded")
        self.assertTrue(kwargs.get("timeout"), "a stalled connection must not hang the job")


class SlimBodyTests(unittest.TestCase):
    def test_two_lines_cuts_at_a_word_boundary(self):
        self.assertEqual(db.two_lines("Short summary."), "Short summary.")
        cut = db.two_lines(LONG)
        self.assertTrue(cut.endswith("..."))
        self.assertLessEqual(len(cut), db.SUMMARY_CHARS + 3)
        self.assertTrue(LONG.startswith(cut[:-3]))
        self.assertNotIn("  ", db.two_lines("a\n\nb   c"))

    def test_card_has_title_link_category_and_two_line_summary_only(self):
        item = {"url": "https://example.org/build", "title": "Fleet builds", "category": "Learning",
                "summary": LONG, "action_points": ["Do the thing"], "tags": ["ci", "fleet"],
                "relevance": 5, "state": "revisit", "saved_at": NOW.isoformat()}
        body = db.format_email_body([item], NOW)
        self.assertIn('href="https://example.org/build"', body)
        self.assertIn("Fleet builds", body)
        self.assertIn("Learning", body)
        self.assertIn(db.two_lines(LONG), body)
        for gone in ("Do the thing", "Action Pointers", ">ci<", "REVISIT LATER", "Read Article",
                     "&#9679;", "Top tags", "/triage", "FROM YOUR BACKLOG", "aged out", "Loop this week"):
            self.assertNotIn(gone, body)

    def test_titles_and_links_are_escaped(self):
        item = {"url": "javascript:alert(1)", "title": "<script>x</script>", "category": "Ideas",
                "summary": "s", "saved_at": NOW.isoformat()}
        body = db.format_email_body([item], NOW)
        self.assertNotIn("<script>x", body)
        self.assertNotIn("javascript:", body)

    def test_newest_save_comes_first(self):
        a = _item("https://a", saved_days_ago=0.5, title="older")
        b = _item("https://b", saved_days_ago=0.1, title="newer")
        body = db.format_email_body([a, b], NOW)
        self.assertLess(body.index("newer"), body.index("older"))


class MainCase(unittest.TestCase):
    """main() end to end with SMTP replaced: one recent save, many old ones."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = Path(self.tmp.name)
        self._saved = {}
        for name in dir(db):
            value = getattr(db, name)
            if name.endswith("_FILE") and isinstance(value, Path):
                self._saved[name] = value
                setattr(db, name, d / value.name)
        self.dir = d
        now = datetime.now(TZ)
        items = [{"url": "https://example.org/new", "title": "New one", "category": "Work",
                  "summary": "Fresh.", "state": "", "relevance": 3,
                  "saved_at": (now - timedelta(hours=2)).isoformat()}]
        items += [{"url": f"https://example.org/old/{n}", "title": f"Old {n}", "category": c,
                   "summary": "Old.", "state": "", "relevance": 5,
                   "saved_at": (now - timedelta(days=40 + n)).isoformat()}
                  for n, c in enumerate(["Work", "Ideas", "News", "Learning"])]
        db.KNOWLEDGE_FILE.write_text(json.dumps({"items": items}))
        db.CONFIG_FILE.write_text(json.dumps({"smtp_user": "u@example.org", "smtp_password": "p",
                                              "recipient": "r@example.org",
                                              "server_base": "http://127.0.0.1:7778"}))
        (d / "secrets.json").write_text(json.dumps({"auth_token": "t" * 40}))
        db.CLIENTS_FILE.write_text(json.dumps({"shortcut": now.isoformat()}))
        self.sent = []

    def tearDown(self):
        for name, value in self._saved.items():
            setattr(db, name, value)
        self.tmp.cleanup()

    def run_main(self, *args):
        with mock.patch.object(db, "send_email", side_effect=lambda c, s, b: self.sent.append((s, b))), \
                mock.patch.object(sys, "argv", ["daily_brief.py", *args]):
            return db.main()


class MainTests(MainCase):
    def test_brief_is_only_the_new_save(self):
        self.assertEqual(self.run_main(), 0)
        self.assertEqual(len(self.sent), 1)
        subject, body = self.sent[0]
        self.assertTrue(subject.endswith(": 1 save"), subject)
        self.assertIn("New one", body)
        for n in range(4):
            self.assertNotIn(f"Old {n}", body, "a backlog item was resurfaced")
        self.assertNotIn("/triage", body)
        self.assertNotIn("FROM YOUR BACKLOG", body)

    def test_no_fatigue_ledger_is_written(self):
        self.run_main()
        self.assertFalse((self.dir / "resurface.json").exists(), "the retired fatigue ledger was written")
        self.assertFalse((self.dir / "loopcheck-history.txt").exists())

    def test_weekly_flag_sends_nothing(self):
        self.assertEqual(self.run_main("--weekly"), 0)
        self.assertEqual(self.sent, [])

    def test_dry_run_sends_nothing_and_renders(self):
        self.assertEqual(self.run_main("--dry-run"), 0)
        self.assertEqual(self.sent, [])
        self.assertIn("New one", db.LAST_RENDER_FILE.read_text())


class PendingCardTests(MainCase):
    """A YouTube card waiting for its captions (2026-12-26): in the brief as
    pending after it is saved, and once more when its summary arrives."""

    NOTE = "Summary pending: YouTube blocked the captions."

    def card(self, saved_hours_ago, **fields):
        now = datetime.now(TZ)
        item = {"url": "https://www.youtube.com/watch?v=abcdefghijk", "title": "A clip", "category": "Video",
                "channel": "Someone", "summary": "", "state": "",
                "saved_at": (now - timedelta(hours=saved_hours_ago)).isoformat(), **fields}
        data = {"items": [item] + db.load_knowledge()["items"]}
        db.KNOWLEDGE_FILE.write_text(json.dumps(data))

    def brief(self):
        self.assertEqual(self.run_main(), 0)
        return self.sent[-1]

    def test_a_pending_card_is_shown_as_pending(self):
        self.card(3, pending={"note": self.NOTE, "next_try_at": None})
        subject, body = self.brief()
        self.assertTrue(subject.endswith(": 2 saves"), subject)
        self.assertIn("A clip", body)
        self.assertIn(self.NOTE, body)

    def test_an_old_card_still_pending_is_not_repeated(self):
        self.card(40, pending={"note": self.NOTE, "next_try_at": None})
        self.assertNotIn("A clip", self.brief()[1])

    def test_a_summary_that_arrives_later_is_shown_once_more_and_is_no_new_save(self):
        ago = (datetime.now(TZ) - timedelta(hours=4)).isoformat()
        self.card(40, summary="How to do it.", category="Learning", summarized_at=ago)
        subject, body = self.brief()
        self.assertTrue(subject.endswith(": 1 save, 1 summary ready"), subject)
        self.assertIn("How to do it.", body)
        self.assertIn("Learning, summary now ready", body)
        self.assertIn("1 new save in the last 24 hours, 1 summary ready", body)

    def test_a_summary_alone_is_worth_a_brief(self):
        db.KNOWLEDGE_FILE.write_text(json.dumps({"items": []}))
        ago = (datetime.now(TZ) - timedelta(hours=4)).isoformat()
        self.card(40, summary="How to do it.", summarized_at=ago)
        subject, body = self.brief()
        self.assertTrue(subject.endswith(": no new saves, 1 summary ready"), subject)
        self.assertIn("How to do it.", body)

    def test_a_card_saved_and_completed_the_same_day_is_a_plain_save(self):
        ago = (datetime.now(TZ) - timedelta(hours=1)).isoformat()
        self.card(3, summary="How to do it.", summarized_at=ago)
        subject, body = self.brief()
        self.assertTrue(subject.endswith(": 2 saves"), subject)
        self.assertNotIn("summary now ready", body)


class SendRetryTests(MainCase):
    """One more try after 5 minutes, only when the mail server failed before
    the email was handed over (2026-12-26). After that point a second try
    could deliver the brief twice."""

    def run_smtp(self, *servers):
        """main() against these SMTP connections, one per try; a connection is
        an error raised on connect, or a mock."""
        self.slept = []
        with mock.patch.object(db.smtplib, "SMTP_SSL", side_effect=list(servers)) as self.smtp, \
                mock.patch.object(db.time, "sleep", self.slept.append), \
                mock.patch.object(sys, "argv", ["daily_brief.py"]):
            return db.main()

    @staticmethod
    def connection(**errors):
        server = mock.MagicMock()
        server.__enter__.return_value = server
        server.__exit__.return_value = False
        for method, error in errors.items():
            getattr(server, method).side_effect = error
        return server

    def test_a_connection_that_fails_is_tried_once_more_after_five_minutes(self):
        gone = db.smtplib.SMTPServerDisconnected("Connection unexpectedly closed: The read operation timed out")
        good = self.connection()
        self.assertEqual(self.run_smtp(gone, good), 0)
        self.assertEqual(self.slept, [300])
        good.send_message.assert_called_once()
        self.assertTrue(db.BRIEF_SENT_FILE.exists())
        self.assertNotIn("ERROR", db.LOG_FILE.read_text())

    def test_a_sign_in_that_fails_is_tried_once_more(self):
        first = self.connection(login=db.smtplib.SMTPServerDisconnected("timed out"))
        self.assertEqual(self.run_smtp(first, self.connection()), 0)
        first.send_message.assert_not_called()

    def test_two_failures_are_an_error_as_before(self):
        gone = [db.smtplib.SMTPServerDisconnected("timed out"), TimeoutError("timed out")]
        self.assertEqual(self.run_smtp(*gone), 1)
        self.assertEqual((self.slept, self.smtp.call_count), ([300], 2))
        self.assertIn("ERROR: TimeoutError: timed out", db.LOG_FILE.read_text())
        self.assertFalse(db.BRIEF_SENT_FILE.exists())

    def test_a_failure_once_the_email_is_handed_over_is_never_tried_again(self):
        first = self.connection(send_message=db.smtplib.SMTPServerDisconnected("timed out"))
        self.assertEqual(self.run_smtp(first, self.connection()), 1)
        self.assertEqual((self.slept, self.smtp.call_count), ([], 1))
        self.assertIn("ERROR: SMTPServerDisconnected: timed out", db.LOG_FILE.read_text())

    def test_a_goodbye_that_fails_after_the_email_is_never_tried_again(self):
        first = self.connection(__exit__=db.smtplib.SMTPResponseException(451, b"no"))
        self.assertEqual(self.run_smtp(first, self.connection()), 1)
        self.assertEqual(self.smtp.call_count, 1)

    def test_a_missing_setting_is_not_tried_again(self):
        db.CONFIG_FILE.write_text(json.dumps({"smtp_user": "u@example.org"}))
        self.assertEqual(self.run_smtp(self.connection()), 1)
        self.assertEqual((self.slept, self.smtp.call_count), ([], 0))


class HostHealthTests(unittest.TestCase):
    def test_healthy_when_save_and_contact_are_recent(self):
        items = [_item("https://a", saved_days_ago=1)]
        clients = {"extension": (NOW - timedelta(hours=5)).isoformat()}
        hh = db.host_health(items, clients, NOW)
        self.assertFalse(hh["stale"])
        self.assertEqual(hh["contact_gap_hours"], 5)
        self.assertEqual(db.format_host_health_line(hh), "")

    def test_stale_when_no_contact_for_48h(self):
        items = [_item("https://a", saved_days_ago=1)]
        clients = {"mac-client": (NOW - timedelta(hours=49)).isoformat()}
        hh = db.host_health(items, clients, NOW)
        self.assertTrue(hh["stale"])
        line = db.format_host_health_line(hh)
        self.assertIn("Host health", line)
        self.assertIn("49", line)

    def test_stale_when_no_save_for_48h_even_with_contact(self):
        items = [_item("https://a", saved_days_ago=3)]
        clients = {"extension": NOW.isoformat()}
        hh = db.host_health(items, clients, NOW)
        self.assertTrue(hh["stale"])
        self.assertEqual(hh["save_gap_hours"], 72)

    def test_missing_clients_file_is_never_seen(self):
        hh = db.host_health([], {}, NOW)
        self.assertIsNone(hh["last_contact_at"])
        self.assertTrue(hh["stale"])
        self.assertIn("never", db.format_host_health_line(hh))

    def test_health_line_rides_the_brief_when_stale(self):
        hh = db.host_health([_item("https://a", saved_days_ago=3)], {}, NOW)
        line = db.format_host_health_line(hh)
        self.assertIn(line, db.format_email_body([_item("https://b", saved_days_ago=0)], NOW, line))
        self.assertIn(line, db.format_empty_email_body(NOW, 10, line))


if __name__ == "__main__":
    unittest.main()
