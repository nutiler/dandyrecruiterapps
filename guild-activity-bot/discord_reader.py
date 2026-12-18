"""Read-only bot sync for opted-in members in one Discord channel.

Only derived scoring features for native user messages reach SQLite. Each page
checkpoints to staging, and only a complete scan replaces the published slice.
Call configure with server and channel IDs in the worker context before using
this module. Use one committed SQLite connection per configured target.
Call prune to revoke links offline.
"""
from __future__ import annotations

import getpass
import hashlib
import http.client
import json
import math
import os
import re
import sqlite3
import sys
import time
import warnings
from contextlib import contextmanager
from contextvars import ContextVar

from activity_text import features

_target: ContextVar[tuple[str, str] | None] = ContextVar("discord_activity_target", default=None)
MAX_AGE = 30 * 86400
OVERLAP = 86400
APP_MESSAGE_CONTENT = (1 << 18) | (1 << 19)
_SNOWFLAKE = re.compile(r"[1-9][0-9]{0,19}")
_COLUMNS = """(id TEXT PRIMARY KEY, at INTEGER NOT NULL, author TEXT NOT NULL,
              fingerprint TEXT NOT NULL, length INTEGER, words INTEGER, quality INTEGER)"""


class DiscordError(RuntimeError):
    """An actionable failure with no response body or authorization data."""


def configure(guild_id: str, channel_id: str) -> None:
    """Select one Discord channel by numeric string IDs for this worker."""
    # A failed reconfiguration must never fall back to a previous channel.
    _target.set(None)
    if guild_id == channel_id:
        raise DiscordError("Server and channel IDs must be different.")
    _target.set((_id(guild_id), _id(channel_id)))


def _ids_for_target():
    current = _target.get()
    if current is None:
        raise DiscordError("Call configure(guild_id, channel_id) before using the reader.")
    return current


def read_token() -> str:
    """Use a process-only bot token or a masked console prompt. Never echo."""
    token = os.environ.get("DISCORD_BOT_TOKEN")
    if not token:
        if not sys.stdin or not sys.stdin.isatty():
            raise DiscordError("Open a local terminal for the masked Discord bot token prompt.")
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            try:
                token = getpass.getpass("Discord bot token (hidden): ")
            except (EOFError, OSError, getpass.GetPassWarning):
                raise DiscordError("A secure local token prompt is unavailable.") from None
    return token.strip()


def _seconds(value):
    try:
        delay = float(value)
    except (TypeError, ValueError, OverflowError):
        raise DiscordError("Invalid rate limit response. Retry later.") from None
    if not 0 <= delay <= 120 or not math.isfinite(delay):
        raise DiscordError("Discord requested a longer wait. Resume sync later.")
    return delay + 0.1


def _get(token: str, path: str):
    # HTTPSConnection never follows redirects. Do not forward secrets elsewhere.
    for attempt in range(5):
        conn = http.client.HTTPSConnection("discord.com", timeout=25)
        try:
            conn.request("GET", "/api/v10" + path, headers={
                "Authorization": "Bot " + token,
                "User-Agent": "DiscordBot (https://github.com/nutiler/dandyrecruiterapps, 1.0)",
                "Accept": "application/json",
            })
            response = conn.getresponse()
            status = response.status
            body = response.read(16_777_217)
            if len(body) > 16_777_216:
                raise DiscordError("Oversized Discord page. Sync stopped.")
        except (OSError, http.client.HTTPException):
            if attempt == 4:
                raise DiscordError("Discord connection failed. Resume sync later.") from None
            time.sleep(2**attempt)
            continue
        finally:
            conn.close()
        if status == 401:
            raise DiscordError("Bot token rejected. Check the token in the Discord Developer Portal.")
        if status in (403, 404):
            raise DiscordError("Check the bot install and View Channel / Read Message History for the selected channel.")
        if status in (500, 502, 503, 504):
            time.sleep(2**attempt)
            continue
        if status not in (200, 429):
            raise DiscordError(f"Unexpected Discord HTTP status {status}.")
        try:
            payload = json.loads(body)
        except (ValueError, RecursionError):
            raise DiscordError("Malformed Discord response. Resume sync later.") from None
        if status == 429:
            retry = payload.get("retry_after") if isinstance(payload, dict) else None
            time.sleep(_seconds(response.getheader("Retry-After") or retry))
            continue
        if response.getheader("X-RateLimit-Remaining") == "0":
            time.sleep(_seconds(response.getheader("X-RateLimit-Reset-After") or 1))
        return payload
    raise DiscordError("Discord is busy. Resume sync later.")


