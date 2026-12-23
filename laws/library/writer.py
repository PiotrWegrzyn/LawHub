"""Write an act into the library. The act's folder is generated: it is replaced
on every build, so hand edits belong in katalog.yaml or the book definitions."""

from __future__ import annotations

import shutil
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from laws.domain.units import CONTAINER_KINDS, ActText, Unit
from laws.library.markdown import escape, meta_comment, render_article
from laws.library.paths import container_dir, provision_file, unique

SNIPPET_LEN = 90
CONTENTS_HEADING = "## Zawartość"
WHOLE_ACT_KEY = "akt"  # key for the act itself in tematy.yaml


@dataclass
class PendingChanges:
    """Provisions that differ between today's text and the text after adopted
    amendments take effect (from the source's unified-text markers)."""

    added: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    modified: list[str] = field(default_factory=list)

    @property
    def total(self) -> int:
        return len(self.added) + len(self.removed) + len(self.modified)


@dataclass
class WrittenAct:
    folder: str
    title: str
    paths: dict[str, str]  # unit address -> path inside the act folder ("x/" for folders)
    labels: dict[str, str]  # unit address -> "Rozdział XI Wykroczenia ..." for containers
    articles: int
    pending: PendingChanges | None
    unit_name: str = "art."  # "§" for regulations, whose basic unit is the paragraph


def write_act(
    text: ActText,
    dest: Path,
    *,
    title: str,
    metadata: dict,
    tags: dict[str, list[str]],
    pending: PendingChanges | None = None,
) -> WrittenAct:
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    written = WrittenAct(dest.name, title, {"": ""}, {}, 0, pending)

    entries = _write_children(text.root, dest, dest, written)
    if text.root.text:
        (dest / "wstep.md").write_text(f"# Wstęp\n\n{escape(text.root.text)}\n", encoding="utf-8")
        entries.insert(0, "- [Wstęp](wstep.md) — tekst przed pierwszym artykułem")

    (dest / "akt.yaml").write_text(_yaml(metadata), encoding="utf-8")
    (dest / "tematy.yaml").write_text(
        "# Tematy przypisane przepisom: adres przepisu -> tematy (\"akt\" = cały akt).\n"
        "# Wygenerowane regułami z tags/rules/pl_driving.yaml w repozytorium LawHub.\n"
        + _yaml({address or WHOLE_ACT_KEY: sorted(slugs) for address, slugs in tags.items()}),
        encoding="utf-8",
    )
    (dest / "README.md").write_text(_act_readme(title, metadata, entries, written), encoding="utf-8")
    return written


def _write_children(unit: Unit, folder: Path, act_root: Path, written: WrittenAct) -> list[str]:
    """Write a unit's children into `folder`; return its contents list for the README."""
    taken = {"README.md", "akt.yaml", "tematy.yaml", "wstep.md"}
    entries = []
    for child in unit.children:
        if child.kind in CONTAINER_KINDS:
            name = unique(container_dir(child), taken)
            sub = folder / name
            sub.mkdir()
            written.paths[child.address] = f"{sub.relative_to(act_root)}/"
            written.labels[child.address] = " ".join(filter(None, [child.label, child.heading]))
            sub_entries = _write_children(child, sub, act_root, written)
            (sub / "README.md").write_text(_container_readme(child, sub_entries), encoding="utf-8")
            heading = f" – {escape(child.heading)}" if child.heading else ""
            entries.append(f"- **[{escape(child.label)}{heading}]({name}/)**")
            continue
        name = unique(provision_file(child), taken)
        path = folder / name
        if child.kind == "annex":
            path.write_text(_annex_markdown(child), encoding="utf-8")
            entries.append(f"- [{escape(child.label)}]({name}) {_snippet(child.heading or '')}".rstrip())
        else:
            path.write_text(render_article(child), encoding="utf-8")
            written.articles += 1
            written.unit_name = "§" if child.label.startswith("§") else "art."
            entries.append(f"- [{escape(child.label)}]({name}) {_snippet(_first_text(child))}".rstrip())
        for sub_unit, _ in child.walk():
            written.paths[sub_unit.address] = str(path.relative_to(act_root))
    return entries


