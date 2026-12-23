"""Build the library from its catalogue and book definitions.

    katalog.yaml          acts: folder -> ELI, source text, short title
    ksiegi/*/ksiega.yaml  books: parts -> acts, optionally limited to chapters

For every act in the catalogue: load today's and the future wording from the
source, tag the provisions, write the act folder. Then write each book's table
of contents, the topic tree and the library README.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import yaml

from laws.domain.units import ActText
from laws.library.markdown import escape
from laws.library.writer import PendingChanges, WrittenAct, write_act
from laws.sources import nalegalu
from tags.tagger import TagRules

ROMAN_PARTS = ["I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X", "XI", "XII"]
NALEGALU_URL = "https://github.com/nalegaluorg/nalegalu/blob/main"
SOURCE_NOTE = (
    "Tekst ujednolicony Kancelarii Sejmu wyodrębniony z PDF przez projekt nalegalu (CC0). "
    "Nie jest tekstem urzędowym: obowiązuje wyłącznie tekst ogłoszony w Dzienniku Ustaw."
)


@dataclass
class BuildReport:
    acts: dict[str, WrittenAct]
    books: list[str]


def build_library(library: Path, nalegalu_root: Path, rules: TagRules | None = None) -> BuildReport:
    rules = rules or TagRules.load()
    catalogue = yaml.safe_load((library / "katalog.yaml").read_text(encoding="utf-8"))["akty"]
    written: dict[str, WrittenAct] = {}
    for folder, entry in catalogue.items():
        written[folder] = _build_act(library / "akty" / folder, folder, entry, nalegalu_root, rules)

    books = []
    for definition in sorted((library / "ksiegi").glob("*/ksiega.yaml")):
        book = yaml.safe_load(definition.read_text(encoding="utf-8"))
        (definition.parent / "README.md").write_text(_book_readme(book, written), encoding="utf-8")
        books.append(definition.parent.name)

    (library / "tematy.yaml").write_text(_topic_tree(rules), encoding="utf-8")
    (library / "README.md").write_text(_library_readme(library, written), encoding="utf-8")
    return BuildReport(written, books)


def _build_act(dest: Path, folder: str, entry: dict, nalegalu_root: Path, rules: TagRules) -> WrittenAct:
    source_dir = nalegalu.find_act_dir(nalegalu_root, entry.get("tekst", entry["eli"]))
    current = nalegalu.load_act(source_dir, variant="current")
    future = nalegalu.load_act(source_dir, variant="future")
    # The act's identity is its own ELI, even when the text comes from a
    # consolidated-text notice: amendments always point at the base act.
    current.act.source_id = future.act.source_id = entry["eli"]

    tags = {address: slugs for address, slugs in rules.tag(current).items() if not address.startswith("zal_")}
    metadata = _act_metadata(current, entry, source_dir, nalegalu_root)
    return write_act(
        current, dest, title=entry["tytul"], metadata=metadata, tags=tags, pending=pending_changes(current, future)
    )


def pending_changes(current: ActText, future: ActText) -> PendingChanges:
    def provisions(text: ActText) -> dict[str, str]:
        return {u.address: u.content_hash() for u, _ in text.root.walk() if u.address and not u.address.startswith("zal_")}

    now, later = provisions(current), provisions(future)
    return PendingChanges(
        added=[a for a in later if a not in now],
        removed=[a for a in now if a not in later],
        modified=[a for a in now if a in later and now[a] != later[a]],
    )


def _act_metadata(text: ActText, entry: dict, source_dir: Path, nalegalu_root: Path) -> dict:
    act = text.act
    return {
        "eli": entry["eli"],
        "jurysdykcja": act.jurisdiction,
        "tytul": entry["tytul"],
        "tytul_pelny": entry.get("tytul_pelny", act.title),
        "rodzaj": act.native_type,
        "typ": act.act_type,
        "status": act.status,
        "w_mocy": act.in_force,
        "adres_publikacyjny": act.display_address,
        "data_ogloszenia": act.published_on,
        "stan_prawny": text.version_date,
        "zrodlo": {
            "nazwa": "nalegalu",
            "dokument": entry.get("tekst", entry["eli"]),
            "url": f"{NALEGALU_URL}/{source_dir.relative_to(nalegalu_root)}/index.md",
            "isap": act.source_url,
            "wersja": text.version_id,
            "opis_wersji": text.version_label,
            "uwagi": SOURCE_NOTE,
        },
    }


def _book_readme(book: dict, written: dict[str, WrittenAct]) -> str:
    acts_in_book = [ref["akt"] for part in book["czesci"] for ref in part["akty"]]
    lines = [f"# Księga: {escape(book['tytul'])}", "", book.get("opis", "").strip(), ""]
    lines += [
        "| | |",
        "|---|---|",
        f"| Akty | {len(acts_in_book)} |",
        f"| Artykuły (w rozporządzeniach §) | {sum(written[a].articles for a in acts_in_book)} |",
        "| Źródło tekstów | nalegalu (CC0): teksty ujednolicone Kancelarii Sejmu, nieurzędowe |",
        "",
        "## Spis treści",
    ]
    for number, part in zip(ROMAN_PARTS, book["czesci"]):
        lines += ["", f"### {number}. {escape(part['tytul'])}", ""]
        if part.get("opis"):
            lines += [part["opis"].strip(), ""]
        for ref in part["akty"]:
            act = written[ref["akt"]]
            base = f"../../akty/{act.folder}/"
            if ref.get("zakres"):
                chapters = [_resolve_chapter(act, wanted) for wanted in ref["zakres"]]
                scope = ", ".join(f"[{escape(label)}]({base}{path})" for label, path in chapters)
                lines.append(f"- [{escape(act.title)}]({base}) — w tej księdze: {scope}")
            else:
                size = f"{act.articles} {act.unit_name}" if act.articles else "tekst bez podziału na jednostki"
                lines.append(f"- [{escape(act.title)}]({base}) — cały akt, {size}")

    pending = [(a, written[a].pending) for a in dict.fromkeys(acts_in_book) if written[a].pending and written[a].pending.total]
    if pending:
        lines += [
            "",
            "## Zmiany oczekujące na wejście w życie",
            "",
            "Uchwalone zmiany, które w dniu stanu prawnego tekstów jeszcze nie obowiązywały. "
            "W docelowym repozytorium każda będzie pull requestem scalanym w dniu wejścia w życie.",
            "",
            "| Akt | Przepisy do zmiany |",
            "|---|---:|",
        ]
        lines += [f"| [{escape(written[a].title)}](../../akty/{a}/) | {p.total} |" for a, p in pending]
    if book.get("braki"):
        lines += ["", "## Czego jeszcze brakuje", ""] + [f"- {escape(item)}" for item in book["braki"]]
    return "\n".join(lines) + "\n"


def _resolve_chapter(act: WrittenAct, wanted: str) -> tuple[str, str]:
    """Find the container whose "label heading" starts with `wanted`."""
    norm = lambda s: " ".join(s.lower().split())  # noqa: E731
    matches = [(label, act.paths[address]) for address, label in act.labels.items() if norm(label).startswith(norm(wanted))]
    if len(matches) != 1:
        found = ", ".join(label for label, _ in matches) or "nic"
        raise ValueError(f"{act.folder}: zakres {wanted!r} pasuje do {len(matches)} jednostek ({found})")
    return matches[0]


def _topic_tree(rules: TagRules) -> str:
    header = (
        "# Drzewo tematów wspólne dla wszystkich ksiąg. Temat z kropkami to gałąź:\n"
        "# obserwowanie \"transport.vehicles\" obejmuje wszystkie tematy pod nim.\n"
        "# Wygenerowane z tags/rules/pl_driving.yaml w repozytorium LawHub.\n"
    )
    tree = {slug: names for slug, names in sorted(rules.tags.items())}
    return header + yaml.safe_dump(tree, allow_unicode=True, sort_keys=False, width=1000)


def _library_readme(library: Path, written: dict[str, WrittenAct]) -> str:
    books = []
    for definition in sorted((library / "ksiegi").glob("*/ksiega.yaml")):
        book = yaml.safe_load(definition.read_text(encoding="utf-8"))
        count = len({ref["akt"] for part in book["czesci"] for ref in part["akty"]})
        books.append(f"- [{escape(book['tytul'])}](ksiegi/{definition.parent.name}/) — {count} aktów")
    template = (Path(__file__).parent / "templates" / "library_readme.md").read_text(encoding="utf-8")
    return template.format(books="\n".join(books), acts=len(written))
