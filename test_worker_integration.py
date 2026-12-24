"""Drive the worker with synthetic frames, local SQLite and a fake Discord endpoint."""
from collections import deque
from dataclasses import replace
import json
import os
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

import guild_relay_worker as relay
from guild_relay_reconcile import DiscordPost
from guild_relay_spool import LiveSpool, SpoolError


OWNER, GUILD, REALM = "Operator", "Example Guild", "Example"
SESSION = "test-session"
SERVER, CHANNEL = "111", "222"
AT = 1700000000
RECEIPT = str((AT * 1000 - 1420070400000) << 22)
PRIOR = str(int(RECEIPT) - 1)


def beat(pulse):
    return relay.Heartbeat(SESSION, OWNER, GUILD, REALM, True, 0, pulse)


def line(seq, body):
    return relay.Piece(SESSION, seq, 1, 1, "Healer-Example", "PRIEST", "human", 2, body.encode())


def page(*lines):
    keys = [((AT - 100 + i) * 1_000_000, i) for i in range(1, len(lines) + 1)]
    header = relay.HistoryHeader(SESSION, 1, "1:2", keys[0], keys[-1],
                                 relay.NO_HISTORY_ID, keys[-1], len(lines))
    return [header] + [
        relay.HistoryPiece(SESSION, 1, index, 1, 1, key, "Healer-Example",
                           "PRIEST", "human", 2, body.encode())
        for index, (key, body) in enumerate(zip(keys, lines), 1)
    ]


