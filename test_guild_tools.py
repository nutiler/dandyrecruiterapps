"""Integration checks. No real credentials, network, game client or guild data."""
from dataclasses import replace
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

import guild_tools as t
import guild_relay_worker as worker
from guild_relay_history import HistoryEntry, NO_HISTORY_ID
from guild_relay_reconcile import DiscordPost, ReconcileError, reconcile


GUILD, CHANNEL, APP = ("3"*18, "4"*18, "5"*18)
LINK = f"https://discord.com/channels/{GUILD}/{CHANNEL}"
HOOK, TOKEN = "simulated webhook", "simulated.bot." + "x"*25
REQUEST = t.Request(LINK, APP, "Example Guild", "Example Player", HOOK, TOKEN,
                    catch_up=True, remember=True)


class TestDesktop(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        def mock(target, key, **kw):
            obj = patch.object(target, key, **kw)
            self.addCleanup(obj.stop)
            return obj.start()
        mock(t.bot, "PRIVATE", new=self.folder)
        self.store = mock(t.vault, "remember_validated")
        self.load = mock(t.vault, "load", return_value=TOKEN)
        self.legacy = mock(t.vault, "load_legacy_bot", return_value=TOKEN)
        self.verify = mock(t.guild_sync, "validate_identity", return_value=True)
        self.transport = mock(t, "DiscordTransport")
        self.transport.return_value.verify.return_value = True
        self.stop = threading.Event()

    def test_start_both_pin_scope_and_verify_before_storage(self):
        session = t.prepare(REQUEST, True, True, self.stop)
        self.transport.assert_called_once_with(HOOK, LINK)
        self.verify.assert_called_once_with(TOKEN, GUILD, CHANNEL, APP)
        self.assertEqual(session.ids, (GUILD, CHANNEL))
        self.assertEqual(t.settings(), (LINK, APP))
        self.assertEqual(self.store.call_count, 2)
        cfg = json.loads((self.folder/"config.json").read_text())
        self.assertEqual((cfg["history_days"], cfg["poll_seconds"], cfg["members"]), (60,900,[]))
        for secret in (HOOK, TOKEN):
            self.assertNotIn(secret, str(cfg)+repr(session)+repr(REQUEST))
        with patch.object(t, "run_relay") as start:
            t.relay_loop(session, 123, "Example Player", "Example Guild", True, self.stop, Mock())
            self.assertEqual(start.call_args.args[4], LINK)
            self.assertEqual(start.call_args.kwargs["reader_token"], TOKEN)
            self.assertTrue(start.call_args.kwargs["catch_up"])
        with self.assertRaises(t.SetupError):
            t.prepare(replace(REQUEST, link=LINK.replace(CHANNEL, "9"*18)), False, True, self.stop)
        with self.assertRaises(t.SetupError):
            t.prepare(replace(REQUEST, app_id="9"*18), False, True, self.stop)

    def test_no_shared_secret_or_false_history(self):
        self.verify.return_value = False
        with self.assertRaises(t.SetupError):
            t.prepare(REQUEST, True, True, self.stop)
        self.store.assert_not_called()
        self.assertFalse((self.folder/"config.json").exists())
        self.assertFalse((self.folder/"relay.json").exists())
        self.transport.return_value.verify.return_value = False
        with self.assertRaises(t.SetupError):
            t.prepare(REQUEST, True, False, self.stop)
        self.store.assert_not_called()

    def test_restart_keeps_catchup_and_scope_without_saving_secrets_in_files(self):
        t.prepare(REQUEST, True, True, self.stop)
        saved = t.relay_defaults()
        self.assertEqual(saved, dict(link=LINK, character=REQUEST.character,
                                     guild=REQUEST.guild, catch_up=True))
        self.assertEqual(t.settings(), (LINK, APP))
        self.load.side_effect = lambda kind, key: HOOK if kind == "webhook" else TOKEN
        session = t.prepare(t.Request(**saved, app_id=APP), True, False, self.stop)
        self.assertEqual((session.webhook, session.token), (HOOK, TOKEN))
        for path in self.folder.iterdir():
            for secret in (TOKEN, HOOK):
                self.assertNotIn(secret.encode(), path.read_bytes())
        self.verify.return_value = False
        with self.assertRaisesRegex(t.SetupError, "Message Content"):
            t.prepare(t.Request(**saved, app_id=APP), True, False, self.stop)
        self.assertEqual(t.relay_defaults(), saved)

    def test_live_only_remember_does_not_create_or_move_a_bot_profile(self):
        live = replace(REQUEST, app_id="", catch_up=False)
        t.prepare(live, True, False, self.stop)
        self.assertEqual(t.settings(), (LINK, ""))
        self.assertFalse((self.folder/"config.json").exists())
        with self.assertRaisesRegex(t.SetupError, "another channel"):
            t.prepare(replace(REQUEST, link=LINK.replace(CHANNEL, "8"*18)), False, True, self.stop)
        self.verify.assert_not_called()
        t.prepare(REQUEST, False, True, self.stop)
        self.assertEqual(t.settings(), (LINK, APP))
        self.assertFalse(t.relay_defaults()["catch_up"])

    def test_unknown_relay_file_is_preserved(self):
        path = self.folder/"relay.json"
        path.write_bytes(b'{"other":1}')
        with self.assertRaises(t.SetupError):
            t.prepare(REQUEST, True, False, self.stop)
        self.assertEqual(path.read_bytes(), b'{"other":1}')
        self.transport.assert_not_called()
        self.store.assert_not_called()

    def test_sync_only_and_saved_token_preserve_config(self):
        request = replace(REQUEST, token="", webhook="")
        path = self.folder/"config.json"
        old = dict(guild_id=GUILD,channel_id=CHANNEL,poll_seconds=600,
                   members=[dict(discord_id="7"*18, character="Example Player",opt_in=True)])
        path.write_text(json.dumps(old))
        session = t.prepare(request, False, True, self.stop)
        self.load.assert_called_once_with("bot", APP)
        self.legacy.assert_not_called()
        self.transport.assert_not_called()
        self.store.assert_not_called()
        self.assertEqual(session.webhook, "")
        self.assertEqual(json.loads(path.read_text()), old)

    def test_import_must_be_explicit_and_verified(self):
        request = replace(REQUEST, token="", legacy=True)
        self.verify.side_effect = t.guild_sync.SyncError("Identity mismatch")
        with self.assertRaises(t.guild_sync.SyncError):
            t.prepare(request, False, True, self.stop)
        self.legacy.assert_called_once_with(APP, REQUEST.guild)
        self.store.assert_not_called()
        self.verify.side_effect = None
        t.prepare(request, False, True, self.stop)
        self.store.assert_called_once_with("bot", APP, TOKEN)

    def test_relay_only_no_token_required(self):
        session = t.prepare(replace(REQUEST, app_id="", catch_up=False, remember=False),
                            True, False, self.stop)
        self.verify.assert_not_called()
        self.load.assert_not_called()
        self.store.assert_not_called()
        self.assertEqual(session.token, "")
        self.assertFalse((self.folder/"config.json").exists())
        self.assertFalse((self.folder/"relay.json").exists())

    def test_manual_wake_and_cancellation(self):
        session = t.prepare(REQUEST, False, True, self.stop)
        wake, messages = Mock(), []
        result = dict(total=12, history_days=60, native=2, relay=5, intent=True, poll_seconds=900,
                      linked=1, scored=1)
        wake.wait.side_effect = [None, None]
        def poll(*args):
            if messages.count("Reading the selected channel · 12 posts checked"):
                self.stop.set()
            else:
                args[-1](12)
            return result
        with patch.object(t.guild_sync, "sync", side_effect=poll) as mock:
            t.sync_loop(session, self.stop, wake, messages.append)
        wake.wait.assert_called_once_with(900)
        self.assertEqual(mock.call_count, 2)
        self.assertEqual(messages[-1], "Sync stopped.")
        self.assertNotIn(TOKEN, t.safe_message(RuntimeError(TOKEN)))

    def test_storage_failure_does_not_stop_verified_sync(self):
        self.store.side_effect = t.vault.StoreError("Store unavailable")
        session = t.prepare(REQUEST, False, True, self.stop)
        self.assertIn("could not confirm", session.notice)
        self.assertEqual(session.token, TOKEN)


class TestCapture(unittest.TestCase):
    def test_live_requires_identity_and_drops_redelivery(self):
        feed = worker.LiveFeed("Example Player", "Example Guild")
        beat = worker.Heartbeat("one", "Example Player", "Another Guild", "Realm", True, 0, 1)
        line = worker.Piece("one", 1, 1, 1, "Healer-Realm", "PRIEST", "human", 2, b"one original line")
        feed.ingest(beat, 1)
        self.assertIsNone(feed.ingest(line, 1.1))
        for i in (2, 3):
            feed.ingest(replace(beat, guild="Example Guild", pulse=i), i)
        original = feed.ingest(line, 3.1)
        self.assertEqual(original.sender, "Healer")
        self.assertIsNone(feed.ingest(line, 3.2))

    def test_stable_receipts_exclude_events_and_preserve_historical_time(self):
        at = 1730000000
        receipt = str(((at*1000 - 1420070400000) << 22)+1)
        rows = [HistoryEntry(((at-300+i)*1_000_000,i), "Healer-Realm", "PRIEST", "human", 2, line)
                for i,line in enumerate(["first distinct message", "second distinct message"])]
        groups = list(worker._history_groups(rows, NO_HISTORY_ID, "Realm"))
        self.assertEqual(len(groups), 1)
        live = worker._live_lines(receipt, groups[0][1])
        self.assertEqual(live[0][1], at)
        replay = worker._journal_lines(rows, {r.id:receipt for r in rows}, "Realm")
        self.assertEqual(replay[0][1], at-300)
        self.assertEqual([x[0] for x in live], [x[0] for x in replay])
        event = replace(rows[0], character_class="GUILD_EVENT")
        self.assertEqual(worker._journal_lines([event], {event.id:receipt}, "Realm"), [])
        delivered = {r.id:receipt for r in rows}
        self.assertTrue(all(not group for _,group,_ in worker._history_groups(rows, NO_HISTORY_ID, "Realm", delivered)))

    def test_ambiguous_overlap_never_reposted(self):
        receipt = str(((1730000000*1000 - 1420070400000) << 22)+1)
        posts = [DiscordPost(receipt, "Example", "same line")]
        rows = [((1710000000000000,i), "Example", "same line") for i in (1,2)]
        with self.assertRaises(ReconcileError):
            reconcile(rows, posts)

    def test_storage_error_cannot_repost(self):
        record, status = Mock(side_effect=OSError()), Mock()
        worker._record(record, [("test", 1, "Sender", "sample")], status)
        record.assert_called_once()
        status.assert_called_once()


if __name__ == "__main__":
    unittest.main()
