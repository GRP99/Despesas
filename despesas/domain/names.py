"""Text folding for names and search."""

from __future__ import annotations

import unicodedata


def fold(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(char for char in decomposed if not unicodedata.combining(char)).casefold()


def clean_name(text: str) -> str:
    """NFC text with trimmed ends and single spaces between words."""
    return " ".join(unicodedata.normalize("NFC", text).split())


def name_key(text: str) -> str:
    """Uniqueness key for names: case-insensitive, accent-sensitive."""
    return clean_name(text).casefold()
