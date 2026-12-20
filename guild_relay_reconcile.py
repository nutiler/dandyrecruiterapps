"""Read one authorized Discord destination and reconcile the captured guild journal."""

from collections import defaultdict
from dataclasses import dataclass
import hashlib
import json
import re
from time import monotonic, time_ns
from urllib import error, request

from guild_relay_history import NO_HISTORY_ID
from send_history import NoRedirect, discord_text, duration, plain_wow


MAX_ROWS = 10_000
MAX_DISCORD_PAGES = 300
DISCORD_EPOCH = 1420070400000
READ_HISTORY = (1 << 10) | (1 << 16)
MESSAGE_CONTENT = (1 << 18) | (1 << 19)
REQUEST_TIMEOUT = 12
MAX_RESPONSE = 8 * 1024 * 1024


class ReconcileError(Exception):
    """Sanitized failure that never includes Discord URLs, tokens, or chat text."""


class ReaderPaused(Exception):
    """Foreground or selected WoW scope changed before the read completed."""


def snowflake(value):
    if not isinstance(value, str) or re.fullmatch(r"[1-9][0-9]{0,19}", value) is None:
        raise ReconcileError("Discord history returned an invalid message identity.")
    number = int(value)
    if number >= 1 << 64:
        raise ReconcileError("Discord history returned an invalid message identity.")
    return number


