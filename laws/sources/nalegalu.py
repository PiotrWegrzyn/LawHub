"""Import Polish acts from a local checkout of the nalegalu dataset.

nalegalu (https://github.com/nalegaluorg/nalegalu, CC0) publishes ~20k Polish
acts as Markdown, one directory per act named after its ISAP address::

    inne/WDU19970980602/index.md

Each ``index.md`` has YAML frontmatter followed by the act text in a fairly
regular Markdown dialect:

    #### Rozdział 1 Przepisy ogólne        <- containers as headings
    **Art. 5.** Optional text             <- articles (regulations: **§ 5.**)
    1. Text                               <- ustęp; in codes "§ 1. Text"
    - **1)** text                         <- punkt
        - **a)** text                     <- litera
            - text                        <- tiret

The text is mostly extracted from PDFs, so it carries PDF artifacts (stray
wrapped fragments, footnote bleed). We repair the cheap ones and record the
source as lower-quality so the official ELI pipeline can replace it later.

Most texts are the Sejm Chancellery's unified texts, which carry amendments
that are adopted but not yet in force inline: "[wording being replaced]" and
"<future wording>". `load_act(variant=...)` resolves them into today's text
("current") or the text after those amendments ("future").
"""

from __future__ import annotations

import re
from pathlib import Path

import yaml

from laws.domain.units import KIND_RANK, ActMetadata, ActText, Unit, assign_addresses
from laws.sources.pl import normalize_act_type

SOURCE_NAME = "nalegalu"

# "81", "81a", "182¹", "182¹a"
NUM = _NUM = r"\d+[a-z]*(?:[¹²³⁴⁵⁶⁷⁸⁹⁰]+[a-z]*)?"
# Line prefix for wrap-up text after a list, followed by the level that owns the
# list: 1 = paragraph or article, 2 = point. Written by `sejm_text`.
TAIL_MARK = "~tail~"

_CONTAINERS = [
    (re.compile(r"^(?:CZĘŚĆ|Część)\s+(\S+)\s*(.*)$"), "part"),
    (re.compile(r"^(?:KSIĘGA|Księga)\s+(\S+)\s*(.*)$"), "book"),
    (re.compile(r"^(?:TYTUŁ|Tytuł)\s+([IVXLC]+[a-z]*)\b\s*(.*)$"), "title"),
    # The Labour Code numbers its divisions in words: "DZIAŁ PIERWSZY".
    (re.compile(r"^(?:DZIAŁ|Dział)\s+([IVXLC]+[a-z]*|\d+[a-z]*|[A-ZĄĆĘŁŃÓŚŹŻ]{5,}[a-z]?)\b\s*(.*)$"), "division"),
    (re.compile(r"^(?:ROZDZIAŁ|Rozdział)\s+([IVXLC]+[a-z]*|\d+[a-z]*)\b\s*(.*)$"), "chapter"),
    (re.compile(r"^(?:ODDZIAŁ|Oddział)\s+(\d+[a-z]*)\b\s*(.*)$"), "section"),
]
# Unnumbered part headings in codes, e.g. "## CZĘŚĆ OGÓLNA".
_NAMED_PART = re.compile(r"^(?:CZĘŚĆ|Część)\s+(OGÓLNA|SZCZEGÓLNA|WOJSKOWA)\b\s*(.*)$", re.I)

_HEADING = re.compile(r"^(#{2,6})\s+(.*)$")
_ARTICLE = re.compile(rf"^\*\*Art\.\s*({_NUM})\.\*\*\s*(.*)$")
_TOP_PARAGRAPH = re.compile(rf"^\*\*§\s*({_NUM})\.\*\*\s*(.*)$")
# Many regulations print their basic unit without bold: "§ 1. Text".
_PLAIN_TOP_PARAGRAPH = re.compile(rf"^§\s*({_NUM})\.(?:\s+(.*)|$)")
_PARAGRAPH = re.compile(rf"^(?:§\s*)?({_NUM})\.(?:\s+(.*)|$)")
_LIST_ITEM = re.compile(r"^( *)- (?:\*\*([^*]+)\*\*\s*)?(.*)$")
_POINT_LABEL = re.compile(rf"^({_NUM})\)$")
_LETTER_LABEL = re.compile(r"^([a-z]{1,3})\)$")

_ANNEX = re.compile(r"^Załącznik(?:i)?\b(?:\s+nr\s*(\S+))?\s*[—–-]?\s*(.*)$", re.I)

