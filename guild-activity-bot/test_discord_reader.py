"""Synthetic SQLite and mock HTTP tests. Never access tokens or Discord."""
import json
from contextvars import Context
import sqlite3
import unittest
from unittest.mock import Mock, patch

import discord_reader as dr
from activity_text import features

SERVER_ID = "333333333333333333"
CHANNEL_ID = "444444444444444444"
CHANNEL_PATH = "/channels/" + CHANNEL_ID
NOW = 1_790_000_000
DAY = 86400
MEMBER = "111111111111111111"
OTHER = "222222222222222222"
TEXT = "A synthetic game message for testing"
TOKEN = "test-token-only"


def msg(age, uid=MEMBER, text=TEXT, **extra):
    mid = str(((NOW - age) * 1000 - 1420070400000) << 22)
    return {"id": mid, "channel_id": CHANNEL_ID, "type": 0,
            "content": text, "author": {"id": uid}, **extra}


class Reader(unittest.TestCase):
    def setUp(self):
        dr.configure(SERVER_ID, CHANNEL_ID)
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        for name, value in (("time.time", NOW), ("time.sleep", None)):
            p = patch("discord_reader." + name, return_value=value)
            p.start()
            self.addCleanup(p.stop)
        block = patch("discord_reader.http.client.HTTPSConnection",
                      side_effect=AssertionError("Unexpected live request"))
        block.start()
        self.addCleanup(block.stop)
        self.app = {"flags_new": str(1 << 19)}
        self.channel = {"id": CHANNEL_ID, "guild_id": SERVER_ID, "type": 0}

    def run_sync(self, *pages, members=(MEMBER,), full=False, since=None):
        with patch.object(dr, "_get", side_effect=[self.app, self.channel, *pages]) as get:
            result = dr.sync(self.db, TOKEN, member_ids=members, full=full, since=since)
            self.paths = [call.args[1] for call in get.call_args_list]
        return result

    def rows(self):
        return list(dr.iter_discord(self.db))

    def test_configure_and_cache_scope(self):
        for bad in ("", "0", "not-an-id", "1?x=y", str(2**64), SERVER_ID):
            with self.assertRaises(dr.DiscordError):
                dr.configure(SERVER_ID, bad)
        with self.assertRaisesRegex(dr.DiscordError, "configure"):
            Context().run(dr.stats, self.db)
        with self.assertRaisesRegex(dr.DiscordError, "configure"):
            dr.stats(self.db)
        dr.configure(SERVER_ID, CHANNEL_ID)
        self.run_sync([msg(5), msg(31*DAY)])
        for target in [(SERVER_ID,"555555555555555555"),("555555555555555555",CHANNEL_ID)]:
            dr.configure(*target)
            for attempt in [self.rows, lambda: dr.stats(self.db), lambda: dr.prune(self.db, set())]:
                with self.assertRaisesRegex(dr.DiscordError, "different target"):
                    attempt()
        dr.configure(SERVER_ID, CHANNEL_ID)
        self.db.execute("PRAGMA query_only=ON")
        self.assertEqual(dr.stats(self.db)["guild_id"], SERVER_ID)
        self.assertEqual(dr.stats(self.db)["channel_id"], CHANNEL_ID)
        self.assertEqual(len(self.rows()), 1)

    def test_token_from_mocked_process_only(self):
        with patch.object(dr, "os") as env:
            env.environ = {"DISCORD_BOT_TOKEN": TOKEN}
            self.assertEqual(dr.read_token(), TOKEN)

    def test_window_is_per_worker_and_rolls_at_utc_midnight(self):
        dr.configure(SERVER_ID, CHANNEL_ID, history_days=60)
        self.assertEqual(Context().run(dr.history_days), 30)
        self.assertEqual(dr.history_days(), 60)
        midnight = NOW // DAY * DAY
        self.assertEqual(dr.window_start(midnight-1), midnight-60*DAY)
        self.assertEqual(dr.window_start(midnight), midnight-59*DAY)
        first = NOW - dr.window_start(NOW)
        self.run_sync([msg(1), msg(42*DAY), msg(first), msg(first+1)])
        self.assertEqual([r["at"] for r in self.rows()], [midnight-59*DAY, NOW-42*DAY, NOW-1])
        dr.configure(SERVER_ID, CHANNEL_ID)
        dr.prune(self.db, {MEMBER})
        self.assertEqual(dr.history_days(), 30)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM discord_messages").fetchone()[0], 1)

    def test_changed_window_discards_stale_checkpoint_and_fetches_all_dates(self):
        self.run_sync([msg(1), msg(40*DAY)])
        with self.assertRaises(dr.DiscordError):
            self.run_sync([msg(10)], dr.DiscordError("offline"))
        self.assertTrue(dr.stats(self.db)["in_progress"])
        dr.configure(SERVER_ID, CHANNEL_ID, history_days=60)
        result = self.run_sync([msg(2), msg(40*DAY)], [msg(41*DAY), msg(60*DAY)])
        self.assertNotIn("before=", self.paths[2])
        self.assertEqual(result["messages"], 3)
        self.assertEqual(result["pages"], 2)
        self.assertEqual(result["last_full"], NOW)
        self.assertFalse(result["in_progress"])
        # A subsequent short pass must retain older rows without double counting.
        self.run_sync([msg(2), msg(40*DAY)])
        self.assertEqual([r["at"] for r in self.rows()], [NOW-41*DAY, NOW-40*DAY, NOW-2])

    def test_empty_db_no_side_effects(self):
        self.assertEqual(self.rows(), [])
        self.assertIsNone(dr.stats(self.db)["last_sync"])
        self.assertEqual(self.db.execute("SELECT count(*) FROM sqlite_master").fetchone()[0], 0)
        with self.assertRaises(dr.DiscordError):
            self.run_sync([])
        self.assertIsNone(dr.stats(self.db)["last_sync"])

    def test_only_opted_in_natives_no_plaintext(self):
        result = self.run_sync([
            msg(1), msg(2, bot=True, author={"id": MEMBER, "bot": True}),
            msg(3, webhook_id="1234"), msg(4, OTHER), msg(5, type=19),
            msg(6, text=""), msg(7, type=7), msg(8, application_id="1234"),
            msg(9, flags=1 << 14), msg(10, flags=2), msg(11, message_snapshots=[{}]),
            msg(12, text="/skip this"), msg(30*DAY+1)
        ])
        self.assertEqual(result["messages"], 3)
        self.assertEqual(result["scanned"], 13)
        self.assertEqual(result["authors"], 1)
        self.assertEqual(result["last_full"], NOW)
        self.assertFalse(self.rows()[0]["quality"])
        self.assertEqual(self.rows()[-1], dict(id=msg(1)["id"], author=MEMBER, source="discord",
                                              at=NOW-1, **features(TEXT)))
        dump = "\n".join(self.db.iterdump())
        for hidden in [TOKEN, TEXT, OTHER]:
            self.assertNotIn(hidden, dump)

    def test_full_incremental_and_reconciliation(self):
        first = [msg(i) for i in range(1, 101)]
        self.run_sync(first, [msg(3*DAY)], [], [first[0]])
        self.assertTrue(self.paths[3].endswith("&before=" + first[-1]["id"]))
        self.assertEqual(len(self.rows()), 101)
        edited = msg(8, text="A replacement for the original text")
        self.run_sync([edited, msg(3*DAY)])
        self.assertEqual([r["at"] for r in self.rows()], [NOW-3*DAY, NOW-8])
        self.assertEqual(self.rows()[1]["fingerprint"], features(edited["content"])["fingerprint"])
        self.run_sync([edited, msg(3*DAY)])
        self.assertEqual(len(self.rows()), 2)
        self.run_sync([edited, msg(31*DAY)], full=True)
        self.assertEqual(len(self.rows()), 1)

    def test_interrupted_scan_resumes_and_checks_for_recent_arrivals(self):
        self.run_sync([msg(18), msg(31*DAY)])
        with self.assertRaises(dr.DiscordError):
            self.run_sync([msg(4)], dr.DiscordError("offline"), full=True)
        self.assertEqual(self.rows()[0]["at"], NOW-18)
        self.assertTrue(dr.stats(self.db)["in_progress"])
        result = self.run_sync([msg(6), msg(31*DAY)], self.app, self.channel,
                               [msg(1), msg(4), msg(6), msg(31*DAY)])
        self.assertTrue(self.paths[2].endswith("&before=" + msg(4)["id"]))
        self.assertFalse(result["in_progress"])
        self.assertEqual(result["messages"], 3)

    def test_revoke_without_network_clears_staging_and_published(self):
        self.run_sync([msg(1), msg(31*DAY)])
        with self.assertRaises(dr.DiscordError):
            self.run_sync([msg(2)], dr.DiscordError("offline"))
        with patch.object(dr, "_get", side_effect=AssertionError("network access")):
            dr.sync(self.db, "", member_ids=set())
        self.assertEqual(self.rows(), [])
        self.assertNotIn(MEMBER, "\n".join(self.db.iterdump()))
        self.assertFalse(dr.stats(self.db)["in_progress"])

    def test_membership_change_gets_full_window_and_prunes_revoked_data(self):
        self.db.row_factory = sqlite3.Row
        self.run_sync([msg(4), msg(31*DAY)])
        self.run_sync([msg(3*DAY, OTHER)], [msg(4*DAY, OTHER), msg(31*DAY)], members={OTHER})
        self.assertEqual([r["author"] for r in self.rows()], [OTHER, OTHER])
        self.assertNotIn(MEMBER, "\n".join(self.db.iterdump()))
        dr.prune(self.db, {OTHER}, NOW-3*DAY)
        self.assertEqual(len(self.rows()), 1)

    def test_malformed_page_does_not_replace_last_complete_scan(self):
        self.run_sync([msg(5), msg(31*DAY)])
        for bad in ([], {}, [{}], [msg(1, id="xx")], [msg(1, channel_id="123")],
                    [msg(2), msg(1)], [msg(1, author={})], [msg(1, content=None)],
                    [msg(2, guild_id="123")], [msg(1), msg(1)]):
            with self.assertRaises(dr.DiscordError):
                self.run_sync(bad)
            self.assertEqual([r["id"] for r in self.rows()], [msg(5)["id"]])
        with self.assertRaises(dr.DiscordError):
            self.run_sync([msg(1)], [msg(1)])
        with self.assertRaises(dr.DiscordError):
            self.run_sync([], [])
        self.assertEqual(len(self.rows()), 1)

    def test_missing_channel_and_intent(self):
        self.channel["guild_id"] = "123"
        with self.assertRaisesRegex(dr.DiscordError, "identity mismatch"):
            self.run_sync()
        self.app = {"flags": 0}
        with self.assertRaisesRegex(dr.DiscordError, "Message Content Intent"):
            self.run_sync()

    def test_bot_only_prompt_and_limits(self):
        with self.assertRaises(dr.DiscordError):
            dr.sync(self.db, "https://example.invalid/", member_ids={MEMBER})
        with patch.object(dr, "os") as env, patch.object(dr, "sys") as system:
            env.environ = {}
            system.stdin.isatty.return_value = False
            with self.assertRaises(dr.DiscordError):
                dr.read_token()
        with self.assertRaises(dr.DiscordError):
            dr._seconds(float("nan"))

    def test_rate_limit_and_no_redirect(self):
        def response(status, body):
            obj = Mock(status=status)
            obj.read.return_value = json.dumps(body).encode()
            obj.getheader.return_value = None
            return obj
        with patch.object(dr.http.client, "HTTPSConnection") as https:
            conn = https.return_value
            conn.getresponse.side_effect = [response(429, {"retry_after": 1.2}),
                                            response(200, self.channel), response(302, {"error": TOKEN})]
            self.assertEqual(dr._get(TOKEN, CHANNEL_PATH), self.channel)
            dr.time.sleep.assert_called_once_with(1.3)
            with self.assertRaises(dr.DiscordError) as failure:
                dr._get(TOKEN, CHANNEL_PATH)
            self.assertNotIn(TOKEN, str(failure.exception))
            self.assertEqual(conn.request.call_count, 3)
            self.assertTrue(all(c.args[0] == "GET" for c in conn.request.call_args_list))
            self.assertTrue(all(c.args[0] == "discord.com" for c in https.call_args_list))


if __name__ == "__main__":
    unittest.main()
