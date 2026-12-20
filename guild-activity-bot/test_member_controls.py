"""Offline member editing tests. All accounts and settings are synthetic."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import bot
import discord_reader as reader
import game_activity
from member_controls import change_link, LinkError
from test_discord_reader import CHANNEL_ID, MEMBER, OTHER, SERVER_ID, NOW, msg


class MemberControls(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.config = self.folder / "config.json"
        self.db = self.folder / "activity.sqlite3"
        self.cfg = dict(guild_id=SERVER_ID, channel_id=CHANNEL_ID, history_days=60,
                        poll_seconds=900, members=[])
        self.write_config()
        for mock in (patch.object(bot, "PRIVATE", self.folder),
                     patch("time.time", return_value=NOW),
                     patch("discord_reader.http.client.HTTPSConnection", side_effect=AssertionError)):
            mock.start()
            self.addCleanup(mock.stop)

    def write_config(self):
        self.config.write_text(json.dumps(self.cfg), encoding="utf-8")

    def edit(self, uid=MEMBER, character="Example Player", **opts):
        values = dict(guild_id=SERVER_ID, channel_id=CHANNEL_ID, days=60,
                      uid=uid, character=character, verified=True, opt_in=True)
        return change_link(**{**values, **opts})

    def test_explicit_confirmations_required(self):
        for value in (False, None, 1, "yes"):
            for key in ("opt_in", "verified"):
                with self.assertRaises(LinkError):
                    self.edit(**{key: value})
        self.assertEqual(bot.configuration(self.config)[1], {})

    def test_duplicates_and_invalid_inputs_preserve_settings(self):
        self.assertEqual(self.edit(), "")
        before = self.config.read_bytes()
        for user, name in ((MEMBER, "Other Player"), (OTHER, "EXAMPLE  player"),
                           (OTHER, "<Other>"), ("12", "Another"), (str(2**64), "Another")):
            with self.subTest(user=user, name=name), self.assertRaises(LinkError):
                self.edit(user, name)
            self.assertEqual(before, self.config.read_bytes())

    def test_other_channel_or_changed_scope(self):
        for opts in ({"guild_id": OTHER}, {"channel_id": OTHER}, {"days": 30}):
            with self.assertRaises(LinkError):
                self.edit(**opts)
        self.assertEqual(bot.configuration(self.config)[1], {})
        reader.configure(SERVER_ID, OTHER)
        with closing(sqlite3.connect(self.db)) as db:
            reader.prune(db, set())
        with self.assertRaises(reader.DiscordError):
            self.edit()
        self.assertEqual(bot.configuration(self.config)[1], {})

    def test_revocation_prunes_staged_and_published_activity(self):
        self.edit()
        self.edit(OTHER, "Other Player")
        pages = [{"flags": 1 << 18}, {"id": CHANNEL_ID, "guild_id": SERVER_ID, "type": 0},
                 [msg(3), msg(350, uid=OTHER), msg(61 * 86400)]]
        with closing(sqlite3.connect(self.db)) as db:
            with patch.object(reader, "_get", side_effect=pages):
                reader.sync(db, "test-only", member_ids={MEMBER, OTHER})
            db.execute("INSERT INTO discord_staging SELECT * FROM discord_messages")
            db.commit()
            self.assertEqual(reader.stats(db)["messages"], 2)
            self.assertEqual(self.edit(remove=True, verified=False, opt_in=False), "")
            self.assertEqual({r["author"] for r in reader.iter_discord(db)}, {OTHER})
            self.assertEqual(db.execute("SELECT COUNT(*) FROM discord_staging").fetchone()[0], 0)
        cfg, names = bot.configuration(self.config)
        self.assertEqual(cfg["history_days"], 60)
        self.assertEqual(names, {OTHER: "Other Player"})
        report = (self.folder / "standings.html").read_text(encoding="utf-8")
        self.assertIn("Other Player", report)
        self.assertNotIn("Example Player", report)

    def test_busy_lock_and_stale_selection(self):
        self.edit()
        with patch.object(bot, "exclusive_cycle", side_effect=reader.DiscordError("Busy")):
            with self.assertRaises(reader.DiscordError):
                self.edit(remove=True)
        with self.assertRaises(LinkError):
            self.edit(character="Different Player", remove=True)
        self.assertEqual(bot.configuration(self.config)[1], {MEMBER: "Example Player"})

    def test_no_reactivation_when_report_is_locked(self):
        self.edit()
        with patch.object(bot, "publish", side_effect=PermissionError):
            self.assertIn("offline refresh", self.edit(remove=True))
        self.assertEqual(bot.configuration(self.config)[1], {})

    def test_legacy_member_requires_fresh_game_consent_and_exact_pair(self):
        legacy = dict(discord_id=MEMBER, character="Example Player", opt_in=True)
        self.cfg["members"] = [legacy]
        self.write_config()
        self.edit(OTHER, "Other Player")
        self.assertEqual(bot.configuration(self.config)[0]["members"][0], legacy)
        line = [("event1", NOW - 45, "Example Player", "Another synthetic guild line")]
        target = (SERVER_ID, CHANNEL_ID)
        self.assertEqual(game_activity.record(self.folder, target, line), 0)
        for opts in (dict(verified=False), dict(opt_in=False), dict(character="Other Player")):
            with self.assertRaises(LinkError):
                self.edit(wow_opt_in=True, **opts)
        self.assertEqual(self.edit(wow_opt_in=True), "")
        cfg, names = bot.configuration(self.config)
        self.assertEqual(len(names), 2)
        self.assertEqual(cfg["members"][0], {**legacy, "wow_opt_in": True})
        self.assertEqual(game_activity.record(self.folder, target, line), 1)
        with self.assertRaises(LinkError):
            self.edit(wow_opt_in=True)
        self.assertEqual(self.edit(remove=True), "")
        with closing(sqlite3.connect(self.db)) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM relay_activity").fetchone()[0], 0)

    def test_game_consent_requires_boolean_true(self):
        self.edit(wow_opt_in="true")
        self.edit(OTHER, "Other Player", wow_opt_in=True)
        links = bot.configuration(self.config)[0]["members"]
        self.assertIs(links[0]["wow_opt_in"], False)
        self.assertIs(links[1]["wow_opt_in"], True)

    def test_write_failure_preserves_original_and_cleans_up_temp(self):
        before = self.config.read_bytes()
        with patch("member_controls.os.replace", side_effect=PermissionError):
            with self.assertRaises(PermissionError):
                self.edit()
        self.assertEqual(before, self.config.read_bytes())
        self.assertFalse(list(self.folder.glob("tmp*")))

    def test_existing_short_window_is_preserved(self):
        del self.cfg["history_days"]
        self.write_config()
        self.edit(days=30)
        cfg, names = bot.configuration(self.config)
        self.assertEqual(cfg.get("history_days", 30), 30)
        self.assertEqual(names, {MEMBER: "Example Player"})


if __name__ == "__main__":
    unittest.main()