# Unified-text markers. A span never contains another marker; "[x](url)" is a
# Markdown link, not a marker.
_FUTURE_SPAN = re.compile(r"<([^<>\[\]]{1,20000})>")
_REPLACED_SPAN = re.compile(r"\[([^<>\[\]]{1,20000})\](?!\()")
# A marker that starts with a unit label inserts or replaces a whole unit.
_SPAN_ARTICLE = re.compile(rf"^\s*Art\.\s*({_NUM})\.\s*(.*)$", re.S)
_SPAN_PARAGRAPH = re.compile(rf"^\s*((?:§\s*)?{_NUM}\.)\s+(.*)$", re.S)
_SPAN_POINT = re.compile(rf"^\s*({_NUM}\))\s+(.*)$", re.S)
_SPAN_LETTER = re.compile(r"^\s*([a-z]{1,3}\))\s+(.*)$", re.S)

# A paragraph/point that is just a bare number right after text ending like
# "z zastrzeżeniem art. 33 ust." is a PDF line-wrap, not a new unit.
_DANGLING_REF = re.compile(r"(?:\b(?:art|ust|pkt|lit|poz|nr)\.?|§)\s*$")


def find_act_dir(root: Path, eli: str) -> Path:
    """Locate an act directory from its ELI id, e.g. "DU/1997/602"."""
    publisher, year, pos = eli.strip("/").split("/")
    prefix = {"DU": "WDU", "MP": "WMP"}[publisher.upper()]
    # ISAP address: W + DU + year + 3-digit journal number + 4-digit position.
    matches = sorted(root.glob(f"*/{prefix}{year}???{int(pos):04d}"))
    if not matches:
        raise FileNotFoundError(f"{eli} not found in nalegalu checkout {root}")
    return matches[0]


def load_act(act_dir: Path, variant: str = "raw") -> ActText:
    """Load one act. `variant` is "raw" (markers kept as printed), "current"
    (text in force today) or "future" (after adopted amendments take effect)."""
    raw = (act_dir / "index.md").read_text(encoding="utf-8")
    meta, body = _split_frontmatter(raw)
    act = _metadata(meta, body)
    root = parse_body(apply_variant(body, variant))
    root.heading = act.title
    return ActText(
        act=act,
        version_id=f"{SOURCE_NAME}:{act.source_id}",
        version_date=_table_field(body, "Ostatnia zmiana") or act.published_on or "1970-01-01",
        version_label=f"nalegalu snapshot ({_table_field(body, 'Ostatnia zmiana') or 'undated'})",
        root=root,
    )


def apply_variant(body: str, variant: str) -> str:
    """Resolve unified-text markers into today's or the future wording."""
    if variant == "raw":
        return body
    for open_ch, close_ch in (("<", ">"), ("[", "]")):
        body = _drop_orphan_closers(_close_unmatched(body, open_ch, close_ch), open_ch, close_ch)
    if variant == "current":
        keep, drop = _REPLACED_SPAN, _FUTURE_SPAN
    elif variant == "future":
        keep, drop = _FUTURE_SPAN, _REPLACED_SPAN
    else:
        raise ValueError(f"unknown variant {variant!r}")
    # Tidy whitespace only where wording was removed ("pojazd <lub ciągnik>." -> "pojazd.").
    body = drop.sub("\x00", body)
    body = re.sub(r"[ \t]*\x00+(?=[,;:.)])", "", body)
    body = re.sub(r"[ \t]*\x00+[ \t]*", " ", body)
    return keep.sub(_unwrap_span, body)


def _unit_level(text: str) -> int | None:
    """Structural level of a line (or marker content) that starts a unit:
    0 article/heading, 1 paragraph, 2 point, 3 letter; None for plain text."""
    if re.match(r"#{2,6} |\*\*(?:Art\.|§)|Art\.\s*\d", text):
        return 0
    if re.match(rf"(?:§\s*)?{_NUM}\.\s", text):
        return 1
    if re.match(rf"(?:- \*\*)?{_NUM}\)", text):
        return 2
    if re.match(r"\s*(?:- \*\*)?[a-z]{1,3}\)", text):
        return 3
    return None


def _close_unmatched(body: str, open_ch: str, close_ch: str) -> str:
    """Add the closing marker the PDF extraction lost.

    A marker that opens a whole unit ("<5. Zabrania się ...") ends before the
    next line starting a unit of the same or a higher level; any other marker
    ends with its line.
    """
    opens = [m.start() for m in re.finditer(re.escape(open_ch), body)]
    closes = [m.start() for m in re.finditer(re.escape(close_ch), body)]
    unmatched = []
    for i, pos in enumerate(opens):
        next_open = opens[i + 1] if i + 1 < len(opens) else len(body)
        if not any(pos < c < next_open for c in closes):
            unmatched.append(pos)
    for pos in reversed(unmatched):
        line_end = body.find("\n", pos)
        line_end = len(body) if line_end == -1 else line_end
        insert_at = line_end
        level = _unit_level(body[pos + 1 :].lstrip())
        if level is not None:
            cursor = line_end
            while cursor < len(body):
                nxt = body.find("\n", cursor + 1)
                nxt = len(body) if nxt == -1 else nxt
                line = body[cursor + 1 : nxt]
                line_level = _unit_level(line) if line.strip() else None
                if open_ch in line or (line_level is not None and line_level <= level):
                    break
                if line.strip():
                    insert_at = nxt
                cursor = nxt
        body = body[:insert_at] + close_ch + body[insert_at:]
    return body


