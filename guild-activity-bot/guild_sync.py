"""One read-only desktop sync. Aggregate volume and opted-in XP stay separate."""
from contextlib import closing
from contextvars import Context
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import tempfile
import time

import bot
import discord_reader as reader


class SyncError(RuntimeError):
    """A fixed message safe to display in the desktop window."""


def _check_inputs(token, guild_id, channel_id, application_id):
    if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{20,512}", token):
        raise SyncError("Enter the bot token only, without a prefix, URL or whitespace.")
    for value in (guild_id, channel_id, application_id):
        if (not isinstance(value, str) or not re.fullmatch("[1-9][0-9]{14,19}", value)
                or int(value) >= 2**64):
            raise SyncError("Check the Discord server, channel and application IDs.")
    if guild_id == channel_id:
        raise SyncError("Server and channel IDs must be different.")


def _error(exc):
    # Do not forward exception details or response text into status messages.
    for prefix, message in (
        ("Bot token rejected", "Discord rejected the bot token. Check the token and retry."),
        ("Application identity", "Bot application mismatch. Check the application ID and token."),
        ("Channel identity", "Discord did not confirm the selected server and channel."),
        ("Check the bot install", "Check bot installation, View Channel and Read Message History."),
        ("No history returned", "No history visible. Check permissions and select a nonempty channel."),
        ("Cannot lock", "An activity update is busy. Retry when it finishes."),
        ("This Discord cache", "The saved activity belongs to a different channel. Use a separate folder."),
    ):
        if str(exc).startswith(prefix):
            return SyncError(message)
    return SyncError("Discord sync was interrupted. Check the connection and retry.")


def validate_identity(token, guild_id, channel_id, application_id):
    """Confirm the first-run target without saving anything. Return content intent."""
    _check_inputs(token, guild_id, channel_id, application_id)

    def verify():
        reader.configure(guild_id, channel_id)
        return reader._verify(token, application_id=application_id, require_content=False)

    try:
        return Context().run(verify)
    except reader.DiscordError as exc:
        raise _error(exc) from None
    except Exception:
        raise SyncError("Could not verify the selected bot and channel. Retry.") from None


_DAY = 86400
_KINDS = ("relay", "native", "other")


class _Counts:
    """Share validated XP pages from the head. Fetch only missing count pages."""

    def __init__(self, path, progress):
        self.path = path
        self.progress = progress
        self.target = reader._ids_for_target()
        self.scope = hashlib.sha256("/".join(self.target).encode("ascii")).hexdigest()
        self.today = int(time.time()) // _DAY
        self.dates = range(self.today + 1 - reader.history_days(), self.today + 1)
        self.days = self._prior()
        self.first = self.today - 1 if self.days else self.dates.start
        for day in range(self.first, self.today + 1):
            self.days[str(day)] = dict.fromkeys(_KINDS, 0)
        self.before = None
        self.scanned = 0
        self.finished = False

    def _prior(self):
        # The first pass of each UTC date recounts all days. Other passes
        # replace today and yesterday to pick up recent deletions.
        try:
            prior = json.loads(self.path.read_text(encoding="utf-8"))
            days = prior["days"]
            if (prior["scope"] == self.scope and isinstance(days, dict)
                    and set(days) == {str(day) for day in self.dates}
                    and all(isinstance(row, dict) and set(row) == set(_KINDS)
                            and all(type(n) is int and n >= 0 for n in row.values())
                            for row in days.values())):
                return days
        except (FileNotFoundError, ValueError, KeyError, TypeError, RecursionError):
            pass
        return {}

    def page(self, items, *, resumed=False):
        if not self.finished and not resumed:
            # The XP cutoff can be more recent than the aggregate cutoff.
            # Validate metadata for every item that will contribute to totals.
            _, self.before, self.finished = reader._page(items, self.before, set(), self.first * _DAY)
            for item in items:
                day = ((int(item["id"]) >> 22) + 1420070400000) // (_DAY * 1000)
                if day < self.first:
                    break
                if day > self.today:
                    raise SyncError("The UTC date changed during sync. Retry.")
                kind = "relay" if item.get("webhook_id") else "native" if reader.native_message(item) else "other"
                self.days[str(day)][kind] += 1
        self.scanned += len(items)
        if self.progress is not None and items:
            self.progress(self.scanned)
        if reader._ids_for_target() != self.target:
            raise SyncError("The selected channel changed. Restart sync.")

    def finish(self, token):
        # No second read when the XP pass already covered the counting window.
        while not self.finished:
            items, _, _, _ = reader._history_page(token, self.before, set(), self.first * _DAY)
            self.page(items)
        counts = {kind: sum(day[kind] for day in self.days.values()) for kind in _KINDS}
        return dict(total=sum(counts.values()), **counts)

    def save(self):
        f = tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.path.parent, delete=False)
        try:
            with f:
                json.dump(dict(scope=self.scope, days=self.days), f)
            os.replace(f.name, self.path)
        finally:
            Path(f.name).unlink(missing_ok=True)


def _settings(path, guild_id, channel_id):
    cfg, names = bot.configuration(path)
    if (cfg["guild_id"], cfg["channel_id"]) != (guild_id, channel_id):
        raise SyncError("The selected channel differs from the saved bot settings.")
    return cfg, names


def sync(token, guild_id, channel_id, application_id, progress=None):
    """Verify scope, reconcile opted-in activity and return channel totals.

    Run on a worker thread. Progress receives an integer count of inspected
    messages. Webhook posts are counted as relay volume, never Discord XP.
    """
    _check_inputs(token, guild_id, channel_id, application_id)
    folder = bot.PRIVATE
    path = folder / "config.json"
    try:
        with bot.exclusive_cycle(folder):
            cfg, names = _settings(path, guild_id, channel_id)
            counts = _Counts(folder / "channel-counts.json", progress)
            with closing(sqlite3.connect(folder / "activity.sqlite3", timeout=5)) as db:
                try:
                    scan = reader.sync(db, token, member_ids=set(names),
                                       application_id=application_id, count_page=counts.page)
                    totals = counts.finish(token)
                finally:
                    # Recheck consent even when the network failed or a scan resumed.
                    _settings(path, guild_id, channel_id)
                    latest, names, _, scored = bot.refresh(folder, path, db)
                if latest != cfg:
                    raise SyncError("The bot settings changed during sync. Retry with the updated links.")
                counts.save()
                return dict(**totals, linked=len(names), scored=scored, intent=scan["intent"],
                            history_days=reader.history_days(), poll_seconds=cfg["poll_seconds"])
    except SyncError:
        raise
    except reader.DiscordError as exc:
        raise _error(exc) from None
    except Exception:
        raise SyncError("Sync stopped. Check the private bot settings and local storage.") from None
