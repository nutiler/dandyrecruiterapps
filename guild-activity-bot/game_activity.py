"""Score confirmed relay deliveries without retaining message text or game logs."""
from contextlib import closing
import sqlite3
import time
import unicodedata

import discord_reader as reader
from activity_text import features


def _key(name):
    return " ".join(unicodedata.normalize("NFC", name).casefold().split())


def _members(cfg, names):
    return {_key(names[row["discord_id"]]): row["discord_id"] for row in cfg["members"]
            if row.get("opt_in") is True and row.get("wow_opt_in") is True
            and row["discord_id"] in names}


def _since(cfg, now):
    return (now // 86400 + 1 - cfg.get("history_days", 30)) * 86400


def _table(db):
    db.execute("""CREATE TABLE IF NOT EXISTS relay_activity (
        guild TEXT NOT NULL, channel TEXT NOT NULL, event TEXT NOT NULL,
        author TEXT NOT NULL, character TEXT NOT NULL, at INTEGER NOT NULL,
        fingerprint TEXT NOT NULL, PRIMARY KEY (guild,channel,event))""")


def prune(db, cfg, names, now):
    """On revocation or reassignment discard the old character's local events."""
    current = _members(cfg, names)
    scope = (cfg["guild_id"], cfg["channel_id"])
    with db:
        _table(db)
        db.execute("DELETE FROM relay_activity WHERE guild=? AND channel=? AND at<?",
                   (*scope, _since(cfg, now)))
        expired = [(uid, char) for uid, char in db.execute(
            "SELECT DISTINCT author,character FROM relay_activity WHERE guild=? AND channel=?", scope)
            if current.get(char) != uid]
        db.executemany("DELETE FROM relay_activity WHERE guild=? AND channel=? AND author=? AND character=?",
                       [(*scope, uid, char) for uid, char in expired])


def iter_events(db, cfg, names):
    current = _members(cfg, names)
    for event, uid, name, at, fp in db.execute(
            "SELECT event,author,character,at,fingerprint FROM relay_activity WHERE guild=? AND channel=?",
            (cfg["guild_id"], cfg["channel_id"])):
        if current.get(name) == uid:
            yield dict(source="wow", id="wow:" + event, author=uid, at=at, fingerprint=fp, quality=True)


def record(folder, scope, lines):
    """Accept (event key, UTC seconds, verified game sender, body) from a confirmed receipt.

    Read current opt-ins inside the write transaction. Revocation also refreshes
    this database. A scoring failure must never cause a webhook to be retried.
    """
    from bot import configuration
    path = folder / "config.json"
    if not path.is_file():
        return 0
    with closing(sqlite3.connect(folder / "activity.sqlite3", timeout=2)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        cfg, names = configuration(path)
        if (cfg["guild_id"], cfg["channel_id"]) != scope:
            raise ValueError("Activity channel changed")
        # Configuration can be edited independently of the database. Validate
        # the existing Discord cache inside this transaction without committing.
        reader.stats(db)
        now = int(time.time())
        members = _members(cfg, names)
        _table(db)
        # A relay can deliver before the first Discord scan creates its state.
        previous = db.execute("SELECT guild, channel FROM relay_activity LIMIT 1").fetchone()
        if previous is not None and previous != scope:
            raise ValueError("The relay cache belongs to another channel.")
        for event_id, at, sender, text in lines:
            name = _key(sender)
            if name not in members or not _since(cfg, now) <= at <= now:
                continue
            data = features(text)
            if data["quality"]:
                db.execute("INSERT OR IGNORE INTO relay_activity VALUES (?,?,?,?,?,?,?)",
                           (*scope, event_id, members[name], name, at, data["fingerprint"]))
        return db.total_changes