def _drop_orphan_closers(body: str, open_ch: str, close_ch: str) -> str:
    """Remove closing markers whose opening the PDF extraction lost. Where such
    a change starts is unknowable, so its text stays in both variants."""
    out, depth = [], 0
    for i, ch in enumerate(body):
        if ch == open_ch and not (open_ch == "[" and _is_link_text(body, i)):
            depth += 1
        elif ch == close_ch and not (close_ch == "]" and body.startswith("](", i)):
            if depth == 0:
                continue
            depth -= 1
        out.append(ch)
    return "".join(out)


def _is_link_text(body: str, start: int) -> bool:
    end = body.find("]", start)
    return end != -1 and body.startswith("](", end) and "\n" not in body[start:end]


def _unwrap_span(m: re.Match) -> str:
    """Keep a marker's content; a content that is a whole unit goes on its own line."""
    content = m.group(1).strip()
    line_start = m.string.rfind("\n", 0, m.start()) + 1
    glued = bool(m.string[line_start : m.start()].strip())
    if am := _SPAN_ARTICLE.match(content):
        unit = f"**Art. {am.group(1)}.** {am.group(2)}"
    elif pm := _SPAN_PARAGRAPH.match(content):
        unit = f"{pm.group(1)} {pm.group(2)}"
    elif pm := _SPAN_POINT.match(content):
        unit = f"- **{pm.group(1)}** {pm.group(2)}"
    elif lm := _SPAN_LETTER.match(content):
        unit = f"    - **{lm.group(1)}** {lm.group(2)}"
    else:
        return content
    return f"\n\n{unit}" if glued else unit


def _split_frontmatter(raw: str) -> tuple[dict, str]:
    if not raw.startswith("---"):
        return {}, raw
    _, fm, body = raw.split("---", 2)
    try:
        return yaml.safe_load(fm) or {}, body
    except yaml.YAMLError:
        # A few files have stray tabs or quotes; the fields we need are flat.
        pairs = (line.split(":", 1) for line in fm.splitlines() if ":" in line)
        return {k.strip(): v.strip().strip('"') for k, v in pairs}, body


def _table_field(body: str, name: str) -> str | None:
    m = re.search(rf"^\|\s*{re.escape(name)}\s*\|\s*(.*?)\s*\|\s*$", body, re.M)
    return m.group(1) if m else None


def _metadata(fm: dict, body: str) -> ActMetadata:
    eli = fm.get("eli") or ""
    native_type = fm.get("act_type") or ""
    in_force = _table_field(body, "W mocy")
    return ActMetadata(
        jurisdiction="pl",
        source_id=eli,
        title=str(fm.get("title", "")).strip().rstrip("."),
        native_type=native_type,
        act_type=normalize_act_type(native_type, str(fm.get("title", ""))),
        status=fm.get("status"),
        in_force=None if in_force is None else in_force.lower() == "tak",
        published_on=_table_field(body, "Data ogłoszenia"),
        in_force_from=_table_field(body, "Data wydania"),
        source_url=f"https://isap.sejm.gov.pl/isap.nsf/DocDetails.xsp?id={fm.get('address')}",
        display_address=_table_field(body, "Adres publikacyjny"),
        raw={"nalegalu": fm},
    )


