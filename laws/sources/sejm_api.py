"""The Sejm's ELI API: the catalogue of Polish acts and their official texts.

https://api.sejm.gov.pl/eli (public, no key). The catalogue gives metadata for
every act in Dziennik Ustaw. The text of an act is fetched when it is needed:

* statutes have a unified text (type "U"), a PDF that the Sejm Chancellery
  updates with every amendment, including adopted changes that are not in force
  yet. It gives today's wording and the list of pending changes;
* regulations don't have one. Their latest consolidated text is read from HTML,
  and amendments published after it are named in the version's label.
"""

from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from itertools import chain, repeat

from laws.domain.units import ActMetadata, ActText, PendingChange, Unit
from laws.sources import nalegalu, sejm_text
from laws.sources.pl import normalize_act_type

SOURCE_NAME = "sejm"
API = "https://api.sejm.gov.pl/eli/acts"
CATALOGUE_TYPES = ("Ustawa", "Rozporządzenie")
PAGE_SIZE = 500
_IN_FORCE = {"IN_FORCE": True, "NOT_IN_FORCE": False}


class TextUnavailable(Exception):
    """The Sejm publishes this act only as a scan or not at all."""


def fetch_metadata(eli: str) -> dict:
    return json.loads(_get(eli))


def iter_catalogue(types: tuple[str, ...] = CATALOGUE_TYPES) -> Iterator[ActMetadata]:
    """Metadata of every act of the given types that is in force."""

    def page(act_type: str, offset: int) -> dict:
        return json.loads(_get("search", publisher="DU", type=act_type, inForce=1, limit=PAGE_SIZE, offset=offset))

    with ThreadPoolExecutor(max_workers=4) as pool:
        for act_type in types:
            first = page(act_type, 0)
            rest = pool.map(page, repeat(act_type), range(PAGE_SIZE, first["totalCount"], PAGE_SIZE))
            for result in chain([first], rest):
                yield from map(to_metadata, result["items"])


def to_metadata(item: dict) -> ActMetadata:
    return ActMetadata(
        jurisdiction="pl",
        source_id=f"{item['publisher']}/{item['year']}/{item['pos']}",
        title=item["title"].strip(),
        native_type=item["type"],
        act_type=normalize_act_type(item["type"], item["title"]),
        status=item.get("status"),
        in_force=_IN_FORCE.get(item.get("inForce")),
        published_on=item.get("promulgation"),
        in_force_from=item.get("entryIntoForce"),
        keywords=item.get("keywords") or [],
        source_url=f"https://isap.sejm.gov.pl/isap.nsf/DocDetails.xsp?id={item['address']}",
        display_address=item.get("displayAddress"),
        source_changed_at=item.get("changeDate"),
    )


def load_act(eli: str) -> ActText:
    """Fetch and parse the most current official text of an act."""
    item = fetch_metadata(eli)
    act = to_metadata(item)
    unified = next((t["fileName"] for t in item.get("texts", []) if t["type"] == "U"), None)
    if unified:
        return _from_unified(act, _get(f"{eli}/text/U/{urllib.parse.quote(unified)}"))
    return _from_html(act, item)


def _from_unified(act: ActMetadata, pdf: bytes) -> ActText:
    unified = sejm_text.read_unified_pdf(pdf)
    current = nalegalu.parse_body(nalegalu.apply_variant(unified.body, "current"))
    future = nalegalu.parse_body(nalegalu.apply_variant(unified.body, "future"))
    if not any(u.kind == "article" for u, _ in current.walk()):
        raise TextUnavailable(f"No articles found in the unified text of {act.source_id}.")
    day = unified.printed_on or act.source_changed_at[:10]
    return ActText(
        act=act,
        version_id=f"{act.source_id}@{day}",
        version_date=day,
        version_label=f"tekst ujednolicony Kancelarii Sejmu, stan na {_polish_date(day)}",
        root=current,
        pending=pending_changes(current, future, unified.upcoming),
    )


def _from_html(act: ActMetadata, item: dict) -> ActText:
    consolidated = sorted((r["id"] for r in _references(item, "Inf. o tekście jednolitym")), key=_eli_key, reverse=True)
    for eli in [*consolidated, act.source_id]:
        source = item if eli == act.source_id else fetch_metadata(eli)
        if not source.get("textHTML"):
            continue
        # An act can also be opened by its consolidated text's own number ("Obwieszczenie ... ").
        is_consolidated = eli != act.source_id or act.act_type == "consolidated_text"
        document = _get(f"{eli}/text.html").decode("utf-8")
        root = sejm_text.read_html(document, consolidated=is_consolidated)
        if not root.children:
            continue
        later = [r["id"] for r in _references(item, "Akty zmieniające") if _eli_key(r["id"]) > _eli_key(eli)]
        name = "tekst jednolity" if is_consolidated else "tekst ogłoszony"
        label = f"{name} {source.get('displayAddress', eli)}"
        if later:
            label += f"; nie obejmuje późniejszych zmian: {', '.join(sorted(later, key=_eli_key))}"
        if sejm_text.has_annexes(document, consolidated=is_consolidated):
            label += "; bez załączników, które są w ISAP"
        return ActText(
            act=act, version_id=eli, version_date=source.get("promulgation") or act.published_on, version_label=label, root=root
        )
    raise TextUnavailable(f"{act.source_id} is published only as a PDF scan.")


def pending_changes(current: Unit, future: Unit, notes: list[sejm_text.UpcomingChange]) -> list[PendingChange]:
    """Provisions whose wording differs once every adopted amendment is in force."""
    now = {u.address: u for u, _ in current.walk()}
    then = {u.address: u for u, _ in future.walk()}
    changed = [a for a, u in then.items() if a not in now or now[a].content_hash() != u.content_hash()]
    changed += [a for a in now if a not in then]
    changes = []
    for address in changed:
        note = _note_for(address, notes)
        unit = then.get(address)
        changes.append(
            PendingChange(
                address=address,
                text=" ".join(filter(None, [unit.label, unit.heading, unit.text, unit.tail])) if unit else "",
                in_force_from=note.in_force_from if note else None,
                amended_by=note.amended_by if note else None,
            )
        )
    return changes


def _note_for(address: str, notes: list[sejm_text.UpcomingChange]) -> sejm_text.UpcomingChange | None:
    """The margin note about this provision: same article, and same paragraph if a note names it."""
    article = re.match(r"art_([^/~]+)", address)
    if not article:
        return None
    same_article = [n for n in notes if n.article == article[1]]
    paragraph = re.search(r"/par_([^/~]+)", address)
    if paragraph:
        exact = [n for n in same_article if re.search(rf"(?:ust\.|§)[^;]*\b{re.escape(paragraph[1])}\b", n.note)]
        same_article = exact or same_article
    return min(same_article, key=lambda n: n.in_force_from or "9999", default=None)


def _references(item: dict, kind: str) -> list[dict]:
    return item.get("references", {}).get(kind, [])


def _eli_key(eli: str) -> tuple[int, int]:
    _, year, position = eli.split("/")
    return int(year), int(position)


def _polish_date(iso: str) -> str:
    return date.fromisoformat(iso).strftime("%d.%m.%Y")


def _get(path: str, **params) -> bytes:
    url = f"{API}/{path}" + (f"?{urllib.parse.urlencode(params)}" if params else "")
    request = urllib.request.Request(url, headers={"User-Agent": "LawHub"})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                return response.read()
        except urllib.error.HTTPError as exc:
            if exc.code < 500 or attempt == 2:
                raise
        except (urllib.error.URLError, TimeoutError):
            if attempt == 2:
                raise
        time.sleep(1 + attempt)