def _verify(token: str):
    if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,512}", token):
        raise DiscordError("Enter a bot token only, without a prefix, URL or whitespace.")
    app = _get(token, "/applications/@me")
    flags = app.get("flags_new", app.get("flags")) if isinstance(app, dict) else None
    if not re.fullmatch(r"[0-9]{1,32}", str(flags)) or not int(flags) & APP_MESSAGE_CONTENT:
        raise DiscordError("Enable Message Content Intent for the bot, then retry.")
    guild_id, channel_id = _ids_for_target()
    channel = _get(token, "/channels/" + channel_id)
    if (not isinstance(channel, dict) or channel.get("guild_id") != guild_id
            or channel.get("id") != channel_id or type(channel.get("type")) is not int
            or channel["type"] not in (0, 5)):
        raise DiscordError("Channel identity mismatch. Verify the server and channel IDs.")


def _id(value):
    if not isinstance(value, str) or not _SNOWFLAKE.fullmatch(value) or int(value) >= 2**64:
        raise DiscordError("Invalid Discord ID.")
    return value


def _page(items, before, members, start):
    guild_id, channel_id = _ids_for_target()
    if not isinstance(items, list) or len(items) > 100:
        raise DiscordError("Invalid Discord history page.")
    cursor = int(before) if before else 2**64
    records = []
    end = False
    for item in items:
        if (not isinstance(item, dict) or item.get("channel_id") != channel_id
                or item.get("guild_id", guild_id) != guild_id):
            raise DiscordError("Unexpected message channel or invalid Discord page.")
        mid = _id(item.get("id"))
        if int(mid) >= cursor:
            raise DiscordError("Discord page repeated or arrived out of order. Sync stopped.")
        cursor = int(mid)
        # Discord snowflakes include the exact creation time in milliseconds.
        at = ((cursor >> 22) + 1420070400000) // 1000
        if at > int(time.time()) + 300:
            raise DiscordError("Message date is in the future. Check your system clock.")
        if at < start:
            end = True
            continue
        author = item.get("author")
        if not isinstance(author, dict) or type(item.get("type")) is not int:
            raise DiscordError("Missing Discord author or message type.")
        uid = _id(author.get("id"))
        flags = item.get("flags", 0)
        if type(flags) is not int:
            raise DiscordError("Invalid Discord message flags.")
        # Normal messages and replies only. Both webhook and bot relay copies
        # are excluded, as are automatic crossposts and forwarded messages.
        if (uid not in members or item["type"] not in (0, 19)
                or author.get("bot") or author.get("system") or item.get("webhook_id")
                or item.get("application_id") or flags & ((1 << 1) | (1 << 14))
                or item.get("message_snapshots")):
            continue
        text = item.get("content")
        if not isinstance(text, str):
            raise DiscordError("Missing Discord content field. Check Message Content Intent.")
        if text.strip():
            try:
                f = features(text)
            except UnicodeError:
                raise DiscordError("Malformed Discord message encoding.") from None
            records.append((mid, at, uid, f["fingerprint"], f["length"], f["words"], int(f["quality"])))
    return records, str(cursor), end or not items


@contextmanager
def _write(db):
    if db.in_transaction:
        raise DiscordError("Commit other changes before running Discord sync.")
    db.execute("BEGIN IMMEDIATE")
    try:
        yield
        db.execute("COMMIT")
    except BaseException:
        db.execute("ROLLBACK")
        raise


def _exists(db):
    _ids_for_target()
    found = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='discord_state'").fetchone()
    if found:
        _state(db)
    return found


def _state(db):
    guild_id, channel_id = _ids_for_target()
    rows = db.execute("SELECT channel, data FROM discord_state LIMIT 2").fetchall()
    if not rows:
        if any(db.execute(f"SELECT 1 FROM {name} LIMIT 1").fetchone()
               for name in ("discord_messages", "discord_staging")):
            raise DiscordError("Unscoped Discord cache. Use a new database.")
        return {}
    data = json.loads(rows[0][1])
    if len(rows) != 1 or rows[0][0] != channel_id or data.get("guild_id") != guild_id:
        raise DiscordError("This Discord cache belongs to a different target. Use a separate database.")
    return data


def _save(db, state):
    guild_id, channel_id = _ids_for_target()
    state["guild_id"] = guild_id
    db.execute("INSERT OR REPLACE INTO discord_state VALUES (?,?)", (channel_id, json.dumps(state)))


def _cutoff(since):
    now = int(time.time())
    if since is not None and (type(since) is not int or since > now):
        raise DiscordError("Use a Unix cutoff time no later than now.")
    return max(now - MAX_AGE, since or 0)


def _ids(member_ids):
    if isinstance(member_ids, (str, bytes)) or member_ids is None:
        raise DiscordError("Supply the set of linked, opted-in member IDs.")
    return {_id(str(uid)) for uid in member_ids}


