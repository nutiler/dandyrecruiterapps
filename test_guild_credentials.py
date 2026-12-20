"""Offline tests with synthetic data. No Win32 vault or Discord access."""

import ctypes
import unittest
from unittest.mock import patch

import guild_credentials as store

APP = "1" * 18
CHANNEL = "2" * 18
TOKEN = "example-only." + ("x" * 24)
URL = "https://discord.com/api/webhooks/" + "3" * 18 + "/" + ("z" * 32)
BOT_TARGET = "DandyRecruiter/Discord/bot/" + APP
OLD_TARGET = "DandyRecruiter/Example Guild Activity/" + APP


class FakeManager:
    def __init__(self):
        self.blobs = {}
        self.reads = []
        self.writes = []
        self.deletes = []
        self.freed = 0
        self.overrides = {}
        self.write_ok = True

    def CredWriteW(self, pointer, flags):
        entry = ctypes.cast(pointer, ctypes.POINTER(store._Credential)).contents
        self.writes.append((entry.TargetName, entry.Type, entry.Persist, flags))
        if self.write_ok:
            self.blobs[entry.TargetName] = ctypes.string_at(entry.CredentialBlob, entry.CredentialBlobSize)
        return self.write_ok

    def CredReadW(self, target, kind, flags, out):
        self.reads.append((target, kind, flags))
        if target not in self.blobs:
            return False
        blob = self.blobs[target]
        self.buffer = ctypes.create_string_buffer(blob)
        fields = dict(Type=kind, TargetName=target, Persist=2, CredentialBlob=ctypes.addressof(self.buffer),
                      CredentialBlobSize=len(blob))
        self.entry = store._Credential(**(fields | self.overrides))
        ctypes.cast(out, ctypes.POINTER(ctypes.POINTER(store._Credential)))[0] = ctypes.pointer(self.entry)
        return True

    def CredFree(self, pointer):
        self.freed += 1

    def CredDeleteW(self, target, kind, flags):
        self.deletes.append((target, kind, flags))
        return self.blobs.pop(target, None) is not None


class CredentialTests(unittest.TestCase):
    def setUp(self):
        self.api = FakeManager()
        manager = patch.object(store, "_manager", return_value=self.api)
        manager.start()
        self.addCleanup(manager.stop)
        error = patch.object(ctypes, "get_last_error", create=True, return_value=1168)
        self.error = error.start()
        self.addCleanup(error.stop)

    def test_round_trip_readback_and_scope(self):
        for value in (TOKEN, "a" * 20, "b" * 512):
            store.remember_validated("bot", APP, value)
            self.assertEqual(self.api.writes[-1], (BOT_TARGET, 1, 2, 0))
            self.assertEqual(self.api.blobs[BOT_TARGET], value.encode("utf-16-le"))
            self.assertEqual(self.api.reads[-1], (BOT_TARGET, 1, 0))
            self.assertEqual(store.load("bot", APP), value)
        self.assertEqual(self.api.freed, 6)

    def test_separate_channel_app_and_kind(self):
        store.remember_validated("bot", APP, TOKEN)
        store.remember_validated("webhook", APP, URL)
        self.assertIsNone(store.load("webhook", CHANNEL))
        self.assertEqual(store.load("webhook", APP), URL)
        store.forget("webhook", APP)
        self.assertIsNone(store.load("webhook", APP))
        self.assertEqual(store.load("bot", APP), TOKEN)

    def test_legacy_requires_explicit_read_and_is_never_changed(self):
        self.api.blobs[OLD_TARGET] = TOKEN.encode("utf-16-le")
        self.assertIsNone(store.load("bot", APP))
        self.assertEqual(self.api.reads, [(BOT_TARGET, 1, 0)])
        self.assertIsNone(store.load_legacy_bot(CHANNEL, "Example"))
        self.assertEqual(store.load_legacy_bot(APP, "Example"), TOKEN)
        self.assertEqual(self.api.reads[-1], (OLD_TARGET, 1, 0))
        self.assertFalse(self.api.writes or self.api.deletes)
        store.remember_validated("bot", APP, TOKEN)
        store.forget("bot", APP)
        self.assertEqual(self.api.blobs, {OLD_TARGET: TOKEN.encode("utf-16-le")})

    def test_invalid_names_never_reach_manager(self):
        for kind, identifier in (("other", APP), ("bot", "0" * 18), ("webhook", "1" * 21),
                                 ("bot", APP + "/"), ("bot", 42), ("bot", None)):
            with self.assertRaises(store.StoreError):
                store.load(kind, identifier)
            with self.assertRaises(store.StoreError):
                store.remember_validated(kind, identifier, TOKEN)
            with self.assertRaises(store.StoreError):
                store.forget(kind, identifier)
        for guild in ("", "x/other", "x\\other", "x\n", "x\0", " " * 5, None):
            with self.assertRaises(store.StoreError):
                store.load_legacy_bot(APP, guild)
        self.assertFalse(self.api.reads or self.api.writes or self.api.deletes)

    def test_reject_cross_kind_and_invalid_secrets(self):
        for kind, values in [
            ("bot", [URL, TOKEN + "\n", TOKEN + " ", "x" * 513, "ü" * 36, "x" * 19, None, 7]),
            ("webhook", [TOKEN, URL + "?param=1", URL.replace("discord.com", "example.org"), URL + "\n"]),
        ]:
            for value in values:
                with self.assertRaises(store.StoreError):
                    store.remember_validated(kind, APP, value)
        self.assertFalse(self.api.writes or self.api.reads)

    def test_read_errors_and_idempotent_delete(self):
        self.assertIsNone(store.load("bot", APP))
        store.forget("bot", APP)
        self.assertEqual(self.api.deletes, [(BOT_TARGET, 1, 0)])
        self.error.return_value = 5
        with self.assertRaises(store.StoreError):
            store.load("bot", APP)
        with self.assertRaises(store.StoreError):
            store.forget("bot", APP)
        self.assertEqual(self.api.freed, 0)

    def test_invalid_records_still_freed(self):
        encoded = TOKEN.encode("utf-16-le")
        for i, (blob, fields) in enumerate([
            (encoded, {"Type": 2}), (encoded, {"Persist": 3}),
            (encoded, {"TargetName": "other"}), (encoded, {"CredentialBlob": 0}),
            (encoded, {"CredentialBlobSize": 1026}), (encoded, {"CredentialBlobSize": 38}),
            (encoded[:-1], {}), (encoded + b"\x00\xd8", {}), (URL.encode("utf-16-le"), {}),
        ], 1):
            self.api.blobs[BOT_TARGET] = blob
            self.api.overrides = fields
            with self.assertRaises(store.StoreError) as err:
                store.load("bot", APP)
            self.assertNotIn(TOKEN, str(err.exception))
            self.assertEqual(self.api.freed, i)

    def test_write_failure_clears_buffer_and_readback_mismatch_fails(self):
        self.api.write_ok = False
        buffer = ctypes.create_string_buffer(TOKEN.encode("utf-16-le"))
        with patch.object(ctypes, "create_string_buffer", return_value=buffer):
            with self.assertRaises(store.StoreError) as err:
                store.remember_validated("bot", APP, TOKEN)
        self.assertNotIn(TOKEN, str(err.exception))
        self.assertFalse(self.api.reads)
        self.assertFalse(any(buffer.raw[:-1]))
        self.api.write_ok = True
        with patch.object(store, "load", return_value="b" * 35):
            with self.assertRaises(store.StoreError) as err:
                store.remember_validated("bot", APP, TOKEN)
        self.assertNotIn(TOKEN, str(err.exception))
