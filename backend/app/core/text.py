"""Normalização do texto pesquisável dos arquivos."""

from collections.abc import Iterable
from unicodedata import combining, normalize


def normalize_search_text(text: str) -> str:
    decomposed = normalize("NFD", text.lower())
    without_accents = "".join(char for char in decomposed if not combining(char))
    return normalize("NFC", without_accents).strip()


def build_file_search_text(
    name: str, description: str | None = None, tags: Iterable[str] = ()
) -> str:
    return normalize_search_text(" ".join(part for part in (name, description, *tags) if part))
