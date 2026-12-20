"""Desktop integration tests. Synthetic IDs and a temporary, offline bot folder."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import bot
import discord_reader as reader
from guild_sync import sync, validate_identity, SyncError
from test_discord_reader import NOW, DAY, MEMBER, OTHER, CHANNEL_ID, SERVER_ID, TEXT, msg


APP = "555555555555555555"
TOKEN = "synthetic-value-only-for-offline-tests"
ARGS = (TOKEN, SERVER_ID, CHANNEL_ID, APP)
APPLICATION = dict(id=APP, flags_new=str(1 << 19))
CHANNEL = dict(guild_id=SERVER_ID, id=CHANNEL_ID, type=0)


class DesktopSync(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.path = self.root / "config.json"
        self.member = dict(discord_id=MEMBER, character="Example Player", opt_in=True)
        self.config = dict(guild_id=SERVER_ID, channel_id=CHANNEL_ID, members=[self.member],
                           poll_seconds=900, history_days=60)
        self.save()
        for p in (patch.object(bot, "PRIVATE", self.root), patch("time.time", return_value=NOW),
                  patch("discord_reader.http.client.HTTPSConnection", side_effect=AssertionError("Live call"))):
            p.start()
            self.addCleanup(p.stop)

    def save(self):
        self.path.write_text(json.dumps(self.config), encoding="utf-8")

    def board(self):
        return json.loads((self.root / "standings.json").read_text("utf-8"))

    def run_sync(self, *pages, app=APPLICATION):
        self.progress = []
        with patch.object(reader, "_get", side_effect=[app, CHANNEL, *pages]) as get:
            result = sync(*ARGS, self.progress.append)
            self.assertEqual(get.call_count, 2 + len(pages))
            return result

    def test_validate_needs_no_config_and_leaves_target_alone(self):
        self.path.unlink()
        reader.configure(SERVER_ID, OTHER)
        with patch.object(reader, "_get", side_effect=[APPLICATION, CHANNEL, dict(id=APP), CHANNEL]) as get:
            self.assertTrue(validate_identity(*ARGS))
            self.assertFalse(validate_identity(*ARGS))
            self.assertEqual([c.args[1] for c in get.call_args_list],
                             ["/applications/@me", "/channels/" + CHANNEL_ID] * 2)
        self.assertEqual(reader._ids_for_target(), (SERVER_ID, OTHER))
        self.assertEqual(list(self.root.iterdir()), [])

    def test_mismatch_aborts_before_history(self):
        for pages in ([dict(APPLICATION, id=OTHER)], [APPLICATION, dict(CHANNEL, guild_id=OTHER)],
                      [APPLICATION, dict(CHANNEL, id=OTHER)], [APPLICATION, dict(CHANNEL, type=True)],
                      [APPLICATION, dict(CHANNEL, type=1)]):
            for call in (validate_identity, sync):
                with patch.object(reader, "_get", side_effect=pages) as get:
                    with self.assertRaises(SyncError):
                        call(*ARGS)
                    self.assertEqual(get.call_count, len(pages))
        with patch.object(reader, "_get") as get:
            for args in [(TOKEN, SERVER_ID, OTHER, APP), ("", SERVER_ID, CHANNEL_ID, APP),
                         (TOKEN, SERVER_ID, CHANNEL_ID, "oops")]:
                with self.assertRaises(SyncError):
                    sync(*args)
            get.assert_not_called()

    def test_shared_pages_and_opted_in_scoring(self):
        result = self.run_sync(
            [msg(1), msg(10, uid=OTHER), msg(20, webhook_id="1234"), msg(30, application_id=APP)],
            [msg(40, author=dict(id=MEMBER, bot=True)), msg(41, flags=2), msg(42, type=7),
             msg(40 * DAY, text="An older message"), msg(60 * DAY)])
        self.assertEqual(result, dict(total=8, relay=1, native=3, other=4, scored=1,
                                      linked=1, intent=True, poll_seconds=900, history_days=60))
        self.assertEqual(self.progress, [4, 9])
        self.assertEqual(self.board()["rows"][0]["xp"], 20)
        for path in self.root.iterdir():
            for hidden in (TOKEN, OTHER, TEXT):
                self.assertNotIn(hidden.encode(), path.read_bytes(), path.name)
        # Replace the two most recent days and keep the earlier aggregate.
        second = self.run_sync([msg(1), msg(3 * DAY)])
        self.assertEqual(second["total"], 2)
        self.assertEqual(self.board()["rows"][0]["xp"], 20)

    def test_counts_only_when_no_members_or_no_intent(self):
        self.config["members"] = []
        self.save()
        result = self.run_sync([msg(1, content=None), msg(60 * DAY)])
        self.assertEqual((result["native"], result["linked"], result["intent"]), (1, 0, True))
        self.config["members"] = [self.member]
        self.save()
        result = self.run_sync([msg(1, content=None), msg(3 * DAY)], app=dict(id=APP, flags=0))
        self.assertEqual((result["native"], result["linked"], result["intent"]), (1, 1, False))
        self.assertEqual(self.board()["rows"], [])
        self.assertNotIn(MEMBER.encode(), (self.root / "channel-counts.json").read_bytes())

    def test_missing_count_tail_is_read_once_and_nonmember_content_unused(self):
        # Seed the XP cache alone. The new aggregate needs older history too.
        with patch.object(reader, "_get", side_effect=[APPLICATION, CHANNEL, [msg(1), msg(60 * DAY)]]):
            bot.cycle(self.root, self.path, "sync", TOKEN)
        result = self.run_sync([msg(1), msg(3 * DAY)], [msg(40 * DAY, uid=OTHER), msg(61 * DAY)])
        self.assertEqual(result["total"], 3)
        self.assertEqual(self.progress, [2, 4])
        self.assertEqual(self.board()["rows"][0]["xp"], 10)

    def test_legacy_window_rescan_after_interruption(self):
        del self.config["history_days"]
        self.save()
        self.assertEqual(self.run_sync([msg(3), msg(31 * DAY)])["history_days"], 30)
        self.config["history_days"] = 60
        self.save()
        with self.assertRaises(SyncError) as caught:
            self.run_sync([msg(1)], reader.DiscordError(TOKEN))
        self.assertNotIn(TOKEN, str(caught.exception))
        result = self.run_sync([msg(40 * DAY), msg(60 * DAY)], APPLICATION, CHANNEL,
                               [msg(1), msg(40 * DAY), msg(60 * DAY)])
        self.assertEqual(self.progress, [2, 5])
        self.assertEqual((result["history_days"], result["total"]), (60, 2))
        self.assertEqual(self.board()["rows"][0]["xp"], 20)

    def test_invalid_pages_leave_previous_counts_intact(self):
        self.run_sync([msg(1)], [], [msg(1)])
        path = self.root / "channel-counts.json"
        prior = path.read_bytes()
        for pages in ([[]], [[msg(1, channel_id=OTHER)]], [[msg(1)], [msg(1)]], [[msg(1)], [], []]):
            with self.assertRaises(SyncError):
                self.run_sync(*pages)
            self.assertEqual(path.read_bytes(), prior)

    def test_revocation_during_network_failure_prunes_prior_scores(self):
        self.run_sync([msg(1), msg(60 * DAY)])
        self.assertTrue(self.board()["rows"])

        def revoke(token, path):
            self.config["members"] = []
            self.save()
            raise reader.DiscordError("No connection")

        with patch.object(reader, "_get", side_effect=revoke), self.assertRaises(SyncError):
            sync(*ARGS)
        self.assertEqual(self.board()["rows"], [])


if __name__ == "__main__":
    unittest.main()
