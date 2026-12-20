"""Opt-in Windows Credential Manager storage for the local Discord tools.

Bot tokens are addressed by application ID, webhooks by channel ID. A lookup
never enumerates the vault or falls back to a different target. The caller
must verify the actual Discord destination before use and before saving.
"""

import ctypes
from ctypes import wintypes as w
import hmac
import os
import re

CRED_TYPE_GENERIC = 1
CRED_PERSIST_LOCAL_MACHINE = 2  # This Windows user on this computer.
ERROR_NOT_FOUND = 1168
MAX_LENGTH = 512


class StoreError(RuntimeError):
    """Safe to display. Never include a credential in the message."""


class _Credential(ctypes.Structure):
    _fields_ = [
        ("Flags", w.DWORD), ("Type", w.DWORD), ("TargetName", w.LPWSTR),
        ("Comment", w.LPWSTR), ("LastWritten", w.FILETIME), ("CredentialBlobSize", w.DWORD),
        ("CredentialBlob", ctypes.c_void_p), ("Persist", w.DWORD), ("AttributeCount", w.DWORD),
        ("Attributes", ctypes.c_void_p), ("TargetAlias", w.LPWSTR), ("UserName", w.LPWSTR),
    ]


def _manager():
    if os.name != "nt":
        raise StoreError("Windows Credential Manager is required.")
    try:
        api = ctypes.WinDLL("Advapi32.dll", use_last_error=True)
    except OSError:
        raise StoreError("Windows Credential Manager is unavailable.") from None
    ptr = ctypes.POINTER(_Credential)
    api.CredReadW.argtypes = [w.LPCWSTR, w.DWORD, w.DWORD, ctypes.POINTER(ptr)]
    api.CredReadW.restype = w.BOOL
    api.CredWriteW.argtypes = [ptr, w.DWORD]
    api.CredWriteW.restype = w.BOOL
    api.CredDeleteW.argtypes = [w.LPCWSTR, w.DWORD, w.DWORD]
    api.CredDeleteW.restype = w.BOOL
    api.CredFree.argtypes = [ctypes.c_void_p]
    api.CredFree.restype = None
    return api


def _check_id(identifier):
    if not isinstance(identifier, str) or not re.fullmatch(r"[1-9][0-9]{14,19}", identifier):
        raise StoreError("A Discord application or channel ID is required.")


def _target(kind, identifier):
    if kind not in ("bot", "webhook"):
        raise StoreError("Unknown credential type.")
    _check_id(identifier)
    return f"DandyRecruiter/Discord/{kind}/{identifier}"


def _validate(kind, value):
    if (not isinstance(value, str) or not 20 <= len(value) <= MAX_LENGTH
            or not value.isascii() or not value.isprintable() or " " in value):
        raise StoreError("Unexpected Discord credential format.")
    if kind == "bot":
        if not re.fullmatch(r"[A-Za-z0-9_.-]+", value):
            raise StoreError("Unexpected bot token format.")
    else:
        from send_history import SenderError, validate_webhook
        try:
            validate_webhook(value)
        except SenderError:
            raise StoreError("Unexpected Discord webhook format.") from None


def _read(kind, name):
    api = _manager()
    record = ctypes.POINTER(_Credential)()
    if not api.CredReadW(name, CRED_TYPE_GENERIC, 0, ctypes.byref(record)):
        if ctypes.get_last_error() == ERROR_NOT_FOUND:
            return None
        raise StoreError("Windows could not read the saved credential.")
    try:
        entry = record.contents
        size = entry.CredentialBlobSize
        if (entry.Type != CRED_TYPE_GENERIC or entry.Persist != CRED_PERSIST_LOCAL_MACHINE
                or entry.TargetName != name or not entry.CredentialBlob
                or not 40 <= size <= 2 * MAX_LENGTH or size % 2):
            raise StoreError("Unexpected Windows credential format.")
        try:
            value = ctypes.string_at(entry.CredentialBlob, size).decode("utf-16-le")
        except UnicodeError:
            raise StoreError("Invalid saved credential encoding.") from None
        _validate(kind, value)
        return value
    finally:
        api.CredFree(record)


def load(kind: str, identifier: str) -> str | None:
    """Return the exact saved secret or None if it does not exist."""
    return _read(kind, _target(kind, identifier))


def load_legacy_bot(identifier: str, guild_label: str) -> str | None:
    """Read one explicitly requested older bot target without changing it.

    Only call on an operator's import request. Recheck application, server
    and channel before remembering the result under the new target.
    """
    _check_id(identifier)
    if not isinstance(guild_label, str) or not re.fullmatch(r"[\w][\w '.-]{0,99}", guild_label):
        raise StoreError("Enter the previous guild name to import its saved bot token.")
    return _read("bot", f"DandyRecruiter/{guild_label} Guild Activity/{identifier}")


def remember_validated(kind: str, identifier: str, value: str) -> None:
    """Remember an already verified secret and confirm the saved copy."""
    name = _target(kind, identifier)
    _validate(kind, value)
    api = _manager()
    size = len(value) * 2
    buffer = ctypes.create_string_buffer(value.encode("utf-16-le"), size)
    try:
        item = _Credential(Type=CRED_TYPE_GENERIC, TargetName=name,
                           UserName=f"DandyRecruiter {kind}", CredentialBlobSize=size,
                           CredentialBlob=ctypes.addressof(buffer), Persist=CRED_PERSIST_LOCAL_MACHINE)
        if not api.CredWriteW(ctypes.byref(item), 0):
            raise StoreError("Windows could not save the credential.")
    finally:
        ctypes.memset(buffer, 0, size)
    if not hmac.compare_digest(load(kind, identifier) or "", value):
        raise StoreError("Windows could not confirm the saved credential.")


def forget(kind: str, identifier: str) -> None:
    """Remove only the requested current credential. Missing is already clear."""
    target = _target(kind, identifier)
    if not _manager().CredDeleteW(target, CRED_TYPE_GENERIC, 0):
        if ctypes.get_last_error() != ERROR_NOT_FOUND:
            raise StoreError("Windows could not remove the saved credential.")
