"""Desktop integration. Use one verified channel, independent relay and reader jobs."""
from dataclasses import dataclass, field
import json
from pathlib import Path
import re
import sys
from tempfile import NamedTemporaryFile
import threading
import time

import guild_credentials as vault
from guild_relay_worker import DiscordTransport, LiveFeed, RelayError, parse_channel_url, run_relay

BOT_DIR = Path(__file__).resolve().parent / "guild-activity-bot"
sys.path.insert(0, str(BOT_DIR))
import bot
import game_activity
import guild_sync
import member_controls


class SetupError(Exception):
    """Fixed error text suitable for an operator."""


def discord_id(value):
    if not re.fullmatch("[1-9][0-9]{14,19}", value) or int(value) >= 2**64:
        raise SetupError("Use the full Discord IDs from the channel link and bot application.")
    return value


def scope(channel_link):
    ids = tuple(discord_id(v) for v in parse_channel_url(channel_link))
    if ids[0] == ids[1]:
        raise SetupError("Select a server text channel.")
    return ids


def relay_defaults():
    """Keep the verified relay selection separate from the activity profile and secrets."""
    path = bot.PRIVATE / "relay.json"
    if not path.exists() and not path.is_symlink():
        return {}
    try:
        if path.is_symlink() or path.stat().st_size > 4096:
            raise ValueError
        data = json.loads(path.read_text(encoding="utf-8"))
        if (not isinstance(data, dict) or set(data) != {"link", "character", "guild", "catch_up"}
                or type(data["catch_up"]) is not bool):
            raise ValueError
        scope(data["link"])
        LiveFeed(data["character"], data["guild"])
        return data
    except (OSError, ValueError, SetupError, RelayError):
        raise SetupError("Check private/relay.json. The existing file was left intact.") from None


def save_relay(req, ids):
    """Persist only non-secret defaults after verification, without changing member links."""
    check_scope(ids)
    folder = bot.PRIVATE
    folder.mkdir(exist_ok=True)
    data = dict(link="https://discord.com/channels/" + "/".join(ids),
                character=req.character, guild=req.guild, catch_up=req.catch_up)
    tmp = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=folder, delete=False) as f:
            tmp = Path(f.name)
            json.dump(data, f, ensure_ascii=False)
        tmp.replace(folder / "relay.json")
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)


def settings():
    """Only read non-secret defaults. Other channels need separate installations."""
    folder = bot.PRIVATE
    path = folder / "config.json"
    app = folder / "application.txt"
    link = relay_defaults().get("link", "")
    if path.is_file():
        cfg, _ = bot.configuration(path)
        if link and scope(link) != (cfg["guild_id"], cfg["channel_id"]):
            raise SetupError("The saved relay and activity channels differ. Check the private folder.")
        link = f"https://discord.com/channels/{cfg['guild_id']}/{cfg['channel_id']}"
    return link, discord_id(app.read_text(encoding="ascii").strip()) if app.is_file() else ""


def check_scope(ids, application=""):
    link, saved_app = settings()
    if link and scope(link) != ids:
        raise SetupError("This folder is paired to another channel. Use a separate copy for each channel.")
    if application and saved_app and application != saved_app:
        raise SetupError("This folder uses another bot application. Check the application ID.")


def initialize(ids, app_id):
    """Pin a validated channel once. Never rewrite the existing member list."""
    folder = bot.PRIVATE
    folder.mkdir(exist_ok=True)
    if (folder / "config.json").is_file() and (folder / "application.txt").is_file():
        check_scope(ids, app_id)
        return
    with bot.exclusive_cycle(folder):
        check_scope(ids, app_id)
        path = folder / "config.json"
        if not path.exists():
            cfg = dict(guild_id=ids[0], channel_id=ids[1], poll_seconds=900, history_days=60, members=[])
            with path.open("x", encoding="utf-8") as f:
                json.dump(cfg, f, indent=2)
        app = folder / "application.txt"
        if not app.exists():
            with app.open("x", encoding="ascii") as f:
                f.write(app_id + "\n")


