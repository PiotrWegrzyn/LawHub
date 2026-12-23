"""Read an act back from the library into a Unit tree (the inverse of writer)."""

from __future__ import annotations

import re
from pathlib import Path

import yaml

from laws.domain.units import ActMetadata, ActText, Unit, assign_addresses
from laws.library.markdown import parse_article, read_meta, unescape
from laws.library.writer import CONTENTS_HEADING

_ENTRY_LINK = re.compile(r"^- \**\[.*?\]\(([^)]+)\)")


def read_act(folder: Path) -> ActText:
    meta = yaml.safe_load((folder / "akt.yaml").read_text(encoding="utf-8"))
    root = Unit("act", heading=meta["tytul_pelny"])
    for entry in _contents(folder):
        if entry == "wstep.md":
            root.text = unescape((folder / entry).read_text(encoding="utf-8").split("\n\n", 1)[1].strip())
        else:
            root.children.append(_read_entry(folder / entry))
    assign_addresses(root)
    source = meta.get("zrodlo", {})
    return ActText(
        act=ActMetadata(
            jurisdiction=meta.get("jurysdykcja", "pl"),
            source_id=meta["eli"],
            title=meta["tytul_pelny"],
            native_type=meta.get("rodzaj", ""),
            act_type=meta.get("typ", "other"),
            status=meta.get("status"),
            in_force=meta.get("w_mocy"),
            published_on=meta.get("data_ogloszenia"),
            display_address=meta.get("adres_publikacyjny"),
            source_url=source.get("isap"),
        ),
        version_id=source.get("wersja", f"biblioteka:{meta['eli']}"),
        version_date=str(meta["stan_prawny"]),
        version_label=source.get("opis_wersji", f"stan prawny {meta['stan_prawny']}"),
        root=root,
    )


def _contents(folder: Path) -> list[str]:
    """Children listed in a folder README, in document order."""
    text = (folder / "README.md").read_text(encoding="utf-8")
    section = text.split(CONTENTS_HEADING, 1)[1]
    return [m.group(1) for line in section.splitlines() if (m := _ENTRY_LINK.match(line))]


def _read_entry(path: Path) -> Unit:
    if path.is_dir() or str(path).endswith("/"):
        folder = Path(str(path).rstrip("/"))
        meta = read_meta((folder / "README.md").read_text(encoding="utf-8"))
        unit = Unit(meta["kind"], meta.get("number"), meta.get("label", ""), heading=meta.get("heading"))
        unit.text, unit.tail = meta.get("text", ""), meta.get("tail", "")
        unit.children = [_read_entry(folder / entry) for entry in _contents(folder)]
        return unit
    text = path.read_text(encoding="utf-8")
    meta = read_meta(text)
    if meta.get("kind") == "annex":
        # Paragraphs after the source note are the annex's lines.
        body = [p.strip("\n") for p in text.split("\n\n", 1)[1].split("\n\n")]
        lines = [unescape(p) for p in body if p and not p.startswith(("# ", "**", "> "))]
        return Unit("annex", meta.get("number"), meta.get("label", ""), heading=meta.get("heading"), text="\n".join(lines))
    return parse_article(text)