def parse_body(body: str) -> Unit:
    """Parse the Markdown body of an act into a Unit tree."""
    root = Unit(kind="act")
    stack: list[Unit] = [root]
    started = False  # skip the title block and metadata table
    preamble: list[str] = []
    pending_heading: Unit | None = None
    annex: Unit | None = None  # annexes follow the act; their text is kept as lines

    def push(unit: Unit) -> None:
        nonlocal pending_heading
        while len(stack) > 1 and stack[-1].rank >= unit.rank:
            stack.pop()
        stack[-1].children.append(unit)
        stack.append(unit)
        pending_heading = None

    def append_text(text: str) -> None:
        cur = stack[-1]
        if cur.children:
            cur.tail = f"{cur.tail} {text}".strip()
        else:
            cur.text = f"{cur.text} {text}".strip()

    # PDF extraction often glues the first unit onto the enacting formula:
    # "... zarządza się, co następuje: § 1. Rozporządzenie określa ...".
    body = re.sub(r"(co następuje:)[ \t]*(§\s*1\.)", r"\1\n\2", body)
    for raw_line in body.splitlines():
        line = raw_line.rstrip().replace(" ", " ")
        if not line.strip():
            continue
        stripped = line.strip()

        heading = _HEADING.match(stripped)
        if started and heading and (am := _ANNEX.match(heading.group(2).strip())):
            number = am.group(1) or str(sum(u.kind == "annex" for u in root.children) + 1)
            label = f"Załącznik nr {number}" if am.group(1) else "Załączniki"
            annex = Unit("annex", number, label, heading=am.group(2).strip()[:200] or None)
            stack[1:] = []
            root.children.append(annex)
            pending_heading = None
            continue
        if annex is not None:
            annex.text = f"{annex.text}\n{stripped}" if annex.text else stripped
            continue

        if m := heading:
            text = m.group(2).strip()
            container = _container(text)
            if container:
                started = True
                push(container)
                pending_heading = container if not container.heading else None
            elif started:
                append_text(text)
            continue

        if m := _ARTICLE.match(stripped):
            started = True
            push(Unit("article", m.group(1), f"Art. {m.group(1)}."))
            _inline_paragraph(m.group(2), push, append_text)
            continue

        top = _TOP_PARAGRAPH.match(stripped)
        if top is None and not _inside_statute_article(stack):
            # Outside an "Art." a plain "§ N." is a regulation's basic unit; inside
            # one (codes: "Art. 92. § 1.") it is a paragraph, handled below.
            top = _PLAIN_TOP_PARAGRAPH.match(stripped)
        if top:
            started = True
            # Regulations use "§ N." as their basic unit, i.e. at article level.
            push(Unit("article", top.group(1), f"§ {top.group(1)}.", segment=f"par_{top.group(1)}"))
            _inline_paragraph(top.group(2) or "", push, append_text)
            continue

        if not started:
            if not stripped.startswith(("|", "*")) and not stripped.startswith("# "):
                preamble.append(stripped)
            continue

        if pending_heading is not None and not _PARAGRAPH.match(stripped) and not line.lstrip().startswith("- "):
            pending_heading.heading = f"{pending_heading.heading or ''} {stripped}".strip()
            continue

        if stripped.startswith(TAIL_MARK) and _inside_provision(stack):
            level, _, text = stripped.removeprefix(TAIL_MARK).partition(" ")
            owner = KIND_RANK["point" if level == "2" else "paragraph"]
            while stack[-1].rank > owner:
                stack.pop()
            append_text(text)
            continue

        if (m := _LIST_ITEM.match(line)) and _inside_provision(stack):
            indent, label, text = len(m.group(1)), (m.group(2) or "").strip(), m.group(3).strip()
            if pm := _POINT_LABEL.match(label):
                unit = Unit("point", pm.group(1), label, text=text)
            elif lm := _LETTER_LABEL.match(label):
                unit = Unit("letter", lm.group(1), label, text=text)
            elif not label and indent >= 8:
                unit = Unit("indent", None, "–", text=text.lstrip("–- ").strip())
            else:
                append_text(f"{label} {text}".strip())
                continue
            push(unit)
            continue

        if (m := _PARAGRAPH.match(stripped)) and _inside_provision(stack):
            number, text = m.group(1), (m.group(2) or "").strip()
            if not text and _DANGLING_REF.search(_last_text(stack)):
                append_text(f"{number}.")  # "... art. 33 ust." + "1." is one sentence
                continue
            label = f"§ {number}." if stripped.startswith("§") else f"{number}."
            push(Unit("paragraph", number, label, text=text))
            continue

        append_text(stripped)

    root.text = " ".join(preamble)
    assign_addresses(root)
    return root


def _container(text: str) -> Unit | None:
    if m := _NAMED_PART.match(text):
        return Unit("part", m.group(1).lower(), f"Część {m.group(1).lower()}", heading=m.group(2) or None)
    for pattern, kind in _CONTAINERS:
        if m := pattern.match(text):
            label = text[: m.start(2)].strip() if m.group(2) else text.strip()
            return Unit(kind, m.group(1), label, heading=m.group(2).strip() or None)
    return None


def _inside_provision(stack: list[Unit]) -> bool:
    return any(u.kind == "article" for u in stack)


def _inside_statute_article(stack: list[Unit]) -> bool:
    return any(u.kind == "article" and u.label.startswith("Art.") for u in stack)


def _last_text(stack: list[Unit]) -> str:
    cur = stack[-1]
    return cur.tail or cur.text


def _inline_paragraph(rest: str, push, append_text) -> None:
    """Handle text on the same line as the article header ("Art. 5. 1. Text")."""
    rest = rest.strip()
    if not rest:
        return
    if (m := _PARAGRAPH.match(rest)) and m.group(2):
        label = f"§ {m.group(1)}." if rest.startswith("§") else f"{m.group(1)}."
        push(Unit("paragraph", m.group(1), label, text=m.group(2).strip()))
    else:
        append_text(rest)