def prune(db: sqlite3.Connection, member_ids, since=None):
    """Purge expired and revoked rows even without a working bot or network."""
    members = _ids(member_ids)
    start = _cutoff(since)
    scope = hashlib.sha256(",".join(sorted(members)).encode("ascii")).hexdigest()
    with _write(db):
        db.execute("CREATE TABLE IF NOT EXISTS discord_state(channel TEXT PRIMARY KEY, data TEXT)")
        tables = ("discord_messages", "discord_staging")
        for table in tables:
            db.execute(f"CREATE TABLE IF NOT EXISTS {table} {_COLUMNS}")
        state = _state(db)
        for table in tables:
            db.execute(f"DELETE FROM {table} WHERE at < ?", (start,))
            obsolete = [row for row in db.execute(f"SELECT DISTINCT author FROM {table}") if row[0] not in members]
            db.executemany(f"DELETE FROM {table} WHERE author=?", obsolete)
        if state.get("scope") != scope:
            db.execute("DELETE FROM discord_staging")
            state = {"scope": scope}
        state["floor"] = max(start, state.get("floor", 0))
        _save(db, state)


def stats(db: sqlite3.Connection) -> dict:
    guild_id, channel_id = _ids_for_target()
    state = {}
    count, authors, oldest, newest = 0, 0, None, None
    if _exists(db):
        state = _state(db)
        count, authors, oldest, newest = db.execute(
            "SELECT COUNT(*), COUNT(DISTINCT author), MIN(at), MAX(at) FROM discord_messages WHERE at>=?",
            (_cutoff(None),)).fetchone()
    job = state.get("job", state)
    return dict(messages=count, authors=authors, oldest=oldest, newest=newest,
                last_sync=state.get("last_sync"), last_full=state.get("last_full"),
                in_progress="job" in state, pages=job.get("pages", 0), scanned=job.get("scanned", 0),
                guild_id=guild_id, channel_id=channel_id)


def iter_discord(db: sqlite3.Connection):
    """Yield the latest complete snapshot. No connection to Discord is made."""
    if _exists(db):
        for mid, at, uid, fingerprint, length, words, quality in db.execute(
                "SELECT * FROM discord_messages WHERE at>=? ORDER BY at, id", (_cutoff(None),)):
            yield dict(source="discord", id=mid, at=at, author=uid, fingerprint=fingerprint,
                       length=length, words=words, quality=bool(quality))


def sync(db: sqlite3.Connection, token: str, full=False, *, member_ids, since=None) -> dict:
    """Reconcile the configured channel, looking back up to 30 days.

    Initial scans and membership changes require the whole scoring window.
    Subsequent scans recheck the last day for edits and deletions. Use full=True
    to reconcile older changes within the window too. Interrupted scans resume
    from their last committed page before refreshing the head of the channel.
    """
    members = _ids(member_ids)
    start = _cutoff(since)
    prune(db, members, start)
    if not members:
        return stats(db)
    _verify(token)
    state = _state(db)
    scope = hashlib.sha256(",".join(sorted(members)).encode("ascii")).hexdigest()
    if state.get("scope") != scope:
        raise DiscordError("Discord links changed during sync. Retry.")
    full = full or not state.get("last_sync") or start < state["floor"]
    job = state.get("job")
    if job and (not full or (job["full"] and job["start"] <= start)):
        resumed = True
    else:
        resumed = False
        job = dict(start=start if full else max(start, state["last_sync"] - OVERLAP),
                   full=bool(full), started=int(time.time()), before=None, pages=0, scanned=0)
        with _write(db):
            if state != _state(db):
                raise DiscordError("Concurrent Discord sync detected.")
            db.execute("DELETE FROM discord_staging")
            state["job"] = job
            _save(db, state)
    path = "/channels/" + _ids_for_target()[1] + "/messages?limit="
    while True:
        before = job["before"]
        items = _get(token, path + "100" + ("&before=" + _id(before) if before else ""))
        records, cursor, finished = _page(items, before, members, job["start"])
        if not items:
            # Discord can return [] when Read Message History is missing.
            # Do not mistake missing permissions for deletion of all messages.
            probe = _get(token, path + "1") if before else []
            if not probe:
                raise DiscordError("No history returned. Check View Channel and Read Message History on a nonempty channel.")
            _page(probe, None, members, job["start"])
        with _write(db):
            if state != _state(db):
                raise DiscordError("Sync state or links changed. Retry.")
            db.executemany("INSERT INTO discord_staging VALUES (?,?,?,?,?,?,?)", records)
            job.update(before=cursor, pages=job["pages"] + 1, scanned=job["scanned"] + len(items))
            if finished:
                db.execute("DELETE FROM discord_messages WHERE at>=?", (job["start"],))
                db.execute("INSERT INTO discord_messages SELECT * FROM discord_staging WHERE at>=?", (start,))
                db.execute("DELETE FROM discord_staging")
                del state["job"]
                state.update(last_sync=job["started"], floor=start, pages=job["pages"], scanned=job["scanned"])
                if job["full"]:
                    state["last_full"] = job["started"]
            _save(db, state)
        if finished:
            break
    if resumed:
        return sync(db, token, member_ids=members, since=start)
    return stats(db)
