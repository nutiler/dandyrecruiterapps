"""Offline guild panel, catch-up and crash recovery checks with synthetic data."""

from dataclasses import replace
import struct
import tempfile
import threading
import unittest
from unittest.mock import MagicMock, patch
import zlib

import guild_relay_worker as relay
from guild_relay_checkpoint import Checkpoint, CheckpointError
from guild_relay_history import HistoryEntry, HistoryHeader, HistoryPage, NO_HISTORY_ID
from guild_relay_reconcile import (
    Capture, DiscordPost, ReconcileError, message_edge, post_fingerprint, reconcile,
)
from guild_relay_spool import LiveSpool, SpoolError
from send_history import Entry


def packet(*fields):
    body = b"\0".join(x if isinstance(x, bytes) else str(x).encode() for x in fields)
    prefix = struct.pack(">4sHI", b"DGR1", len(body), zlib.adler32(body))
    return (prefix + body).ljust(480, b"\0")


def journal(*lines):
    return [HistoryEntry((1_700_000_000_000_000, i), "Example", "PRIEST", "Human", 2, text)
            for i, text in enumerate(lines, 1)]


def matches(rows, posts):
    return reconcile([(r.id, r.sender, r.body) for r in rows], posts)


class TestJournal(unittest.TestCase):
    def test_empty_requires_zero_bounds_and_valid_checksum(self):
        empty = packet("C", "run", 1, "1:2", "0:0", "0:0", "0:0", "0:0", 0)
        header = relay.decode_packet(empty)
        self.assertIsInstance(header, HistoryHeader)
        self.assertEqual(HistoryPage().ingest(header), (header, ()))
        self.assertIsNone(relay.decode_packet(empty.replace(b"run", b"bad")))
        false_empty = packet("C", "run", 1, "1:2", "9:1", "9:2", "0:0", "9:2", 0)
        self.assertIsNone(relay.decode_packet(false_empty))

    def test_page_waits_for_every_fragment_and_emits_only_once(self):
        page = HistoryPage()
        header = relay.decode_packet(packet("C", "run", 1, "1:2", "9:1", "9:2", "0:0", "9:2", 2))

        def piece(i, part, data):
            return relay.decode_packet(packet("R", "run", 1, i, part, f"9:{i}",
                                              "Example", "PRIEST", "Human", 2, data))

        start = piece(1, "1/2", b"Caf\xc3")
        end = piece(1, "2/2", b"\xa9")
        for frame in (header, start, start, piece(2, "1/1", "second"), replace(end, cycle=2)):
            self.assertIsNone(page.ingest(frame))
        self.assertEqual([r.body for r in page.ingest(end)[1]], ["Café", "second"])
        self.assertIsNone(page.ingest(end))

    def test_gap_blocks_catch_up_and_new_live_rows_wait_for_next_scan(self):
        rows = journal("first", "missing", "third", "new live row")
        a, b, c, d = [row.id for row in rows]
        tail = HistoryHeader("run", 1, "1:2", a, c, b, c, 1)
        capture = Capture(tail)
        self.assertFalse(capture.add(tail, rows[2:3]))
        first = replace(tail, cycle=2, newest=d, lower=NO_HISTORY_ID, upper=a)
        self.assertFalse(capture.add(first, rows[:1]))
        self.assertFalse(capture.add(replace(tail, cycle=3, newest=d), rows[2:3]))
        self.assertEqual(capture.rows, rows[:1])
        overlap = replace(first, cycle=4, upper=d, count=4)
        self.assertTrue(capture.add(overlap, rows))
        self.assertEqual(capture.rows, rows[:3])

    def test_only_missing_lines_queued_around_grouped_post(self):
        rows = journal("first", "already", "sent", "last")
        receipt = str(message_edge(rows[0].id[0]))
        existing = DiscordPost(receipt, "Example", "already sent")
        confirmed = matches(rows, [existing])
        groups = relay._history_groups(rows, NO_HISTORY_ID, "Realm", confirmed)
        self.assertEqual([(end, [e.text for e in entries], seen) for end, entries, seen in groups],
                         [(rows[0].id, ["first"], None), (rows[2].id, [], receipt),
                          (rows[3].id, ["last"], None)])
        with self.assertRaises(ReconcileError):
            matches(rows, [existing, replace(existing, identity=str(int(receipt) + 1))])
        rows[2] = replace(rows[2], sender="Other")
        with self.assertRaises(ReconcileError):
            matches(rows, [existing])


