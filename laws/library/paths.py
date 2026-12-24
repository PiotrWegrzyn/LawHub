"""File and folder names in the library: readable, ASCII, and sorted in
document order on GitHub (numbers are zero-padded, Roman numerals converted)."""

from __future__ import annotations

import re
import unicodedata

from laws.domain.units import Unit

CONTAINER_PREFIX = {
    "part": "czesc",
    "book": "ksiega",
    "title": "tytul",
    "division": "dzial",
    "chapter": "rozdzial",
    "section": "oddzial",
}

_POLISH = str.maketrans("ąćęłńóśźżĄĆĘŁŃÓŚŹŻ", "acelnoszzACELNOSZZ")
_SUPERSCRIPT = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹", "0123456789")
_ROMAN = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100, "D": 500, "M": 1000}


def slugify(text: str, max_len: int = 48) -> str:
    text = unicodedata.normalize("NFKD", text.translate(_POLISH)).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", text).strip("-").lower()
    if len(slug) > max_len:
        slug = slug[:max_len].rsplit("-", 1)[0]
    return slug


def roman_to_int(numeral: str) -> int | None:
    if not numeral or any(ch not in _ROMAN for ch in numeral):
        return None
    total = 0
    for ch, nxt in zip(numeral, numeral[1:] + " "):
        value = _ROMAN[ch]
        total += -value if nxt in _ROMAN and _ROMAN[nxt] > value else value
    return total


def number_key(number: str | None, width: int) -> str:
    """Sortable form of a unit number: "81a" -> "0081a", "XI" -> "11", "10¹" -> "0010-1"."""
    if not number:
        return ""
    if m := re.fullmatch(r"(\d+)([a-z]*)([⁰¹²³⁴⁵⁶⁷⁸⁹]*[a-z]*)", number):
        key = m.group(1).zfill(width) + m.group(2)
        return f"{key}-{m.group(3).translate(_SUPERSCRIPT)}" if m.group(3) else key
    if (m := re.fullmatch(r"([IVXLCDM]+)([a-z]*)", number)) and (value := roman_to_int(m.group(1))):
        return str(value).zfill(width) + m.group(2)
    return slugify(number)


def container_dir(unit: Unit) -> str:
    parts = [CONTAINER_PREFIX[unit.kind], number_key(unit.number, 2)]
    if unit.heading:
        parts.append(slugify(unit.heading, 40))
    return "-".join(p for p in parts if p)


def provision_file(unit: Unit) -> str:
    if unit.kind == "annex":
        return f"zalacznik-{number_key(unit.number, 2)}.md"
    prefix = "par" if unit.label.startswith("§") else "art"
    return f"{prefix}-{number_key(unit.number, 4)}.md"


def unique(name: str, taken: set[str]) -> str:
    """Make a file or folder name unique among its siblings ("art-0005_2.md")."""
    if name not in taken:
        taken.add(name)
        return name
    stem, dot, ext = name.partition(".")
    n = 2
    while f"{stem}_{n}{dot}{ext}" in taken:
        n += 1
    taken.add(f"{stem}_{n}{dot}{ext}")
    return f"{stem}_{n}{dot}{ext}"