def message_edge(microseconds):
    return max(1, (microseconds // 1000 - DISCORD_EPOCH) << 22)


def permissions(value):
    if not isinstance(value, str) or re.fullmatch(r"0|[1-9][0-9]{0,49}", value) is None:
        raise ReconcileError("Discord did not return readable channel permissions.")
    return int(value)


@dataclass(frozen=True)
class DiscordPost:
    identity: str
    sender: str
    body: str

    @property
    def time(self):
        return ((int(self.identity) >> 22) + DISCORD_EPOCH) * 1000


class DiscordHistoryReader:
    """The optional bot credential can only make GET requests to Discord's API."""

    def __init__(self, token, server, channel, webhook, opener=None):
        if not isinstance(token, str) or re.fullmatch(r"[A-Za-z0-9_.-]{20,200}", token) is None:
            raise ReconcileError("Enter the authorized Discord reader's bot token.")
        self._token = token
        self._server = str(snowflake(server))
        self._channel = str(snowflake(channel))
        self._webhook = str(snowflake(webhook))
        self._opener = opener or request.build_opener(NoRedirect())
        self._resumes_at = 0.0

    def _get(self, route, allowed, stop):
        for _ in range(4):
            while self._resumes_at > monotonic():
                if not allowed():
                    raise ReaderPaused()
                stop.wait(min(0.1, max(0, self._resumes_at - monotonic())))
            if not allowed():
                raise ReaderPaused()
            query = request.Request("https://discord.com/api/v10" + route, headers={
                "Authorization": "Bot " + self._token,
                "User-Agent": "DandyRecruiterGuildRelay/1.2",
            })
            try:
                with self._opener.open(query, timeout=REQUEST_TIMEOUT) as response:
                    body = response.read(MAX_RESPONSE + 1)
                    if response.status != 200 or len(body) > MAX_RESPONSE:
                        raise ReconcileError("Discord returned an incomplete history response.")
                    data = json.loads(body)
                    if not allowed():
                        raise ReaderPaused()
                    return data
            except error.HTTPError as exc:
                try:
                    if exc.code != 429:
                        raise ReconcileError(f"Discord refused the history reader (HTTP {exc.code}). Check its token and permissions.") from None
                    wait = duration(exc.headers.get("Retry-After"), 1)
                    self._resumes_at = monotonic() + min(wait, 60)
                finally:
                    exc.close()
            except (OSError, ValueError):
                raise ReconcileError("The Discord history reader could not complete its request.") from None
        raise ReconcileError("Discord is rate limiting the history reader. Start it again after the limit clears.")

    def _verify(self, allowed, stop):
        channel = self._get(f"/channels/{self._channel}", allowed, stop)
        if (not isinstance(channel, dict) or channel.get("id") != self._channel
                or channel.get("guild_id") != self._server or channel.get("type") not in (0, 5)):
            raise ReconcileError("The Discord reader did not verify the selected text channel.")
        identity = self._get("/users/@me", allowed, stop)
        if not isinstance(identity, dict) or identity.get("bot") is not True:
            raise ReconcileError("Discord history requires an authorized bot reader.")
        identity_id = snowflake(identity.get("id"))
        grants = self._get(f"/channels/{self._channel}/permissions/member/{identity_id}", allowed, stop)
        if not isinstance(grants, dict):
            raise ReconcileError("Discord did not return readable channel permissions.")
        bits = permissions(grants.get("permissions"))
        if not (bits & (1 << 3)) and bits & READ_HISTORY != READ_HISTORY:
            raise ReconcileError("Give the Discord reader View Channel and Read Message History in the selected channel.")
        application = self._get("/applications/@me", allowed, stop)
        flags = application.get("flags_new", application.get("flags")) if isinstance(application, dict) else None
        if not re.fullmatch(r"[0-9]{1,32}", str(flags)) or not int(flags) & MESSAGE_CONTENT:
            raise ReconcileError("Enable the Discord reader's Message Content intent before comparing guild history.")

    def read(self, floor, allowed, stop):
        """Freeze a Discord upper bound and return only the verified webhook's posts."""
        self._verify(allowed, stop)
        if floor == NO_HISTORY_ID:
            return ()
        before = message_edge(time_ns() // 1000 + 1000)
        earliest = message_edge(floor[0] - 60_000_000)
        found = []
        for _ in range(MAX_DISCORD_PAGES):
            page = self._get(f"/channels/{self._channel}/messages?limit=100&before={before}", allowed, stop)
            if not isinstance(page, list) or len(page) > 100:
                raise ReconcileError("Discord history returned an incomplete message page.")
            for message in page:
                if not isinstance(message, dict) or message.get("channel_id") != self._channel:
                    raise ReconcileError("Discord history returned a message outside the verified channel.")
                identity = message.get("id")
                numeric = snowflake(identity)
                if numeric >= before:
                    raise ReconcileError("Discord history did not paginate in a stable order.")
                before = numeric
                if numeric < earliest:
                    return tuple(reversed(found))
                if message.get("webhook_id") != self._webhook:
                    continue
                author, embeds = message.get("author"), message.get("embeds")
                if not isinstance(author, dict) or not isinstance(embeds, list):
                    raise ReconcileError("Discord hid or returned unreadable relay message data.")
                sender = author.get("username")
                if not isinstance(sender, str) or not sender or len(sender) > 80:
                    raise ReconcileError("Discord returned an unreadable relay author.")
                if not embeds:
                    raise ReconcileError("Discord hid a relay embed. Check the reader's Message Content intent.")
                if len(embeds) != 1 or not isinstance(embeds[0], dict):
                    raise ReconcileError("A relay post has an unsupported embed format. Review it before catch-up.")
                body = embeds[0].get("description")
                if not isinstance(body, str) or not body or len(body) > 4096:
                    raise ReconcileError("A relay embed has an unreadable body. Review it before catch-up.")
                found.append(DiscordPost(identity, sender, body))
            if len(page) < 100:
                return tuple(reversed(found))
        raise ReconcileError("Discord history exceeded the comparison range. Review the backlog before posting.")


class Capture:
    """Accept ordered coverage from rotating pages up through a frozen WoW boundary."""

    def __init__(self, header):
        self.cutoff, self.oldest = header.newest, header.oldest
        self.covered = NO_HISTORY_ID
        self.rows = []

    def add(self, header, rows):
        if header.newest < self.cutoff or (self.oldest != NO_HISTORY_ID and header.oldest > self.oldest):
            raise ReconcileError("WoW's captured history changed during comparison. Restart the relay to review the new capture.")
        if header.lower > self.covered or header.upper <= self.covered:
            return self.covered >= self.cutoff
        self.rows.extend(row for row in rows if self.covered < row.id <= self.cutoff)
        if len(self.rows) > MAX_ROWS:
            raise ReconcileError("WoW's captured history exceeded the supported comparison size.")
        self.covered = min(header.upper, self.cutoff)
        return self.covered >= self.cutoff


def embed_sender(sender):
    rendered = re.sub(r"[\x00-\x1f\x7f]", "", plain_wow(sender).replace("\r", " ").replace("\n", " "))
    return rendered.replace("@", "@\u200b")[:80]


def post_fingerprint(sender, body):
    """Persist intent evidence without retaining a chat body."""
    value = json.dumps((sender, body), ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(value).hexdigest()


def reconcile(rows, posts):
    """Map unambiguous whole Discord embeds to the corresponding WoW row IDs."""
    lines, starts = [], defaultdict(list)
    for index, (identity, sender, body) in enumerate(rows):
        sender = embed_sender(sender)
        body = discord_text(" ".join(body.splitlines()).strip())
        if not body.strip() or len(body) > 4096:
            raise ReconcileError("A captured guild line cannot be compared safely.")
        lines.append((identity, sender, body))
        starts[sender, body.split(maxsplit=1)[0]].append(index)
    confirmed = {}
    for post in posts:
        if not post.body.strip():
            raise ReconcileError("A relay post has an empty comparison body.")
        results = []
        for start in starts.get((post.sender, post.body.split(maxsplit=1)[0]), ()):
            remainder = post.body
            for index in range(start, len(lines)):
                identity, sender, body = lines[index]
                if sender != post.sender or identity[0] > post.time + 60_000_000:
                    break
                if remainder == body:
                    results.append((start, index + 1))
                    break
                if not remainder.startswith(body + " "):
                    break
                remainder = remainder[len(body) + 1:]
            if len(results) > 1:
                raise ReconcileError("A repeated guild line matches more than one captured entry. Review Discord before restarting catch-up.")
        if results:
            start, end = results[0]
            for identity, _, _ in lines[start:end]:
                previous = confirmed.setdefault(identity, post.identity)
                if previous != post.identity:
                    raise ReconcileError("More than one Discord post matches the same captured line. Review Discord before restarting catch-up.")
        else:
            # A grouped post can straddle the oldest available capture. A
            # visible fragment is ambiguous evidence, never a reason to resend.
            padded = " " + post.body + " "
            for token in set(post.body.split()):
                for index in starts.get((post.sender, token), ()):
                    identity, _, body = lines[index]
                    if identity[0] <= post.time + 60_000_000 and (" " + body + " ") in padded:
                        raise ReconcileError("A grouped Discord post partly overlaps the available journal. Review it before restarting catch-up.")
    return confirmed