class WorkerIntegration(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, LOCALAPPDATA=tmp.name)
        env.start()
        self.addCleanup(env.stop)
        self.codes = deque()
        self.sent = []
        self.payloads = []
        self.scored = []

    def spool(self):
        return LiveSpool.open(SERVER, CHANNEL, OWNER, GUILD, REALM)

    def request(self, url, method, payload):
        if method == "GET":
            response = dict(type=1, id="333", guild_id=SERVER, channel_id=CHANNEL)
            return 200, {}, json.dumps(response).encode()
        message = json.loads(payload)
        self.sent.append(message["embeds"][0]["description"])
        code = self.codes.popleft() if self.codes else 200
        response = dict(id=str(int(RECEIPT) + len(self.payloads)), channel_id=CHANNEL, retry_after=0.1)
        if code == 200:
            self.payloads.append(message)
        return code, {}, json.dumps(response).encode()

    def drive(self, frames, until, *, history=False, posts=(), record=None):
        stop = threading.Event()
        status = []
        frames = deque([beat(1), beat(2), *frames])
        panel = Mock()
        panel.open.return_value = panel
        panel.read.side_effect = lambda: frames.popleft() if frames else beat(3)
        panel.foreground.return_value = True

        def report(message):
            status.append(message)
            if message.startswith(until):
                stop.set()

        watchdog = threading.Timer(5, stop.set)
        watchdog.start()
        try:
            with (patch.object(relay, "WindowsPanel", return_value=panel),
                  patch.object(relay, "decode_panel", side_effect=lambda frame: frame),
                  patch.object(relay, "POLL_SECONDS", 0.005),
                  patch.object(relay, "GROUP_SECONDS", 0.02),
                  patch.object(relay.request, "build_opener"),
                  patch.object(relay.DiscordTransport, "_call", side_effect=self.request),
                  patch.object(relay.DiscordHistoryReader, "read", return_value=posts)):
                relay.run_relay("https://discord.com/api/" + "webhooks/333/" + "x" * 24, 1,
                                OWNER, GUILD, f"https://discord.com/channels/{SERVER}/{CHANNEL}",
                                stop, report, catch_up=history, reader_token="test" * 6,
                                record=record or self.scored.extend)
        finally:
            watchdog.cancel()
        self.assertTrue(any(message.startswith(until) for message in status), status)
        panel.close.assert_called_once()
        return status

    def test_known_rejection_can_resume_after_restart_and_retry_rate_limit(self):
        self.codes.extend([403, 429, 200])
        self.drive([line(1, "captured guild line")], "Stopped. Discord rejected")
        self.assertFalse(self.scored)
        with self.spool() as spool:
            self.assertEqual(len(spool.queued_rows()), 1)
        self.drive([], "Live. Discord confirmed")
        self.assertEqual(self.sent, ["captured guild line"] * 3)
        self.assertEqual(self.scored, [(RECEIPT + "/0", AT, "Healer", "captured guild line")])
        with self.spool() as spool:
            self.assertFalse(spool.has_undelivered())

    def test_ambiguous_delivery_blocks_live_and_history_without_scoring(self):
        self.codes.append(503)
        self.drive([line(1, "unknown outcome")], "Stopped. Discord delivery could not be confirmed")
        self.drive([], "Stopped. A previous live Discord post")
        self.drive(page("unknown outcome"), "Stopped. The local Live-only queue", history=True)
        self.assertEqual(self.sent, ["unknown outcome"])
        self.assertFalse(self.scored)

    def test_scoring_error_does_not_requeue_confirmed_delivery(self):
        failed = Mock(side_effect=OSError("private failure details"))
        status = self.drive([line(1, "single delivery")], "Live. Discord confirmed", record=failed)
        failed.assert_called_once()
        self.assertIn("Local activity storage needs attention", " ".join(status))
        self.assertNotIn("private failure details", " ".join(status))
        with self.spool() as spool:
            self.assertFalse(spool.has_undelivered())
            item = relay.formatter().Entry(1, "Healer", "single delivery", "PRIEST", "human", 2)
            self.assertFalse(spool.record(SESSION, item))
            with self.assertRaises(SpoolError):
                spool.record(SESSION, relay.formatter().Entry(1, "Healer", "changed", "PRIEST", "human", 2))

    def test_catch_up_records_existing_and_missing_rows_with_stable_ids(self):
        frames = page("already present", "first missed", "second missed")
        posts = [DiscordPost(PRIOR, "Healer", "already present")]
        self.drive(frames, "Live. Compared", history=True, posts=posts)
        self.assertEqual(self.sent, ["first missed second missed"])
        events = [(PRIOR + "/0", AT - 99, "Healer", "already present"),
                  (RECEIPT + "/0", AT - 98, "Healer", "first missed"),
                  (RECEIPT + "/1", AT - 97, "Healer", "second missed")]
        self.assertEqual(self.scored, events)
        self.scored.clear()
        posts.append(DiscordPost(RECEIPT, "Healer", self.sent[0]))
        self.drive(frames, "Live. Compared", history=True, posts=posts)
        self.assertEqual(self.sent, ["first missed second missed"])
        self.assertEqual(self.scored, events)

    def test_unsupported_or_incomplete_capture_never_goes_live(self):
        with (patch.object(relay, "HISTORY_WAIT_SECONDS", 0.05),
              patch.object(relay, "HISTORY_STALL_SECONDS", 0.05)):
            absent = self.drive([], "WoW guild history is unavailable", history=True)
            missing = self.drive(page("incomplete")[:1], "Guild history transfer stalled", history=True)
        self.assertFalse(any(s.startswith("Live.") for s in absent + missing))
        self.assertFalse(self.sent)
        self.assertFalse(self.scored)

    def test_priest_and_membership_posts_are_silent_and_only_chat_earns_activity(self):
        frames = page("welcome a new guild member", "New Member joined the guild.")
        frames[-1] = replace(frames[-1], sender="Guild", character_class="GUILD_EVENT")
        self.drive(frames, "Live. Compared", history=True)
        priest, event = self.payloads
        # Pure white is rendered as gray by Discord. Preserve the Apps accent.
        self.assertEqual(priest["embeds"][0]["color"], 0xFFFFFD)
        self.assertTrue(event["avatar_url"].endswith("/inv_misc_flower_02.jpg"))
        for post in self.payloads:
            self.assertEqual(post["flags"], 1 << 12)
            self.assertEqual(post["allowed_mentions"]["parse"], [])
            self.assertNotIn("footer", post["embeds"][0])
        self.assertEqual(self.scored, [(RECEIPT + "/0", AT - 99, "Healer", "welcome a new guild member")])


if __name__ == "__main__":
    unittest.main()