class TestDurableDelivery(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = tmp.name

    def spool(self, channel="22"):
        return LiveSpool.open("11", channel, "Officer", "Guild", "Realm", directory=self.directory)

    def test_receipts_survive_restart_without_hiding_another_session_or_channel(self):
        line = Entry(1, "Example", "first")
        with self.spool() as queue:
            self.assertTrue(queue.record("one", line))
            queue.begin((queue.queued_rows()[0].key,), proof=post_fingerprint(line.sender, line.text))
            queue.confirm("33")
        with self.spool() as queue:
            self.assertFalse(queue.record("one", line))
            with self.assertRaises(SpoolError):
                queue.record("one", replace(line, text="different"))
            self.assertTrue(queue.record("two", line))
            self.assertEqual([r.session for r in queue.queued_rows()], ["two"])
        with self.spool(channel="44") as other:
            self.assertFalse(other.has_undelivered())
            self.assertTrue(other.record("one", line))

    def test_live_timeout_blocks_replay_after_restart(self):
        opener, response = MagicMock(), MagicMock()
        response.__enter__.return_value = response
        response.status, response.headers = 200, {}
        response.read.return_value = b'{"id":"55","type":1,"channel_id":"22","guild_id":"11"}'
        opener.open.side_effect = [response, TimeoutError()]
        with patch.object(relay.formatter(), "validate_webhook", return_value=("55", "https://example.invalid")):
            delivery = relay.DiscordTransport("fixture", "https://discord.com/channels/11/22", opener)
        line = Entry(1, "Example", "uncertain delivery", "PRIEST", "Human", 2)
        with self.spool() as queue:
            queue.record("one", line)
            keys = tuple(row.key for row in queue.queued_rows())
            with self.assertRaises(relay.RelayError):
                delivery.send((line,), lambda: True, threading.Event(), checkpoint=queue, end=keys)
        self.assertEqual([call.args[0].get_method() for call in opener.open.call_args_list], ["GET", "POST"])
        with self.spool() as queue:
            self.assertTrue(queue.has_undelivered())
            with self.assertRaises(SpoolError):
                queue.queued_rows()

    def test_recover_pending_history_only_with_the_matching_embed(self):
        rows = journal("first", "second")
        post = DiscordPost(str(message_edge(rows[0].id[0])), "Example", "first second")
        scope = "11", "22", "1:2", "Officer", "Guild"
        with Checkpoint.open(*scope, directory=self.directory) as point:
            point.initialize(NO_HISTORY_ID)
            point.begin(rows[-1].id, proof=post_fingerprint(post.sender, post.body))
        with self.assertRaises(CheckpointError), Checkpoint.open(*scope, directory=self.directory):
            self.fail("Resumed without checking the interrupted delivery")
        with Checkpoint.open(*scope, directory=self.directory, inspect_pending=True) as point:
            confirmed = matches(rows, [post])
            with self.assertRaises(relay.RelayError):
                relay._finish_pending(point, rows, confirmed, [replace(post, body="different")])
            self.assertEqual(point.cursor, NO_HISTORY_ID)
            relay._finish_pending(point, rows, confirmed, [post])
        with Checkpoint.open(*scope, directory=self.directory) as point:
            self.assertIsNone(point.pending)
            self.assertEqual(point.cursor, rows[-1].id)
            self.assertEqual(list(relay._history_groups(rows, point.cursor, "Realm")), [])


if __name__ == "__main__":
    unittest.main()
