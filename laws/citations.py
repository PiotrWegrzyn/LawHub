"""Provision addresses the way lawyers write them."""

from __future__ import annotations

_WORDS = {"art": "art.", "pt": "pkt", "lit": "lit.", "ind": "tiret", "zal": "załącznik nr"}


def cite(address: str, labels: dict[str, str] | None = None) -> str:
    """Turn "art_10/par_1/pt_2" into "art. 10 ust. 1 pkt 2".

    Some statutes number paragraphs "§ 1" instead of "ust. 1"; `labels` maps
    addresses to printed labels and tells them apart.
    """
    parts = []
    for prefix in address_prefixes(address):
        kind, _, number = prefix.rpartition("/")[2].partition("_")
        if kind == "par":
            word = "§" if "/" not in prefix or (labels or {}).get(prefix, "").startswith("§") else "ust."
        else:
            word = _WORDS.get(kind, kind)
        parts.append(f"{word} {number.partition('~')[0]}")
    return " ".join(parts)


def address_prefixes(address: str) -> list[str]:
    """ "art_1/par_2" -> ["art_1", "art_1/par_2"]"""
    parts = address.split("/")
    return ["/".join(parts[: i + 1]) for i in range(len(parts))]