def _act_readme(title: str, meta: dict, entries: list[str], written: WrittenAct) -> str:
    source = meta.get("zrodlo", {})
    rows = [
        ("Tytuł", meta.get("tytul_pelny", "")),
        ("ELI", meta.get("eli", "")),
        ("Adres publikacyjny", meta.get("adres_publikacyjny") or ""),
        ("Rodzaj aktu", meta.get("rodzaj", "")),
        ("Status", meta.get("status") or ""),
        ("Stan prawny tekstu", meta.get("stan_prawny", "")),
        ("Źródło tekstu", f"[{source.get('nazwa', '')}]({source.get('url', '')})" if source.get("url") else ""),
        ("Tekst urzędowy", f"[ISAP]({source['isap']})" if source.get("isap") else ""),
    ]
    lines = [f"# {escape(title)}", "", "| | |", "|---|---|"]
    lines += [f"| {name} | {value} |" for name, value in rows if value]
    if source.get("uwagi"):
        lines += ["", f"> {source['uwagi']}"]
    if written.pending and written.pending.total:
        lines += ["", *_pending_section(written)]
    lines += ["", CONTENTS_HEADING, "", *entries, ""]
    return "\n".join(lines)


def _pending_section(written: WrittenAct) -> list[str]:
    pending = written.pending
    by_article: dict[str, list[int]] = {}
    for kind, addresses in enumerate([pending.added, pending.modified, pending.removed]):
        for address in addresses:
            top = address.split("/")[0] if address.startswith(("art_", "par_")) else address
            by_article.setdefault(top, [0, 0, 0])[kind] += 1
    lines = [
        "## Zmiany oczekujące na wejście w życie",
        "",
        "Zmiany już uchwalone, które w dniu stanu prawnego tekstu jeszcze nie obowiązywały. "
        "Tekst w tym folderze to brzmienie obowiązujące; nowe brzmienie trafi tu jako pull request, "
        "scalany w dniu wejścia zmiany w życie. Daty wejścia w życie uzupełnimy z Dziennika Ustaw.",
        "",
        "| Przepis | Nowe | Zmienione | Usunięte |",
        "|---|---:|---:|---:|",
    ]
    for top, (added, modified, removed) in by_article.items():
        path = written.paths.get(top)
        name = top.replace("art_", "Art. ").replace("par_", "§ ") if top.startswith(("art_", "par_")) else written.labels.get(top, top)
        cell = f"[{escape(name)}]({path})" if path else f"{escape(name)} (nowy)"
        lines.append(f"| {cell} | {added or ''} | {modified or ''} | {removed or ''} |")
    return lines


def _container_readme(unit: Unit, entries: list[str]) -> str:
    meta = {"kind": unit.kind, "number": unit.number, "label": unit.label, "heading": unit.heading}
    # Text printed directly under a heading, e.g. "Art. 141–143. (pominięte)".
    meta |= {key: value for key, value in (("text", unit.text), ("tail", unit.tail)) if value}
    lines = [meta_comment(meta), f"# {escape(unit.label)}"]
    if unit.heading:
        lines += ["", f"**{escape(unit.heading)}**"]
    lines += [line for text in (unit.text, unit.tail) if text for line in ("", escape(text))]
    lines += ["", CONTENTS_HEADING, "", *entries, ""]
    return "\n".join(lines)


def _annex_markdown(unit: Unit) -> str:
    meta = {"kind": "annex", "number": unit.number, "label": unit.label, "heading": unit.heading}
    lines = [meta_comment(meta), f"# {escape(unit.label)}"]
    if unit.heading:
        lines += ["", f"**{escape(unit.heading)}**"]
    lines += ["", "> Tekst załącznika wyodrębniony z PDF (często wzory formularzy); może być nieczytelny."]
    for line in unit.text.split("\n"):
        lines += ["", escape(line)]
    return "\n".join(lines) + "\n"


def _first_text(unit: Unit) -> str:
    for sub, _ in unit.walk():
        if sub.text:
            return sub.text
    return ""


def _snippet(text: str) -> str:
    text = " ".join(text.split())
    if len(text) > SNIPPET_LEN:
        text = text[:SNIPPET_LEN].rsplit(" ", 1)[0] + "…"
    return f"— {escape(text)}" if text else ""


def _yaml(data) -> str:
    return yaml.safe_dump(data, allow_unicode=True, sort_keys=False, width=1000, default_flow_style=None)
