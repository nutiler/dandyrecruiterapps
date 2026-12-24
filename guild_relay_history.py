"""Decode and assemble one complete page of guild history from the relay panel."""

from __future__ import annotations

from dataclasses import dataclass, field
import re


HistoryId = tuple[int, int]
NO_HISTORY_ID: HistoryId = (0, 0)
MAX_HISTORY_ENTRIES = 100
MAX_PARTS = 64
MAX_MESSAGE_BYTES = 12_000
MAX_PAYLOAD_BYTES = 470
MAX_UINT64 = (1 << 64) - 1


@dataclass(frozen=True)
class HistoryHeader:
    session: str
    cycle: int
    scope: str
    oldest: HistoryId
    newest: HistoryId
    lower: HistoryId
    upper: HistoryId
    count: int


@dataclass(frozen=True)
class HistoryPiece:
    session: str
    cycle: int
    index: int
    part: int
    total: int
    id: HistoryId
    sender: str
    character_class: str
    race: str
    sex: int | None
    chunk: bytes

    @property
    def metadata(self):
        return self.id, self.total, self.sender, self.character_class, self.race, self.sex


@dataclass(frozen=True)
class HistoryEntry:
    id: HistoryId
    sender: str
    character_class: str
    race: str
    sex: int | None
    body: str


def _integer(data: bytes, minimum=0, maximum=MAX_UINT64):
    if re.fullmatch(rb"0|[1-9][0-9]{0,19}", data) is None:
        raise ValueError()
    value = int(data)
    if not minimum <= value <= maximum:
        raise ValueError()
    return value


def _identifier(data: bytes, *, allow_empty=True):
    epoch, position = data.split(b":")
    identifier = _integer(epoch), _integer(position)
    if identifier[0] == 0 and (not allow_empty or identifier != NO_HISTORY_ID):
        raise ValueError()
    return identifier


def _scope(data: bytes):
    club, stream = data.split(b":")
    _integer(club, 1)
    _integer(stream, 1)
    return data.decode("ascii")


def _label(data: bytes, limit: int, *, allow_empty=False):
    value = data.decode("utf-8")
    if not value.strip() and not (allow_empty and value == ""):
        raise ValueError()
    if len(value) > limit or "|K" in value or any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise ValueError()
    return value


def _header(session, cycle, fields):
    scope, oldest, newest, lower, upper, count = fields
    oldest, newest, lower, upper = map(_identifier, (oldest, newest, lower, upper))
    count = _integer(count, maximum=MAX_HISTORY_ENTRIES)
    if not (oldest <= newest and lower <= upper <= newest):
        raise ValueError()
    if (oldest == NO_HISTORY_ID) != (newest == NO_HISTORY_ID):
        raise ValueError()
    if count:
        if oldest == NO_HISTORY_ID or not (oldest <= upper and lower < upper):
            raise ValueError()
        if lower != NO_HISTORY_ID and lower < oldest:
            raise ValueError()
    elif any(bound != NO_HISTORY_ID for bound in (oldest, newest, lower, upper)):
        raise ValueError()
    return HistoryHeader(session, cycle, _scope(scope), oldest, newest, lower, upper, count)


def _piece(session, cycle, fields):
    index, part_count, identifier, sender, character_class, race, sex, chunk = fields
    part, total = (_integer(value, 1, MAX_PARTS) for value in part_count.split(b"/"))
    if part > total or not chunk or b"\0" in chunk or sex not in (b"", b"2", b"3"):
        raise ValueError()
    if character_class and re.fullmatch(rb"[A-Z_]{1,32}", character_class) is None:
        raise ValueError()
    return HistoryPiece(session, cycle, _integer(index, 1, MAX_HISTORY_ENTRIES), part, total,
                        _identifier(identifier, allow_empty=False), _label(sender, 200),
                        character_class.decode("ascii"), _label(race, 40, allow_empty=True),
                        int(sex) if sex else None, chunk)


def decode_history(body: bytes) -> HistoryHeader | HistoryPiece | None:
    """Decode the body of a checksum-verified DGR1 frame."""
    if not isinstance(body, bytes) or not 0 < len(body) <= MAX_PAYLOAD_BYTES:
        return None
    try:
        tag, session, cycle, *fields = body.split(b"\0", 10)
        if re.fullmatch(rb"[A-Za-z0-9_-]{1,80}", session) is None:
            return None
        session, cycle = session.decode("ascii"), _integer(cycle, 1)
        if tag == b"C" and len(fields) == 6:
            return _header(session, cycle, fields)
        if tag == b"R" and len(fields) == 8:
            return _piece(session, cycle, fields)
    except ValueError:
        return None
    return None


@dataclass
class _Message:
    first: HistoryPiece
    chunks: dict[int, bytes] = field(default_factory=dict)
    size: int = 0

    def add(self, piece: HistoryPiece):
        if piece.metadata != self.first.metadata:
            raise ValueError()
        existing = self.chunks.get(piece.part)
        if existing is not None:
            if existing != piece.chunk:
                raise ValueError()
            return
        self.size += len(piece.chunk)
        if self.size > MAX_MESSAGE_BYTES:
            raise ValueError()
        self.chunks[piece.part] = piece.chunk

    def entry(self):
        first = self.first
        body = b"".join(self.chunks[index] for index in range(1, first.total + 1)).decode("utf-8")
        if not body.strip() or "|K" in body:
            raise ValueError()
        return HistoryEntry(first.id, first.sender, first.character_class, first.race, first.sex, body)


class HistoryPage:
    """Accept repeated frames and return each complete page exactly once per cycle."""

    def __init__(self):
        self.reset()

    def reset(self):
        self.header = None
        self._messages = {}
        self._complete = set()
        self._closed = False

    def ingest(self, frame: HistoryHeader | HistoryPiece | None):
        if isinstance(frame, HistoryHeader):
            if self.header is not None and frame.session == self.header.session:
                if frame.cycle < self.header.cycle:
                    return None
                if frame.cycle == self.header.cycle:
                    if frame != self.header:
                        self._close_page()
                    return None
            self.reset()
            self.header = frame
            if not frame.count:
                self._close_page()
                return frame, ()
            return None

        header = self.header
        if (not isinstance(frame, HistoryPiece) or self._closed or header is None
                or (frame.session, frame.cycle) != (header.session, header.cycle)):
            return None
        try:
            if not (1 <= frame.index <= header.count and header.oldest <= frame.id
                    and header.lower < frame.id <= header.upper):
                raise ValueError()
            message = self._messages.get(frame.index)
            if message is None:
                message = self._messages[frame.index] = _Message(frame)
            message.add(frame)
            if len(message.chunks) == frame.total:
                self._complete.add(frame.index)
            if len(self._complete) != header.count:
                return None
            entries = tuple(self._messages[index].entry() for index in range(1, header.count + 1))
            if (entries[-1].id != header.upper
                    or (header.lower == NO_HISTORY_ID and entries[0].id != header.oldest)
                    or any(left.id >= right.id for left, right in zip(entries, entries[1:]))):
                raise ValueError()
        except ValueError:
            self._close_page()
            return None
        self._close_page()
        return header, entries

    def _close_page(self):
        self._closed = True
        self._messages.clear()
        self._complete.clear()
