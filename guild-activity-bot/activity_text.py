"""Reduce a message to scoring features in memory. Never log raw text."""
import hashlib
import re
import unicodedata


def features(text: str) -> dict:
    text = unicodedata.normalize("NFKC", text).casefold().strip()
    command = text.startswith(("/", "!", ".", "?")) or text.startswith((
        "don't be alarmed, we're removing inactive", "don't be alarmed, we're cleaning up",
        "[relay test]", "[test]"))
    text = re.sub(r"\|h[^|]*\|h.*?\|h|https?://\S+|www\.\S+|<[@#:\!a][^>]*>", " ", text)
    text = re.sub(r"\|c[0-9a-f]{8}|\|r|\|t.*?\|t", "", text)
    normal = " ".join(re.findall(r"[^\W_]+", text, re.UNICODE))
    letters = {c for c in normal if c.isalpha()}
    return dict(fingerprint=hashlib.sha256(normal.encode()).hexdigest(), length=len(normal),
                words=len(normal.split()), quality=not command and len(normal) >= 5 and len(letters) >= 3)
