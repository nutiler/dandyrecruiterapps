"""Exercise the shared XP ledger using local receipts and synthetic Discord pages."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import bot
import discord_reader as reader
import game_activity as game
from test_discord_reader import CHANNEL_ID, DAY, MEMBER, NOW, OTHER, SERVER_ID, msg


TARGET = SERVER_ID, CHANNEL_ID
NAME = "Example Player"
BODY = "Synthetic guild conversation for a combined scoring test"


def receipt(key, age, body=BODY, sender=NAME):
    return key, NOW - age, sender, body


class CombinedActivity(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.path = self.root / "config.json"
        self.database = self.root / "activity.sqlite3"
        self.member = dict(discord_id=MEMBER, character=NAME, opt_in=True, wow_opt_in=True)
        self.settings = dict(guild_id=SERVER_ID, channel_id=CHANNEL_ID, history_days=60,
                             poll_seconds=900, members=[self.member])
        for mock in (patch("time.time", return_value=NOW),
                     patch("discord_reader.http.client.HTTPSConnection", side_effect=AssertionError("Live call"))):
            mock.start()
            self.addCleanup(mock.stop)
        self.save()

    def save(self):
        self.path.write_text(json.dumps(self.settings), encoding="utf-8")

    def record(self, *lines):
        return game.record(self.root, TARGET, lines)

    def sync(self, *posts):
        # Page from newest to oldest and include a final out-of-window boundary.
        page = sorted(posts, key=lambda m: int(m["id"]), reverse=True) + [msg(61 * DAY)]
        responses = [dict(flags=1 << 18), dict(guild_id=SERVER_ID, id=CHANNEL_ID, type=0), page]
        _, names = bot.configuration(self.path)
        with closing(sqlite3.connect(self.database)) as db, patch.object(reader, "_get", side_effect=responses):
            reader.sync(db, "offline", member_ids=set(names))

    def board(self):
        with closing(sqlite3.connect(self.database)) as db:
            bot.refresh(self.root, self.path, db)
        return json.loads((self.root / "standings.json").read_text(encoding="utf-8"))["rows"]

    def test_shared_cooldown_in_both_directions(self):
        self.record(receipt("a", 700), receipt("b", 521, "Game line too soon"),
                    receipt("c", 520, "Game line on the boundary"))
        self.sync(msg(611, text="Discord line too soon"), msg(610, text="Discord line on the boundary"))
        expected = [dict(character=NAME, xp=30, level=0, days=1)]
        self.assertEqual(self.board(), expected)
        self.assertEqual(self.board(), expected)

    def test_daily_limit_is_shared(self):
        self.record(*(receipt(str(i), i * 180, f"Game discussion {i}") for i in range(12)))
        self.sync(*(msg(i * 180 + 90, text=f"Discord discussion {i}") for i in range(12)))
        self.assertEqual(self.board()[0]["xp"], 200)

    def test_normalized_repetition_only_scores_after_a_full_day(self):
        self.record(receipt("a", DAY + 30))
        self.sync(msg(31, text=BODY.upper() + "!"), msg(30, text=BODY))
        self.assertEqual(self.board(), [dict(character=NAME, xp=20, level=0, days=2)])

    def test_receipt_retry_and_same_numeric_id_from_different_sources(self):
        native = msg(0, text="Separate native Discord post")
        line = receipt(native["id"], 200)
        self.assertEqual(self.record(line, line), 1)
        self.assertEqual(self.record(line), 0)
        self.sync(native, msg(400, webhook_id=OTHER), msg(600, application_id=OTHER))
        self.assertEqual(self.board()[0]["xp"], 20)
        cfg, names = bot.configuration(self.path)
        with closing(sqlite3.connect(self.database)) as db:
            [wow] = game.iter_events(db, cfg, names)
            [discord] = reader.iter_discord(db)
        self.assertEqual((wow["source"], wow["id"]), ("wow", "wow:" + native["id"]))
        self.assertEqual((discord["source"], discord["id"]), ("discord", native["id"]))

    def test_consent_is_per_account_and_source(self):
        self.settings["members"].append(dict(discord_id=OTHER, character="Other Player", opt_in=True))
        self.save()
        self.assertEqual(self.record(receipt("a", 600), receipt("b", 300, sender="Other Player"),
                                     receipt("c", 0, sender="Unknown Player")), 1)
        self.sync(msg(601, uid=OTHER, text=BODY))
        self.assertEqual({r["character"]: r["xp"] for r in self.board()}, {NAME: 10, "Other Player": 10})
        for field in ("wow_opt_in", "opt_in"):
            for value in (False, "true", 1, None):
                self.member[field] = value
                self.save()
                self.assertEqual(self.record(receipt(f"{field}-{value}", 10)), 0)
            self.member[field] = True

    def test_exact_character_with_casefold_and_unicode_normalization(self):
        self.member["character"] = "Éxample Player"
        self.save()
        self.assertEqual(self.record(receipt("a", 500, sender=NAME)), 0)
        self.assertEqual(self.record(receipt("b", 10, sender="E\u0301XAMPLE  player")), 1)
        self.assertEqual(self.board()[0]["character"], self.member["character"])

    def test_members_keep_independent_cooldowns_and_message_history(self):
        self.settings["members"].append(dict(discord_id=OTHER, character="Other Player",
                                             opt_in=True, wow_opt_in=True))
        self.save()
        self.record(receipt("first/0", 300), receipt("second/0", 300, sender="Other Player"))
        self.sync(msg(211, text="Posted after eighty-nine seconds"),
                  msg(210, uid=OTHER, text="Posted after ninety seconds"))
        self.assertEqual({row["character"]: row["xp"] for row in self.board()},
                         {NAME: 10, "Other Player": 20})

    def test_utc_calendar_boundary_future_and_window_reduction(self):
        start = (NOW // DAY - 59) * DAY
        self.assertEqual(self.record(receipt("a", NOW - start + 1), receipt("b", NOW - start),
                                     receipt("c", -1), receipt("d", 0)), 2)
        self.assertEqual(self.board()[0]["xp"], 20)
        self.settings["history_days"] = 30
        self.save()
        self.assertEqual(self.board()[0]["xp"], 10)
        with closing(sqlite3.connect(self.database)) as db:
            self.assertEqual(db.execute("SELECT event FROM relay_activity").fetchall(), [("d",)])

    def test_wrong_target_and_no_configuration(self):
        for wrong in ((OTHER, CHANNEL_ID), (SERVER_ID, OTHER)):
            with self.assertRaises(ValueError):
                game.record(self.root, wrong, [receipt("x", 5)])
        self.assertEqual(self.board(), [])
        with tempfile.TemporaryDirectory() as empty:
            self.assertEqual(game.record(Path(empty), TARGET, [receipt("x", 5)]), 0)
            self.assertEqual(list(Path(empty).iterdir()), [])

    def test_configuration_switch_cannot_reuse_foreign_discord_cache(self):
        self.assertEqual(self.board(), [])
        self.settings["channel_id"] = OTHER
        self.save()
        with self.assertRaises(reader.DiscordError):
            game.record(self.root, (SERVER_ID, OTHER), [receipt("foreign", 12)])
        with closing(sqlite3.connect(self.database)) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM relay_activity").fetchone()[0], 0)

    def test_foreign_relay_cache_before_first_discord_sync(self):
        self.assertEqual(self.record(receipt("first", 300)), 1)
        self.settings["guild_id"] = OTHER
        self.save()
        with self.assertRaises(ValueError):
            game.record(self.root, (OTHER, CHANNEL_ID), [receipt("foreign", 12)])
        with closing(sqlite3.connect(self.database)) as db:
            self.assertEqual(db.execute("SELECT event FROM relay_activity").fetchall(), [("first",)])

    def test_scope_check_keeps_receipt_batch_atomic(self):
        self.assertEqual(self.board(), [])
        stats = reader.stats

        def verify_transaction(db):
            self.assertTrue(db.in_transaction)
            result = stats(db)
            self.assertTrue(db.in_transaction)
            return result

        def interrupted():
            yield receipt("queued", 20)
            raise RuntimeError("Interrupted batch")

        with patch.object(reader, "stats", side_effect=verify_transaction) as check:
            with self.assertRaisesRegex(RuntimeError, "Interrupted batch"):
                game.record(self.root, TARGET, interrupted())
            check.assert_called_once()
        self.assertEqual(self.board(), [])

    def test_revoke_one_source_then_both(self):
        self.record(receipt("a", 500))
        self.sync(msg(100, text="Native message remains after game opt-out"))
        self.assertEqual(self.board()[0]["xp"], 20)
        self.member["wow_opt_in"] = False
        self.save()
        self.assertEqual(self.board()[0]["xp"], 10)
        self.assertEqual(self.record(receipt("b", 0)), 0)
        self.member["opt_in"] = False
        self.save()
        self.assertEqual(self.board(), [])
        with closing(sqlite3.connect(self.database)) as db:
            self.assertEqual(reader.stats(db)["messages"], 0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM relay_activity").fetchone()[0], 0)

    def test_game_credit_does_not_transfer_to_another_character(self):
        self.record(receipt("a", 500))
        self.member["character"] = "Another Player"
        self.save()
        self.assertEqual(self.board(), [])
        self.member["character"] = NAME
        self.save()
        self.assertEqual(self.board(), [])

    def test_private_storage_omits_message_text_and_reports_omit_ids(self):
        native = "Another independent private synthetic message"
        self.assertEqual(self.record(receipt("a", 500), receipt("b", 150, "/some command"),
                                     receipt("c", 50, "[Relay test] ignore this")), 1)
        self.sync(msg(10, text=native))
        self.assertEqual(self.board()[0]["xp"], 20)
        for path in self.root.iterdir():
            data = path.read_bytes()
            self.assertNotIn(BODY.encode(), data)
            self.assertNotIn(native.encode(), data)
            if path.stem == "standings":
                for identifier in (SERVER_ID, CHANNEL_ID, MEMBER):
                    self.assertNotIn(identifier.encode(), data)
