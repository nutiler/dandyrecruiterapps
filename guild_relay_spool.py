"""Keep observed live guild lines and their Discord delivery receipts locally."""

from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sqlite3
import threading
from time import time

from send_history import Entry, InstanceLock, SenderError


_DECIMAL_ID = r"[1-9][0-9]{0,19}"
_MAX_SEQUENCE = (1 << 53) - 1
_UNCONFIRMED = (
    "A previous live Discord post could not be confirmed. Reconcile the destination and local queue before resuming."
)
BATCH_SIZE = 128


class SpoolError(Exception):
    """A local capture or delivery problem that can be shown without chat text."""


@dataclass(frozen=True)
class LiveRow:
    key: int
    session: str
    captured_at: float
    entry: Entry


def _scope_label(value):
    if (not isinstance(value, str) or not value.strip() or len(value) > 96
            or any(ord(char) < 32 or ord(char) == 127 for char in value)):
        raise SpoolError("The live relay queue needs a verified character, guild and realm.")
    return value.strip().casefold()


class LiveSpool:
    """An exclusive, ordered capture queue for one WoW scope and Discord destination."""

    @classmethod
    @contextmanager
    def open(cls, server, channel, character, guild, realm, *, directory=None):
        if any(not isinstance(value, str) or re.fullmatch(_DECIMAL_ID, value) is None
               for value in (server, channel)):
            raise SpoolError("The live relay queue needs a verified Discord destination.")
        identity = json.dumps((server, channel, _scope_label(character), _scope_label(guild),
                               _scope_label(realm)), separators=(",", ":"))
        if directory is None:
            app_data = os.environ.get("LOCALAPPDATA")
            if not app_data:
                raise SpoolError("The Windows local app data folder is unavailable.")
            directory = Path(app_data) / "DandyRecruiter" / "GuildRelay" / "live"
        directory = Path(directory)
        key = sha256(identity.encode("ascii")).hexdigest()
        lock_path = directory / f"live-{key}.lock"
        path = directory / f"live-{key}.sqlite3"
        lock = InstanceLock(lock_path)
        db = None
        try:
            try:
                if any(file.is_symlink() for file in (
                    lock_path, path, path.with_suffix(".sqlite3-wal"), path.with_suffix(".sqlite3-shm"),
                )):
                    raise OSError()
                lock.acquire()
            except (OSError, SenderError):
                raise SpoolError("The live relay queue is unavailable or already in use.") from None
            try:
                db = sqlite3.connect(path, check_same_thread=False)
                if db.execute("PRAGMA journal_mode = WAL").fetchone() != ("wal",):
                    raise SpoolError("The live relay queue could not enable durable capture.")
                db.execute("PRAGMA synchronous = FULL")
                spool = cls(db)
                spool._prepare(identity)
            except (OSError, sqlite3.Error):
                raise SpoolError("The live relay queue could not be opened.") from None
            yield spool
        finally:
            try:
                if db is not None:
                    db.close()
            finally:
                lock.close()

    def __init__(self, database):
        self._db = database
        self._guard = threading.Lock()

    @contextmanager
    def _transaction(self):
        try:
            with self._guard, self._db:
                yield self._db
        except sqlite3.Error:
            raise SpoolError("The live relay queue could not be read or saved. Delivery is paused.") from None

    def _prepare(self, identity):
        with self._transaction() as db:
            (version,) = db.execute("PRAGMA user_version").fetchone()
            if version == 0 and db.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone() is None:
                db.execute("BEGIN IMMEDIATE")
                db.execute("CREATE TABLE live_scope (identity TEXT NOT NULL, history_scope TEXT)")
                db.execute("INSERT INTO live_scope (identity) VALUES (?)", (identity,))
                db.execute("""
                    CREATE TABLE live_rows (
                        id INTEGER PRIMARY KEY,
                        session TEXT NOT NULL,
                        sequence INTEGER NOT NULL,
                        digest TEXT NOT NULL,
                        captured_at REAL NOT NULL,
                        sender TEXT,
                        body TEXT,
                        class_name TEXT,
                        race TEXT,
                        sex INTEGER,
                        proof TEXT,
                        receipt TEXT,
                        UNIQUE (session, sequence)
                    )
                """)
                db.execute("CREATE INDEX pending_live_rows ON live_rows (id) WHERE receipt IS NULL")
                db.execute("PRAGMA user_version = 1")
                version = 1
            if version != 1 or db.execute("SELECT identity FROM live_scope").fetchall() != [(identity,)]:
                raise SpoolError("The live relay queue has an unsupported format or scope.")

    def record(self, session, entry):
        """Commit one complete frame before allowing its delivery."""
        if (not isinstance(session, str) or re.fullmatch(r"[A-Za-z0-9_-]{1,80}", session) is None
                or type(entry.id) is not int or not 0 < entry.id <= _MAX_SEQUENCE):
            raise SpoolError("WoW returned an invalid live relay row.")
        digest = entry.digest()
        with self._transaction() as db:
            saved = db.execute("SELECT digest FROM live_rows WHERE session = ? AND sequence = ?",
                               (session, entry.id)).fetchone()
            if saved is not None:
                if saved[0] != digest:
                    raise SpoolError("A live guild message changed under the same capture ID. Delivery is paused.")
                return False
            db.execute("""
                INSERT INTO live_rows (session, sequence, digest, captured_at, sender, body, class_name, race, sex)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (session, entry.id, digest, time(), entry.sender, entry.text, entry.class_name, entry.race, entry.sex))
            return True

    def has_undelivered(self):
        with self._transaction() as db:
            return db.execute("SELECT 1 FROM live_rows WHERE receipt IS NULL LIMIT 1").fetchone() is not None

    def require_known_deliveries(self):
        with self._transaction() as db:
            pending = db.execute("SELECT 1 FROM live_rows WHERE receipt IS NULL AND proof IS NOT NULL LIMIT 1")
            if pending.fetchone() is not None:
                raise SpoolError(_UNCONFIRMED)

    def queued_rows(self):
        with self._transaction() as db:
            rows = db.execute("""
                SELECT id, session, captured_at, sequence, sender, body, class_name, race, sex, proof
                FROM live_rows WHERE receipt IS NULL ORDER BY id LIMIT ?
            """, (BATCH_SIZE,)).fetchall()
        if any(row[-1] is not None for row in rows):
            raise SpoolError(_UNCONFIRMED)
        return [LiveRow(key, session, captured_at, Entry(sequence, sender, body, class_name, race, sex))
                for key, session, captured_at, sequence, sender, body, class_name, race, sex, _ in rows]

    def history_scope(self):
        with self._transaction() as db:
            return db.execute("SELECT history_scope FROM live_scope").fetchone()[0]

    def remember_history_scope(self, scope):
        if not isinstance(scope, str) or re.fullmatch(f"{_DECIMAL_ID}:{_DECIMAL_ID}", scope) is None:
            raise SpoolError("The live relay queue needs a verified guild history scope.")
        with self._transaction() as db:
            previous = db.execute("SELECT history_scope FROM live_scope").fetchone()[0]
            if previous is not None and previous != scope:
                raise SpoolError("The guild history source changed. Delivery is paused.")
            if previous is None:
                db.execute("UPDATE live_scope SET history_scope = ?", (scope,))

    def begin(self, end, *, proof):
        """Claim exactly the oldest group before its Discord POST."""
        if (not isinstance(end, tuple) or not end or len(end) > BATCH_SIZE
                or not isinstance(proof, str) or re.fullmatch("[0-9a-f]{64}", proof) is None):
            raise SpoolError("The live guild delivery intent is invalid.")
        with self._transaction() as db:
            rows = db.execute("SELECT id, proof FROM live_rows WHERE receipt IS NULL ORDER BY id LIMIT ?",
                              (len(end),)).fetchall()
            if tuple(key for key, _ in rows) != end or any(old_proof is not None for _, old_proof in rows):
                raise SpoolError("The live guild delivery order changed. Delivery is paused.")
            db.executemany("UPDATE live_rows SET proof = ? WHERE id = ?", ((proof, key) for key in end))

    def cancel(self):
        """Release the oldest claimed group after a known rejection."""
        with self._transaction() as db:
            result = db.execute("UPDATE live_rows SET proof = NULL WHERE proof IS NOT NULL AND receipt IS NULL")
            if result.rowcount == 0:
                raise SpoolError("The live guild delivery has no saved intent.")
    def confirm(self, receipt):
        """Retain the receipt and duplicate fence while releasing delivered chat text."""
        if not isinstance(receipt, str) or re.fullmatch(_DECIMAL_ID, receipt) is None:
            raise SpoolError("The live guild delivery receipt is invalid.")
        with self._transaction() as db:
            result = db.execute("""
                UPDATE live_rows
                SET receipt = ?, sender = NULL, body = NULL, class_name = NULL, race = NULL, sex = NULL
                WHERE proof IS NOT NULL AND receipt IS NULL
            """, (receipt,))
            if result.rowcount == 0:
                raise SpoolError("The live guild delivery has no saved intent.")
