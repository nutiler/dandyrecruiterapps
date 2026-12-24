"""Read DandyRecruiter's foreground guild panel and deliver newly observed messages."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
from contextlib import ExitStack
from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache
from http.client import HTTPException
import importlib.util
import json
from pathlib import Path, PureWindowsPath
from queue import Empty, Queue
import re
import struct
import sys
import threading
from time import monotonic, time
from urllib import error, request
import zlib

from guild_relay_checkpoint import Checkpoint, CheckpointError
from guild_relay_history import HistoryHeader, HistoryPage, HistoryPiece, NO_HISTORY_ID, decode_history
from guild_relay_reconcile import Capture, DiscordHistoryReader, ReaderPaused, ReconcileError, post_fingerprint, reconcile
from guild_relay_spool import BATCH_SIZE, LiveSpool, SpoolError


COLS, ROWS, CELL = 60, 16, 4
WIDTH, HEIGHT = COLS * CELL, ROWS * CELL
LEFT, TOP = 12, 12
PANEL_BYTES = COLS * ROWS // 2
HEADER = struct.Struct(">4sHI")
POLL_SECONDS = 0.05
STALE_SECONDS = 3.0
HISTORY_WAIT_SECONDS = 10.0
HISTORY_STALL_SECONDS = 120.0
GROUP_SECONDS = 1.5
REQUEST_TIMEOUT = 12
MAX_TEXT_BYTES = 12_000
MAX_PARTS = 64
MAX_SCOPE_LENGTH = 96
CHANNEL_URL = re.compile(
    r"https://(?:(?:canary|ptb)\.)?discord\.com/channels/([1-9][0-9]{0,19})/([1-9][0-9]{0,19})/?"
)


class RelayError(Exception):
    """A localized failure message without URLs, credentials, or chat text."""


@lru_cache(maxsize=1)
def formatter():
    here = Path(__file__).resolve().parent
    source = here / "send_history.py"
    if not source.is_file():
        raise RelayError("The Discord formatter is missing beside the relay application.")
    spec = importlib.util.spec_from_file_location("_dandy_relay_formatter", source)
    if spec is None or spec.loader is None:
        raise RelayError("The Discord formatter could not be loaded.")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    try:
        spec.loader.exec_module(module)
    except (OSError, ValueError, AttributeError) as exc:
        raise RelayError("The Discord formatter could not be loaded.") from exc
    return module


@dataclass(frozen=True)
class Heartbeat:
    session: str
    owner: str
    guild: str
    realm: str
    allowed: bool
    watermark: int
    pulse: int


@dataclass(frozen=True)
class Piece:
    session: str
    seq: int
    part: int
    total: int
    sender: str
    character_class: str
    race: str
    sex: int | None
    chunk: bytes

    @property
    def identity(self):
        return self.seq, self.total, self.sender, self.character_class, self.race, self.sex


def _label(data, maximum, *, empty=False):
    value = data.decode("utf-8")
    if not empty and not value.strip():
        raise ValueError()
    if len(value) > maximum or any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise ValueError()
    if "|K" in value:
        raise ValueError()
    return value


def _scope_label(value):
    if isinstance(value, str):
        try:
            return _label(value.strip().encode("utf-8"), MAX_SCOPE_LENGTH).casefold()
        except ValueError:
            pass
    raise RelayError("Enter a valid WoW character name and guild name.")


def parse_channel_url(value):
    """Return the Discord server and channel IDs from Copy Channel Link."""
    match = CHANNEL_URL.fullmatch(value.strip()) if isinstance(value, str) else None
    if match is None:
        raise RelayError("Paste the HTTPS channel link copied from the Discord server channel.")
    return match.groups()


def _integer(data, minimum=0, maximum=(1 << 53) - 1):
    if not data or len(data) > 16 or not data.isdigit():
        raise ValueError()
    number = int(data)
    if not minimum <= number <= maximum:
        raise ValueError()
    return number


def display_sender(sender, realm):
    """Keep cross-realm and unknown-realm labels intact."""
    name, separator, suffix = sender.partition("-")
    expected = "".join(realm.split()).casefold()
    if separator and name.strip() and expected and "".join(suffix.split()).casefold() == expected:
        return name
    return sender


def decode_packet(data):
    """Return a recognized frame or None for obscured, torn, or invalid pixels."""
    if len(data) != PANEL_BYTES:
        return None
    marker, size, crc = HEADER.unpack_from(data)
    if marker != b"DGR1" or not 0 < size <= PANEL_BYTES - HEADER.size:
        return None
    body = data[HEADER.size:HEADER.size + size]
    if zlib.adler32(body) != crc:
        return None
    if body[:2] in (b"C\0", b"R\0"):
        return decode_history(bytes(body))
    try:
        tag, session, *fields = body.split(b"\0", 8)
        if re.fullmatch(rb"[A-Za-z0-9_-]{1,80}", session) is None:
            return None
        session = session.decode("ascii")
        if tag == b"H" and len(fields) == 6:
            owner, guild, realm, allowed, watermark, pulse = fields
            if allowed not in (b"0", b"1"):
                return None
            return Heartbeat(session, _label(owner, MAX_SCOPE_LENGTH), _label(guild, MAX_SCOPE_LENGTH),
                             _label(realm, 80, empty=True),
                             allowed == b"1", _integer(watermark), _integer(pulse, 1))
        if tag != b"M" or len(fields) != 7:
            return None
        seq, parts, sender, character_class, race, sex, chunk = fields
        part, total = map(lambda value: _integer(value, 1, MAX_PARTS), parts.split(b"/"))
        if part > total or not chunk or b"\0" in chunk or sex not in (b"", b"2", b"3"):
            return None
        if character_class and re.fullmatch(rb"[A-Z_]{1,32}", character_class) is None:
            return None
        return Piece(session, _integer(seq, 1), part, total, _label(sender, 200),
                     character_class.decode("ascii"), _label(race, 40, empty=True),
                     int(sex) if sex else None, chunk)
    except (ValueError, UnicodeError):
        return None


def decode_panel(bgra):
    """Read the center of each physical 4×4 cell from a top-down BGRA bitmap."""
    if len(bgra) != WIDTH * HEIGHT * 4:
        return None
    data = bytearray(PANEL_BYTES)
    for row in range(ROWS):
        for col in range(COLS):
            offset = ((row * CELL + CELL // 2) * WIDTH + col * CELL + CELL // 2) * 4
            blue, green, red = bgra[offset:offset + 3]
            r, g = (red + 42) // 85, (green + 42) // 85
            if blue > 24 or abs(red - r * 85) > 24 or abs(green - g * 85) > 24:
                return None
            nibble = r * 4 + g
            index = row * COLS + col
            data[index // 2] |= nibble << (0 if index % 2 else 4)
    return decode_packet(data)


class LiveFeed:
    """Arm only after two new heartbeats and discard any lines from before arming."""

    def __init__(self, expected_character, expected_guild):
        self.expected_scope = (_scope_label(expected_character), _scope_label(expected_guild))
        self.scope = None
        self.pulse = 0
        self.observed_watermark = 0
        self.sequence = 0
        self.good_beats = 0
        self.heard_at = None
        self.generation = 0
        self.first_piece = None
        self.chunks = []

    def active(self, now):
        return (self.good_beats == 2 and self.heard_at is not None
                and now - self.heard_at < STALE_SECONDS)

    def disarm(self):
        self.good_beats = 0
        self.heard_at = None
        self.first_piece = None
        self.chunks.clear()

    def expire(self, now):
        if self.heard_at is not None and now - self.heard_at >= STALE_SECONDS:
            self.disarm()

    def ingest(self, frame, now):
        self.expire(now)
        if isinstance(frame, Heartbeat):
            self._heartbeat(frame, now)
            return None
        if not isinstance(frame, Piece) or not self.active(now) or frame.session != self.scope.session:
            return None
        return self._piece(frame)

    def _heartbeat(self, frame, now):
        if self.scope is None or self.scope.session != frame.session:
            self.disarm()
            self.scope = frame
            self.pulse = self.observed_watermark = self.sequence = 0
        if frame.pulse <= self.pulse:
            return
        self.scope = frame
        self.pulse = frame.pulse
        observed_scope = (frame.owner.casefold(), frame.guild.casefold())
        if not frame.allowed or observed_scope != self.expected_scope or frame.watermark < self.observed_watermark:
            self.disarm()
            return
        self.observed_watermark = frame.watermark
        self.heard_at = now
        if self.good_beats < 2:
            self.good_beats += 1
            if self.good_beats == 2:
                self.sequence = max(self.sequence, frame.watermark)
                self.generation += 1

    def _piece(self, frame):
        if frame.seq <= self.sequence:
            return None
        if self.first_piece is not None and frame.seq < self.first_piece.seq:
            return None
        if self.first_piece is None or frame.seq != self.first_piece.seq:
            self.first_piece = frame if frame.part == 1 else None
            self.chunks.clear()
        if self.first_piece is None:
            self.sequence = frame.seq
            return None
        index = frame.part - 1
        if frame.identity != self.first_piece.identity or index > len(self.chunks):
            self.sequence = frame.seq
            self.first_piece = None
            self.chunks.clear()
            return None
        if index < len(self.chunks):
            if self.chunks[index] != frame.chunk:
                self.sequence = frame.seq
                self.first_piece = None
                self.chunks.clear()
            return None
        self.chunks.append(frame.chunk)
        if frame.part < frame.total:
            return None
        data = b"".join(self.chunks)
        self.sequence = frame.seq
        self.first_piece = None
        self.chunks.clear()
        if len(data) > MAX_TEXT_BYTES or b"|K" in data:
            return None
        try:
            body = data.decode("utf-8")
        except UnicodeError:
            return None
        fmt = formatter()
        entry = _relay_entry(frame.seq, frame.sender, body, frame.character_class, frame.race, frame.sex, self.scope.realm)
        try:
            fmt.entry_description(entry)
        except fmt.SenderError:
            return None
        return entry


class Groups:
    """Limit the delay for adjacent lines, including uninterrupted bursts."""

    def __init__(self):
        self.entries = []
        self.until = 0.0
        self.size = 0

    def take(self):
        entries = tuple(self.entries)
        self.entries.clear()
        self.until = 0.0
        self.size = 0
        return entries

    def offer(self, entry, now):
        fmt = formatter()
        size = fmt.description_length(fmt.entry_description(entry))
        group = ()
        if self.entries and (now >= self.until
                             or entry.id != self.entries[-1].id + 1
                             or fmt.group_identity(self.entries[0]) != fmt.group_identity(entry)
                             or self.size + 1 + size > fmt.MAX_DESCRIPTION):
            group = self.take()
        if not self.entries:
            self.until = now + GROUP_SECONDS
        self.size += size + bool(self.entries)
        self.entries.append(entry)
        return group


def _relay_entry(index, sender, body, character_class, race, sex, realm):
    fmt = formatter()
    kind = character_class if character_class in fmt.CLASS_COLORS or character_class == "GUILD_EVENT" else None
    return fmt.Entry(index, display_sender(sender, realm), body, kind, race or None, sex)


class BitmapInfo(ctypes.Structure):
    _fields_ = [
        ("size", wintypes.DWORD), ("width", wintypes.LONG), ("height", wintypes.LONG),
        ("planes", wintypes.WORD), ("bit_count", wintypes.WORD), ("compression", wintypes.DWORD),
        ("image_size", wintypes.DWORD), ("x_resolution", wintypes.LONG), ("y_resolution", wintypes.LONG),
        ("colors_used", wintypes.DWORD), ("important_colors", wintypes.DWORD),
        ("color_table", wintypes.DWORD),
    ]


def _bind(dll, name, result, *args):
    function = getattr(dll, name)
    function.restype = result
    function.argtypes = args
    return function


def enable_dpi_awareness():
    """Call before opening Tk so the panel dimensions stay in physical pixels."""
    if sys.platform != "win32":
        return
    user = ctypes.WinDLL("user32", use_last_error=True)
    if hasattr(user, "SetProcessDpiAwarenessContext"):
        enable = _bind(user, "SetProcessDpiAwarenessContext", wintypes.BOOL, wintypes.HANDLE)
        if enable(ctypes.c_void_p(-4)):
            return
    user.SetProcessDPIAware()


class WindowsPanel:
    """Capture just the visible relay rectangle for the chosen Forever window."""

    def __init__(self, hwnd):
        if sys.platform != "win32" or type(hwnd) is not int or hwnd <= 0:
            raise RelayError("Select a World of Warcraft Forever window on Windows.")
        self.hwnd = hwnd
        self.user = ctypes.WinDLL("user32", use_last_error=True)
        self.kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        self.gdi = ctypes.WinDLL("gdi32", use_last_error=True)
        integer, handle, boolean = wintypes.DWORD, wintypes.HANDLE, wintypes.BOOL
        self.foreground_window = _bind(self.user, "GetForegroundWindow", wintypes.HWND)
        self.window_process = _bind(self.user, "GetWindowThreadProcessId", integer, wintypes.HWND,
                                    ctypes.POINTER(integer))
        self.client_rect = _bind(self.user, "GetClientRect", boolean, wintypes.HWND,
                                 ctypes.POINTER(wintypes.RECT))
        self.client_to_screen = _bind(self.user, "ClientToScreen", boolean, wintypes.HWND,
                                      ctypes.POINTER(wintypes.POINT))
        self.get_dc = _bind(self.user, "GetDC", handle, wintypes.HWND)
        self.release_dc = _bind(self.user, "ReleaseDC", ctypes.c_int, wintypes.HWND, handle)
        self.make_dc = _bind(self.gdi, "CreateCompatibleDC", handle, handle)
        self.make_bitmap = _bind(self.gdi, "CreateDIBSection", handle, handle, ctypes.POINTER(BitmapInfo),
                                 integer, ctypes.POINTER(ctypes.c_void_p), handle, integer)
        self.select_bitmap = _bind(self.gdi, "SelectObject", handle, handle, handle)
        self.blit = _bind(self.gdi, "BitBlt", boolean, handle, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                          ctypes.c_int, handle, ctypes.c_int, ctypes.c_int, integer)
        self.flush = _bind(self.gdi, "GdiFlush", boolean)
        self.delete_bitmap = _bind(self.gdi, "DeleteObject", boolean, handle)
        self.delete_dc = _bind(self.gdi, "DeleteDC", boolean, handle)
        self.close_handle = _bind(self.kernel, "CloseHandle", boolean, handle)
        self.make_mutex = _bind(self.kernel, "CreateMutexW", handle, ctypes.c_void_p, boolean, wintypes.LPCWSTR)
        self.set_dpi = _bind(self.user, "SetThreadDpiAwarenessContext", handle, handle)
        self.pid = self._pid()
        self._check_executable()
        self.screen = self.dib = self.bitmap = self.old_bitmap = self.mutex = self.dpi_before = None
        self.pixels = ctypes.c_void_p()

    def _pid(self):
        value = wintypes.DWORD()
        self.window_process(self.hwnd, ctypes.byref(value))
        return value.value

    def _check_executable(self):
        handle = wintypes.HANDLE
        open_process = _bind(self.kernel, "OpenProcess", handle, wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        query_image = _bind(self.kernel, "QueryFullProcessImageNameW", wintypes.BOOL, handle, wintypes.DWORD,
                            wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD))
        process = open_process(0x1000, False, self.pid)
        if not process:
            raise RelayError("The selected window is unavailable.")
        try:
            size = wintypes.DWORD(32768)
            image = ctypes.create_unicode_buffer(size.value)
            if not query_image(process, 0, image, ctypes.byref(size)):
                raise RelayError("The selected window could not be verified.")
            path = PureWindowsPath(image.value)
            if path.name.casefold() != "wow.exe" or path.parent.name.casefold() != "_forever_":
                raise RelayError("The selected window must belong to World of Warcraft Forever.")
        finally:
            self.close_handle(process)

    def open(self, *, exclusive):
        if exclusive:
            ctypes.set_last_error(0)
            self.mutex = self.make_mutex(None, False, f"Local\\DandyRecruiterGuildRelay-{self.pid}")
            if not self.mutex or ctypes.get_last_error() == 183:
                self.close()
                raise RelayError("A guild relay is already running for this WoW client.")
        self.dpi_before = self.set_dpi(ctypes.c_void_p(-4))
        if not self.dpi_before:
            self.close()
            raise RelayError("Physical screen coordinates are unavailable.")
        try:
            self.screen = self.get_dc(None)
            self.dib = self.make_dc(self.screen) if self.screen else None
            info = BitmapInfo(40, WIDTH, -HEIGHT, 1, 32)
            self.bitmap = self.make_bitmap(self.dib, ctypes.byref(info), 0, ctypes.byref(self.pixels), None, 0) if self.dib else None
            self.old_bitmap = self.select_bitmap(self.dib, self.bitmap) if self.bitmap else None
            if not self.old_bitmap or not self.pixels.value:
                raise RelayError("The foreground guild panel could not be opened.")
            return self
        except BaseException:
            self.close()
            raise

    def close(self):
        if self.old_bitmap:
            self.select_bitmap(self.dib, self.old_bitmap)
        if self.bitmap:
            self.delete_bitmap(self.bitmap)
        if self.dib:
            self.delete_dc(self.dib)
        if self.screen:
            self.release_dc(None, self.screen)
        if self.dpi_before:
            self.set_dpi(self.dpi_before)
        if self.mutex:
            self.close_handle(self.mutex)
        self.screen = self.dib = self.bitmap = self.old_bitmap = self.mutex = self.dpi_before = None

    def foreground(self):
        return self.foreground_window() == self.hwnd and self._pid() == self.pid

    def read(self):
        if self._pid() != self.pid:
            raise RelayError("The selected WoW window closed. Reopen the guild relay after logging in.")
        if not self.foreground():
            return None
        client = wintypes.RECT()
        point = wintypes.POINT(LEFT, TOP)
        if (not self.client_rect(self.hwnd, ctypes.byref(client))
                or client.right < LEFT + WIDTH or client.bottom < TOP + HEIGHT
                or not self.client_to_screen(self.hwnd, ctypes.byref(point))):
            return None
        if not self.blit(self.dib, 0, 0, WIDTH, HEIGHT, self.screen, point.x, point.y, 0x00CC0020) or not self.flush():
            return None
        return ctypes.string_at(self.pixels, WIDTH * HEIGHT * 4) if self.foreground() else None


class DiscordTransport:
    """Verify the destination before posting and only retry explicitly rejected rate limits."""

    def __init__(self, webhook, discord_channel_url, opener=None):
        self.guild_id, self.channel_id = parse_channel_url(discord_channel_url)
        fmt = formatter()
        try:
            self.identity, self.endpoint = fmt.validate_webhook(webhook)
        except fmt.SenderError as exc:
            raise RelayError(str(exc)) from None
        self.opener = opener or request.build_opener(fmt.NoRedirect())
        self.verified = False
        self.resumes_at = 0.0

    def _call(self, url, method, payload=None):
        headers = {"User-Agent": "DandyRecruiterGuildRelay/1.0", "Content-Type": "application/json"}
        query = request.Request(url, data=payload, headers=headers, method=method)
        try:
            with self.opener.open(query, timeout=REQUEST_TIMEOUT) as result:
                return result.status, result.headers, result.read(65536)
        except error.HTTPError as exc:
            try:
                try:
                    body = exc.read(65536)
                except (OSError, HTTPException):
                    body = b""
                return exc.code, exc.headers, body
            finally:
                exc.close()
        except (OSError, ValueError, HTTPException):
            if method == "POST":
                raise RelayError("Discord delivery could not be confirmed. The relay stopped to avoid posting the same line twice.") from None
            raise RelayError("The Discord webhook could not be verified.") from None

    @staticmethod
    def _json(body):
        try:
            data = json.loads(body)
        except (ValueError, UnicodeError):
            return {}
        return data if isinstance(data, dict) else {}

    def _respect_limit(self, code, headers, body):
        if code == 429:
            fmt = formatter()
            seconds = fmt.duration(self._json(body).get("retry_after"), fmt.duration(headers.get("Retry-After")))
            self.resumes_at = monotonic() + seconds
            return True
        if headers.get("X-RateLimit-Remaining") == "0":
            self.resumes_at = monotonic() + formatter().duration(headers.get("X-RateLimit-Reset-After"))
        return False

    def _request(self, url, method, payload, allowed, stop, before_post=None, reject_post=None):
        while allowed():
            remaining = self.resumes_at - monotonic()
            if remaining > 0:
                stop.wait(min(remaining, 0.1))
                continue
            if before_post:
                before_post()
                if not allowed():
                    reject_post()
                    return None
            code, headers, body = self._call(url, method, payload)
            if reject_post and (code == 429 or (400 <= code < 500 and code != 408)):
                reject_post()
            if not self._respect_limit(code, headers, body):
                return code, self._json(body)
        return None

    def verify(self, allowed, stop):
        if self.verified:
            return True
        result = self._request(self.endpoint.split("?", 1)[0], "GET", None, allowed, stop)
        if result is None:
            return False
        code, data = result
        if code != 200:
            raise RelayError(f"Discord declined webhook verification (HTTP {code}).")
        if (data.get("id") != self.identity or data.get("type") != 1
                or data.get("channel_id") != self.channel_id or data.get("guild_id") != self.guild_id):
            raise RelayError("This webhook does not point to the chosen Discord channel.")
        self.verified = True
        return True

    def send(self, entries, allowed, stop, *, checkpoint=None, end=None):
        if not self.verify(allowed, stop):
            return None
        formatted = formatter().make_group_payload(entries)
        # Historical app embeds remain unchanged. Silence notifications for the live mirror.
        formatted["flags"] = 1 << 12
        payload = json.dumps(formatted, ensure_ascii=False).encode("utf-8")
        proof = post_fingerprint(formatted["username"], formatted["embeds"][0]["description"])
        before_post = (lambda: checkpoint.begin(end, proof=proof)) if checkpoint else None
        reject_post = checkpoint.cancel if checkpoint else None
        result = self._request(self.endpoint, "POST", payload, allowed, stop, before_post, reject_post)
        if result is None:
            return None
        code, data = result
        receipt = data.get("id")
        if (code == 200 and isinstance(receipt, str) and re.fullmatch(r"[1-9][0-9]{0,19}", receipt)
                and data.get("channel_id") == self.channel_id
                and data.get("guild_id", self.guild_id) == self.guild_id
                and data.get("webhook_id", self.identity) == self.identity):
            if checkpoint:
                checkpoint.confirm(receipt)
            return receipt
        if code == 408 or code >= 500 or 200 <= code < 300:
            raise RelayError("Discord delivery could not be confirmed. The relay stopped to avoid posting the same line twice.")
        raise RelayError(f"Discord rejected a guild post (HTTP {code}). The relay stopped.")


def probe_scope(hwnd: int, expected_character: str, expected_guild: str,
                stop: threading.Event | None = None, timeout: float = 5.0) -> str:
    """Confirm two fresh beats from the correct WoW client without contacting Discord."""
    stop = stop or threading.Event()
    feed = LiveFeed(expected_character, expected_guild)
    panel = WindowsPanel(hwnd).open(exclusive=False)
    deadline = monotonic() + timeout
    try:
        while not stop.is_set() and monotonic() < deadline:
            pixels = panel.read()
            now = monotonic()
            if pixels is None:
                feed.disarm()
            else:
                feed.ingest(decode_panel(pixels), now)
                if feed.active(now):
                    realm = f" ({feed.scope.realm})" if feed.scope.realm else ""
                    return f"{feed.scope.owner} in {feed.scope.guild}{realm}"
            stop.wait(POLL_SECONDS)
    finally:
        panel.close()
    raise RelayError("The foreground WoW relay panel did not match the chosen character and guild.")


def _record(callback, lines, status):
    """Local scoring is downstream of delivery. Never retry an accepted webhook."""
    if callback and lines:
        try:
            callback(lines)
        except Exception:
            status("Discord delivery confirmed. Local activity storage needs attention.")


def _live_lines(receipt, entries):
    sent_at = ((int(receipt) >> 22) + 1420070400000) // 1000
    return [(f"{receipt}/{i}", sent_at, entry.sender, entry.text)
            for i, entry in enumerate(entries) if entry.class_name != "GUILD_EVENT"]


def _journal_lines(rows, receipts, realm):
    positions = {}
    lines = []
    for row in rows:
        receipt = receipts.get(row.id)
        if not receipt:
            continue
        pos = positions.get(receipt, 0)
        positions[receipt] = pos + 1
        if row.character_class != "GUILD_EVENT":
            lines.append((f"{receipt}/{pos}", row.id[0] // 1_000_000,
                          display_sender(row.sender, realm), row.body))
    return lines


def _live_group(rows):
    if not rows:
        return (), (), None
    groups, keys = Groups(), []
    first = rows[0]
    for row in rows:
        if row.session != first.session:
            return tuple(keys), groups.take(), None
        ready = groups.offer(row.entry, row.captured_at)
        if ready:
            return tuple(keys), ready, None
        keys.append(row.key)
    now = time()
    if len(rows) == BATCH_SIZE or now >= groups.until or now < first.captured_at:
        return tuple(keys), groups.take(), None
    return (), (), groups.until - now


def _run(webhook, hwnd, expected_character, expected_guild, discord_channel_url, stop, status, *,
         verified=None, record=None):
    transport = DiscordTransport(webhook, discord_channel_url)
    feed = LiveFeed(expected_character, expected_guild)
    finished, work = threading.Event(), threading.Event()
    gate = threading.Lock()
    panel = WindowsPanel(hwnd).open(exclusive=True)
    outcome = []

    def sender(spool, realm):
        count = posts = 0
        try:
            while not finished.is_set() and not stop.is_set():
                work.clear()
                with gate:
                    generation = feed.generation

                def allowed():
                    with gate:
                        return (not finished.is_set() and not stop.is_set() and feed.generation == generation
                                and feed.active(monotonic()) and feed.scope.realm.strip().casefold() == realm
                                and panel.foreground())

                if not allowed():
                    work.wait()
                    continue
                keys, group, delay = _live_group(spool.queued_rows())
                if not group:
                    work.wait(delay)
                    continue
                receipt = transport.send(group, allowed, stop, checkpoint=spool, end=keys)
                if receipt is not None:
                    _record(record, _live_lines(receipt, group), status)
                    count += len(group)
                    posts += 1
                    line_label = "line" if count == 1 else "lines"
                    post_label = "post" if posts == 1 else "posts"
                    status(f"Live. Discord confirmed {count:,} guild {line_label} in {posts:,} {post_label}.")
        except (RelayError, SpoolError) as exc:
            outcome.append(str(exc))
        except Exception:
            outcome.append("The Discord sender stopped after an unexpected error. Captured lines remain in the local queue.")
        finally:
            finished.set()

    with ExitStack() as stack:
        spool = thread = None
        spool_realm = None
        try:
            if not transport.verify(lambda: not stop.is_set(), stop):
                status("Guild relay stopped.")
                return
            if verified:
                verified()
            status("Waiting for the chosen guild relay panel in the foreground.")
            shown_generation = 0
            while not finished.is_set() and not stop.is_set():
                pixels = panel.read()
                frame = decode_panel(pixels) if pixels is not None else None
                now = monotonic()
                with gate:
                    if pixels is None:
                        feed.disarm()
                    entry = feed.ingest(frame, now)
                    generation = feed.generation if feed.active(now) else 0
                    source = feed.scope if generation else None
                if source:
                    realm = source.realm.strip().casefold()
                    if spool is None:
                        spool = stack.enter_context(LiveSpool.open(
                            transport.guild_id, transport.channel_id, source.owner, source.guild, source.realm,
                        ))
                        spool.require_known_deliveries()
                        spool_realm = realm
                        history_scope = spool.history_scope()
                        if history_scope is not None:
                            checkpoint = stack.enter_context(Checkpoint.open(
                                transport.guild_id, transport.channel_id, history_scope, source.owner, source.guild,
                                inspect_pending=True,
                            ))
                            if checkpoint.pending:
                                raise RelayError("Catch-up has an unconfirmed Discord delivery. Resolve it in catch-up before using Live only.")
                        thread = threading.Thread(target=sender, args=(spool, spool_realm),
                                                  name="DandyRecruiter Discord sender", daemon=True)
                    if realm != spool_realm:
                        raise RelayError("The WoW realm changed. Restart the relay for the correct character and guild.")
                    if entry is not None and spool.record(source.session, entry):
                        work.set()
                if generation != shown_generation:
                    shown_generation = generation
                    status("Live. Reading new guild chat." if generation else
                           "Paused until the chosen guild relay panel returns to the foreground. Captured lines remain queued.")
                    work.set()
                if thread is not None and thread.ident is None:
                    thread.start()
                stop.wait(POLL_SECONDS)
        finally:
            finished.set()
            work.set()
            if thread is not None and thread.is_alive():
                thread.join()
            panel.close()
    if outcome:
        raise RelayError(outcome[0])
    status("Guild relay stopped.")


def _history_groups(rows, cursor, realm, confirmed=None):
    """Yield ordered missing groups or verified checkpoints for already delivered lines."""
    groups, confirmed = Groups(), confirmed or {}
    previous = confirmed_end = last_receipt = None
    for ordinal, row in enumerate(rows, 1):
        if row.id <= cursor:
            continue
        receipt = confirmed.get(row.id)
        if receipt:
            if groups.entries:
                yield previous, groups.take(), None
            confirmed_end, last_receipt = row.id, receipt
            continue
        if confirmed_end:
            yield confirmed_end, (), last_receipt
            confirmed_end = last_receipt = None
        entry = _relay_entry(ordinal, row.sender, row.body, row.character_class, row.race, row.sex, realm)
        try:
            ready = groups.offer(entry, 0)
        except formatter().SenderError:
            raise RelayError("A captured guild line cannot fit in a Discord embed. Review it before resuming.") from None
        if ready:
            yield previous, ready, None
        previous = row.id
    if confirmed_end:
        yield confirmed_end, (), last_receipt
    last = groups.take()
    if last:
        yield previous, last, None


def _finish_pending(checkpoint, rows, confirmed, posts):
    if not checkpoint.pending:
        return
    start, end = checkpoint.pending
    pending = [row.id for row in rows if start < row.id <= end]
    receipts = {confirmed.get(identity) for identity in pending}
    proof = checkpoint.pending_proof
    if proof and pending and pending[-1] == end and len(receipts) == 1 and None not in receipts:
        receipt = next(iter(receipts))
        if any(post.identity == receipt and post_fingerprint(post.sender, post.body) == proof for post in posts):
            checkpoint.confirm(receipt)
            return
    raise RelayError("A prior Discord post has an unconfirmed result. Review the destination and keep its checkpoint before restarting.")


def _cutoff_label(edge):
    if edge == NO_HISTORY_ID:
        return "the current captured edge (no recorded messages)"
    try:
        return datetime.fromtimestamp(edge[0] / 1_000_000).astimezone().strftime("%Y-%m-%d %H:%M:%S %Z")
    except (OSError, ValueError, OverflowError):
        raise RelayError("WoW returned an invalid journal capture time.") from None


def _run_history(webhook, hwnd, expected_character, expected_guild, channel_url, stop, status, *,
                 reader_token, verified=None, record=None):
    transport = DiscordTransport(webhook, channel_url)
    history = DiscordHistoryReader(reader_token, transport.guild_id, transport.channel_id, transport.identity)
    feed, page = LiveFeed(expected_character, expected_guild), HistoryPage()
    jobs = Queue(maxsize=12)
    finished = threading.Event()
    gate = threading.Lock()
    panel = WindowsPanel(hwnd).open(exclusive=True)
    outcome = []
    compared_generation = 0

    def sender():
        nonlocal compared_generation
        checkpoint = source = source_realm = None
        capture = None
        captured_generation = 0
        delivered = 0
        try:
            with ExitStack() as stack:
                while not finished.is_set() and not stop.is_set():
                    try:
                        generation, realm, header, rows = jobs.get(timeout=0.1)
                    except Empty:
                        continue
                    normalized_realm = realm.strip().casefold()

                    def allowed():
                        with gate:
                            return (not finished.is_set() and not stop.is_set()
                                    and feed.generation == generation and feed.active(monotonic())
                                    and feed.scope.realm.strip().casefold() == normalized_realm
                                    and panel.foreground())

                    if not allowed():
                        continue
                    if checkpoint is None:
                        source = header.scope
                        source_realm = normalized_realm
                        spool = stack.enter_context(LiveSpool.open(
                            transport.guild_id, transport.channel_id, expected_character, expected_guild, realm,
                        ))
                        if spool.has_undelivered():
                            raise RelayError("The local Live-only queue still has captured lines or an unconfirmed Discord post. Resolve it in Live only before starting catch-up.")
                        spool.remember_history_scope(source)
                        checkpoint = stack.enter_context(Checkpoint.open(
                            transport.guild_id, transport.channel_id, source, expected_character, expected_guild,
                            inspect_pending=True,
                        ))
                    if source != header.scope or source_realm != normalized_realm:
                        raise RelayError("The guild history source changed. Restart with the correct character and guild.")

                    def deliver(batch, upper, confirmed=None):
                        nonlocal delivered
                        for end, group, receipt in _history_groups(batch, checkpoint.cursor, realm, confirmed):
                            if not allowed():
                                return False
                            if receipt:
                                checkpoint.advance(end, receipt=receipt)
                            else:
                                receipt = transport.send(group, allowed, stop, checkpoint=checkpoint, end=end)
                                if receipt is None:
                                    return False
                                delivered += len(group)
                                sent = [batch[entry.id - 1] for entry in group]
                                receipts = {row.id: receipt for row in sent}
                                _record(record, _journal_lines(sent, receipts, realm), status)
                        if checkpoint.cursor < upper:
                            if not allowed():
                                return False
                            checkpoint.advance(upper)
                        return allowed()

                    if compared_generation != generation:
                        if captured_generation != generation or capture is None:
                            captured_generation, capture = generation, Capture(header)
                        if not capture.add(header, rows):
                            continue
                        batch, cutoff, oldest = tuple(capture.rows), capture.cutoff, capture.oldest
                        status(f"Comparing Discord with WoW's capture through {_cutoff_label(cutoff)}.")
                        try:
                            posts = history.read(oldest, allowed, stop)
                        except ReaderPaused:
                            capture = None
                            continue
                        confirmed = reconcile(
                            [(row.id, display_sender(row.sender, realm), row.body) for row in batch], posts)
                        if not allowed():
                            capture = None
                            continue
                        if checkpoint.cursor is None:
                            checkpoint.initialize(NO_HISTORY_ID)
                        _finish_pending(checkpoint, batch, confirmed, posts)
                        _record(record, _journal_lines(batch, confirmed, realm), status)
                        previous = checkpoint.cursor
                        status(f"Catching up through {_cutoff_label(cutoff)}.")
                        if not deliver(batch, cutoff, confirmed):
                            capture = None
                            continue
                        compared_generation, capture = generation, None
                        if cutoff == NO_HISTORY_ID:
                            status("Live. Compared a verified empty WoW journal. No retained rows were available.")
                        else:
                            missed = previous != NO_HISTORY_ID and previous < oldest
                            detail = " Older entries outside this journal were unavailable." if missed else ""
                            status(f"Live. Compared the available WoW capture through {_cutoff_label(cutoff)}.{detail}")
                        continue

                    cursor = checkpoint.cursor
                    if header.upper <= cursor or header.lower > cursor:
                        continue
                    if deliver(rows, header.upper):
                        status(f"Live. Discord confirmed {delivered:,} guild lines. Capture through {_cutoff_label(header.upper)}.")
        except (RelayError, ReconcileError, CheckpointError, SpoolError) as exc:
            outcome.append(str(exc))
        except Exception:
            outcome.append("Guild history delivery stopped after a local error.")
        finally:
            finished.set()

    thread = threading.Thread(target=sender, name="DandyRecruiter guild history sender", daemon=True)
    try:
        if not transport.verify(lambda: not stop.is_set(), stop):
            return
        if verified:
            verified()
        thread.start()
        status("Waiting for DandyRecruiter's guild history in the foreground.")
        shown_generation = 0
        last_page_at = 0.0
        saw_history = warned = False
        while not stop.is_set() and not finished.is_set():
            pixels = panel.read()
            frame = decode_panel(pixels) if pixels is not None else None
            with gate:
                if pixels is None:
                    feed.disarm()
                now = monotonic()
                feed.ingest(frame, now)
                generation = feed.generation if feed.active(now) else 0
                realm = feed.scope.realm if generation else ""
                matched = generation and isinstance(frame, (HistoryHeader, HistoryPiece)) and frame.session == feed.scope.session
            if generation != shown_generation:
                page.reset()
                shown_generation = generation
                last_page_at = now
                saw_history = warned = False
                status("Checking available guild history." if generation else
                       "Catch-up paused. Return to WoW with Guild Discord Relay enabled.")
            if matched:
                saw_history = True
                completed = page.ingest(frame)
                # Pages cycle in WoW. A busy receiver can read this page again later.
                if completed is not None and not jobs.full():
                    last_page_at = now
                    if warned and compared_generation != generation:
                        warned = False
                        status("Guild history resumed. Checking the retained scope.")
                    jobs.put_nowait((generation, realm, *completed))
            timeout = HISTORY_STALL_SECONDS if saw_history else HISTORY_WAIT_SECONDS
            if generation and compared_generation != generation and not warned and now - last_page_at >= timeout:
                warned = True
                if saw_history:
                    status("Guild history transfer stalled. Waiting for a complete page before catch-up.")
                else:
                    status("WoW guild history is unavailable. Waiting for a verified journal before catch-up.")
            stop.wait(POLL_SECONDS)
    finally:
        finished.set()
        if thread.is_alive():
            thread.join()
        panel.close()
    if outcome:
        raise RelayError(outcome[0])
    status("Guild relay stopped.")


def run_relay(webhook: str, hwnd: int, expected_character: str, expected_guild: str,
              discord_channel_url: str, stop: threading.Event, status, *,
              catch_up=False, reader_token="", verified=None, record=None) -> None:
    """Run until stopped or paused by a delivery failure. Call on a worker thread."""
    try:
        args = webhook, hwnd, expected_character, expected_guild, discord_channel_url, stop, status
        if catch_up:
            _run_history(*args, reader_token=reader_token, verified=verified, record=record)
        else:
            _run(*args, verified=verified, record=record)
    except (RelayError, ReconcileError, CheckpointError, SpoolError) as exc:
        status("Stopped. " + str(exc))
    except Exception:
        status("The guild relay stopped after a local error.")
