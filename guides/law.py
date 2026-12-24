"""The provisions behind a guide: their wording today, and whether it moved.

Every cited provision has its wording stored in `content/checked.yaml` as it
was when a person last checked the guide against it. If the law in the database
says something else today, the step that relies on it is flagged until somebody
reads the new wording and runs `manage.py check_guides --accept`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from functools import lru_cache

import yaml
from django.db.models import Q

from guides.content import CONTENT, LawRef, load
from laws.citations import address_prefixes, cite
from laws.models import Act, ActVersion, ProvisionText
from laws.reading import in_reading_order

CHECKED = CONTENT / "checked.yaml"


@dataclass
class Line:
    level: int
    label: str
    text: str


@dataclass
class Upcoming:
    """An adopted change to a cited provision."""

    in_force_from: date | None
    amended_by: str
    lines: list[str]

    @property
    def already_in_force(self) -> bool:
        return self.in_force_from is not None and self.in_force_from <= date.today()


@dataclass
class Basis:
    ref: LawRef
    citation: str
    url: str = ""
    context: list[Line] = field(default_factory=list)  # what the provision hangs under ("Zwalnia się od podatku:")
    lines: list[Line] = field(default_factory=list)
    upcoming: list[Upcoming] = field(default_factory=list)
    checked_text: str | None = None
    checked_on: str = ""
    loaded: bool = False  # the act's text is in the database

    @property
    def text(self) -> str:
        return "\n".join(f"{line.label} {line.text}".strip() for line in self.lines)

    @property
    def missing(self) -> bool:
        """The act is loaded but no longer has this provision."""
        return self.loaded and not self.lines

    @property
    def changed(self) -> bool:
        return self.loaded and self.checked_text is not None and self.text != self.checked_text


def resolve(refs: list[LawRef]) -> dict[LawRef, Basis]:
    """Look up provisions that the guides cite."""
    names = load().act_names
    acts = {
        a.source_id: a
        for a in Act.objects.filter(jurisdiction__code="pl", source_id__in={r.act for r in refs}).select_related("jurisdiction")
    }
    versions = {v.act_id: v for v in ActVersion.objects.filter(act__in=acts.values(), is_current=True)}
    checked = checked_wording()
    result = {}
    for ref in refs:
        act = acts.get(ref.act)
        version = versions.get(act.id) if act else None
        texts = _cited_texts(ref.act, version.pk, version.content_hash) if version else {}
        parents = address_prefixes(ref.address)[:-1]
        snapshot = checked.get(str(ref), {})
        result[ref] = Basis(
            ref=ref,
            citation=f"{names[ref.act]}, {cite(ref.address, {a: pt.label for a, pt in texts.items()})}",
            url=f"{act.get_absolute_url()}#{ref.address.replace('/', '-')}" if act else "",
            context=[Line(0, texts[a].label, _squash(texts[a].text)) for a in parents if a in texts and texts[a].text],
            lines=_lines([pt for a, pt in texts.items() if a == ref.address or a.startswith(f"{ref.address}/")]),
            upcoming=_upcoming(ref.address, version.pending) if version else [],
            checked_text=snapshot.get("text"),
            checked_on=snapshot.get("checked_on", ""),
            loaded=version is not None,
        )
    return result


@lru_cache(maxsize=256)
def _cited_texts(act: str, version_id: int, content_hash: str) -> dict[str, ProvisionText]:
    """Everything the guides cite from one act, by address, in document order.

    Includes what is under each provision and its parents. Cached because a
    version's wording never changes; the hash is part of the key for tests,
    where row ids repeat.
    """
    wanted = Q()
    for ref in load().law_refs():
        if ref.act == act:
            wanted |= Q(provision__address__in=address_prefixes(ref.address)) | Q(provision__address__startswith=f"{ref.address}/")
    texts = ProvisionText.objects.filter(wanted, version_id=version_id).select_related("provision").order_by("ordinal")
    return {pt.provision.address: pt for pt in texts}


@lru_cache(maxsize=1)
def checked_wording() -> dict[str, dict]:
    return (yaml.safe_load(CHECKED.read_text(encoding="utf-8")) or {}) if CHECKED.exists() else {}


def _lines(texts: list[ProvisionText]) -> list[Line]:
    base = texts[0].depth if texts else 0
    return [
        Line(pt.depth - base, "", _squash(tail)) if tail else Line(pt.depth - base, pt.label, _squash(f"{pt.heading} {pt.text}"))
        for pt, tail in in_reading_order(texts)
    ]


def _upcoming(address: str, pending: list[dict]) -> list[Upcoming]:
    groups: dict[tuple[str, str], list[str]] = {}
    for change in pending:
        other = change["address"]
        if other == address or other.startswith(f"{address}/") or address.startswith(f"{other}/"):
            key = (change.get("in_force_from") or "", change.get("amended_by") or "")
            groups.setdefault(key, []).append(change["text"] or f"{cite(other)}: przepis zostanie uchylony")
    return [
        Upcoming(date.fromisoformat(day) if day else None, amended_by, lines)
        for (day, amended_by), lines in sorted(groups.items())
    ]


def _squash(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()
