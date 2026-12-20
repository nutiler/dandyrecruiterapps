"""Store the native guild history cursor and Discord delivery outcome locally."""

from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile

from send_history import InstanceLock, SenderError


_ID = r"[1-9][0-9]{0,19}"
_CURSOR_MAX = (1 << 63) - 1
_MAX_STATE_BYTES = 4096
_UNKNOWN_RESULT = (
    "A prior Discord post has an unknown result. Check the destination before "
    "restoring this guild relay checkpoint."
)


class CheckpointError(Exception):
    """A local relay failure that can be displayed without private data."""


def _label(value):
    if not isinstance(value, str):
        raise ValueError()
    value = value.strip()
    if not value or len(value) > 96 or any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise ValueError()
    return value.casefold()


def _cursor(value):
    if not isinstance(value, (tuple, list)) or len(value) != 2:
        raise ValueError()
    if any(type(part) is not int or not 0 <= part <= _CURSOR_MAX for part in value):
        raise ValueError()
    return tuple(value)


def _decimal_id(value):
    if not isinstance(value, str) or re.fullmatch(_ID, value) is None:
        raise ValueError()
    return value


def _unique_fields(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError()
    return fields


@dataclass(frozen=True)
class _State:
    cursor: tuple[int, int]
    receipt: str | None = None
    pending: tuple[tuple[int, int], tuple[int, int]] | None = None
    pending_proof: str | None = None


class Checkpoint:
    """One exclusive checkpoint for a WoW stream and verified Discord channel."""

    def __init__(self, path, *, inspect_pending=False):
        self._path = path
        self._state = self._read(inspect_pending)
        self._active = True

    @classmethod
    @contextmanager
    def open(cls, server, channel, scope, character, guild, *, directory=None, inspect_pending=False):
        try:
            server, channel = _decimal_id(server), _decimal_id(channel)
            if not isinstance(scope, str) or re.fullmatch(f"{_ID}:{_ID}", scope) is None:
                raise ValueError()
            identity = (server, channel, scope, _label(character), _label(guild))
            key = hashlib.sha256(json.dumps(identity, separators=(",", ":")).encode("ascii")).hexdigest()
        except ValueError:
            raise CheckpointError("The guild relay checkpoint scope is invalid.") from None

        if directory is None:
            local_app_data = os.environ.get("LOCALAPPDATA")
            if not local_app_data:
                raise CheckpointError("The Windows local app data folder is unavailable.")
            directory = Path(local_app_data) / "DandyRecruiter" / "GuildRelay"
        directory = Path(directory)
        lock_path = directory / f"{key}.lock"
        path = directory / f"{key}.json"
        lock = InstanceLock(lock_path)
        try:
            if lock_path.is_symlink() or path.is_symlink():
                raise OSError()
            lock.acquire()
        except (OSError, SenderError):
            lock.close()
            raise CheckpointError("The guild relay checkpoint is unavailable or already in use.") from None
        try:
            checkpoint = cls(path, inspect_pending=inspect_pending)
            try:
                yield checkpoint
            finally:
                checkpoint._active = False
        finally:
            lock.close()

    @property
    def cursor(self):
        return self._state.cursor if self._state else None

    @property
    def pending(self):
        return self._state.pending if self._state else None

    @property
    def pending_proof(self):
        return self._state.pending_proof if self._state else None

    def _read(self, inspect_pending):
        try:
            with self._path.open("rb") as stream:
                data = stream.read(_MAX_STATE_BYTES + 1)
        except FileNotFoundError:
            return None
        except OSError:
            raise CheckpointError("The guild relay checkpoint cannot be read.") from None

        try:
            if len(data) > _MAX_STATE_BYTES:
                raise ValueError()
            fields = json.loads(data, object_pairs_hook=_unique_fields)
            if not isinstance(fields, dict) or type(fields.get("version")) is not int:
                raise ValueError()
            version = fields["version"]
            expected = {"version", "cursor", "receipt", "pending"}
            if version == 2:
                expected.add("pending_proof")
            if version not in (1, 2) or fields.keys() != expected:
                raise ValueError()
            cursor = _cursor(fields["cursor"])
            receipt = None if fields["receipt"] is None else _decimal_id(fields["receipt"])
            pending = fields["pending"]
            proof = fields.get("pending_proof")
            if proof is not None and (pending is None or not isinstance(proof, str)
                                      or re.fullmatch("[0-9a-f]{64}", proof) is None):
                raise ValueError()
            if pending is not None:
                if not isinstance(pending, list) or len(pending) != 2:
                    raise ValueError()
                start, end = map(_cursor, pending)
                if start != cursor or end <= start:
                    raise ValueError()
                if not inspect_pending:
                    raise CheckpointError(_UNKNOWN_RESULT)
                return _State(cursor, receipt, (start, end), proof)
            return _State(cursor, receipt)
        except (ValueError, RecursionError):
            raise CheckpointError("The guild relay checkpoint is damaged or unsupported.") from None

    def _commit(self, state):
        if not self._active:
            raise CheckpointError("The guild relay checkpoint is closed.")
        data = {"version": 1, "cursor": state.cursor, "receipt": state.receipt, "pending": state.pending}
        if state.pending_proof:
            data.update(version=2, pending_proof=state.pending_proof)
        temporary = None
        try:
            with NamedTemporaryFile(mode="w", encoding="ascii", newline="\n", delete=False,
                                    prefix=".relay-", suffix=".tmp", dir=self._path.parent) as stream:
                temporary = Path(stream.name)
                json.dump(data, stream, separators=(",", ":"))
                stream.write("\n")
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self._path)
            self._state = state
        except OSError:
            raise CheckpointError("The guild relay checkpoint could not be saved. Delivery is paused.") from None
        finally:
            if temporary is not None:
                try:
                    temporary.unlink(missing_ok=True)
                except OSError:
                    pass

    def initialize(self, cursor):
        """Record the live edge on the first arm."""
        if self._state is not None:
            raise CheckpointError("The guild relay checkpoint is already initialized.")
        try:
            cursor = _cursor(cursor)
        except ValueError:
            raise CheckpointError("The guild history cursor is invalid.") from None
        self._commit(_State(cursor))

    def _next_cursor(self, end):
        if self._state is None:
            raise CheckpointError("Initialize the guild relay checkpoint before delivery.")
        if self._state.pending:
            raise CheckpointError(_UNKNOWN_RESULT)
        try:
            end = _cursor(end)
        except ValueError:
            raise CheckpointError("The guild history cursor is invalid.") from None
        if end <= self.cursor:
            raise CheckpointError("The guild history cursor did not advance.")
        return end

    def advance(self, end, *, receipt=None):
        """Advance past history already established to need no Discord post."""
        end = self._next_cursor(end)
        try:
            receipt = self._state.receipt if receipt is None else _decimal_id(receipt)
        except ValueError:
            raise CheckpointError("The Discord delivery receipt is invalid.") from None
        self._commit(_State(end, receipt))

    def begin(self, end, *, proof=None):
        """Persist a delivery intent before issuing a Discord request."""
        end = self._next_cursor(end)
        if proof is not None and (not isinstance(proof, str) or re.fullmatch("[0-9a-f]{64}", proof) is None):
            raise CheckpointError("The Discord delivery intent is invalid.")
        self._commit(_State(self.cursor, self._state.receipt, (self.cursor, end), proof))

    def cancel(self):
        """Clear an intent only when Discord definitely did not accept it."""
        if not self._state or not self._state.pending:
            raise CheckpointError("The guild relay checkpoint has no pending delivery.")
        self._commit(_State(self.cursor, self._state.receipt))

    def confirm(self, receipt):
        """Advance after the caller validates the returned Discord receipt."""
        if not self._state or not self._state.pending:
            raise CheckpointError("The guild relay checkpoint has no pending delivery.")
        try:
            receipt = _decimal_id(receipt)
        except ValueError:
            raise CheckpointError("The Discord delivery receipt is invalid.") from None
        self._commit(_State(self._state.pending[1], receipt))