@dataclass(frozen=True)
class Request:
    link: str
    app_id: str = ""
    guild: str = ""
    character: str = ""
    webhook: str = field(default="", repr=False)
    token: str = field(default="", repr=False)
    catch_up: bool = False
    remember: bool = False
    legacy: bool = False


@dataclass(frozen=True)
class Session:
    ids: tuple[str, str]
    app_id: str
    token: str = field(repr=False)
    webhook: str = field(repr=False)
    notice: str = ""


def prepare(req, relay, sync, stop):
    """Verify all requested destinations before starting either job or saving secrets."""
    if not (relay or sync):
        raise SetupError("Select a service.")
    ids = scope(req.link)
    needs_token = sync or (relay and req.catch_up)
    app = discord_id(req.app_id) if needs_token else ""
    check_scope(ids, app)
    webhook = token = ""
    if relay:
        if not req.character or not req.guild:
            raise SetupError("Enter the WoW character and guild names first.")
        LiveFeed(req.character, req.guild)
        webhook = req.webhook or vault.load("webhook", ids[1])
        if not webhook:
            raise SetupError("Enter the webhook for this channel.")
        transport = DiscordTransport(webhook, req.link)
        if not transport.verify(lambda: not stop.is_set(), stop):
            raise SetupError("Webhook check stopped.")
    if needs_token:
        if req.legacy:
            if req.token:
                raise SetupError("Leave the token blank when importing an earlier saved bot.")
            token = vault.load_legacy_bot(app, req.guild)
        else:
            token = req.token or vault.load("bot", app)
        if not token:
            raise SetupError("No saved bot found. Enter its token in the masked field.")
        intent = guild_sync.validate_identity(token, *ids, app)
        if relay and req.catch_up and not intent:
            raise SetupError("Catch-up needs Message Content Intent on the selected bot.")
    if stop.is_set():
        raise SetupError("Start cancelled.")
    if needs_token:
        initialize(ids, app)
    notice = "Channel verified."
    if req.remember:
        if relay:
            try:
                save_relay(req, ids)
            except OSError:
                raise SetupError("Unable to save relay settings. Check the private folder or turn off Remember.") from None
        try:
            if token and (req.token or req.legacy):
                vault.remember_validated("bot", app, token)
            if webhook and req.webhook:
                vault.remember_validated("webhook", ids[1], webhook)
            notice = "Verified. Credentials available in Windows Credential Manager."
        except vault.StoreError:
            notice = "Verified. Windows could not confirm storage. This session can continue."
    return Session(ids, app, token, webhook, notice)


def relay_loop(session, hwnd, character, guild, catch_up, stop, status):
    link = "https://discord.com/channels/" + "/".join(session.ids)
    run_relay(session.webhook, hwnd, character, guild, link, stop, status,
              reader_token=session.token if catch_up else "", catch_up=catch_up,
              record=lambda rows: game_activity.record(bot.PRIVATE, session.ids, rows))


def sync_loop(session, stop, wake, status):
    def progress(n):
        if stop.is_set():
            raise guild_sync.SyncError("Sync stopped.")
        status(f"Reading the selected channel · {n:,} posts checked")
    while not stop.is_set():
        wake.clear()
        status("Checking Discord and refreshing activity…")
        check_scope(session.ids, session.app_id)
        result = guild_sync.sync(session.token, *session.ids, session.app_id, progress)
        if stop.is_set():
            break
        delay = result["poll_seconds"]
        activity = (f"{result['linked']} linked · {result['scored']} scoring"
                    if result["intent"] else "Counts only · enable Message Content Intent for Discord XP")
        status(f"{time.strftime('%H:%M')} · {result['history_days']} days · {result['total']:,} posts · "
               f"{result['relay']:,} webhooks\n{activity} · every {delay // 60} min")
        wake.wait(delay)
    status("Sync stopped.")


def safe_message(error):
    if isinstance(error, (vault.StoreError, SetupError, RelayError, guild_sync.SyncError)):
        return str(error)
    return "Check local storage, bot settings and connectivity, then retry."
