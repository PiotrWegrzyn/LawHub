"""Parse the Sejm's texts of acts into Unit trees.

Two official formats are read:

* the unified text (type "U"), a PDF the Sejm Chancellery keeps current with
  every amendment. Its layout is strictly regular, so structure comes from
  positions and font sizes, not from guessing: points start at the left margin,
  paragraphs and letters one step in, tirets two steps in, notes about future
  changes sit in a right-hand column, footnotes and page furniture use smaller
  type. The PDF is read through poppler's `pdftohtml -xml`.
* the HTML of an announced or consolidated text, which marks every unit.

The PDF is first turned into the Markdown dialect of `nalegalu.parse_body`, so
both sources share one structural parser and one treatment of the
"[replaced]" / "<future>" markers.
"""

from __future__ import annotations

import html
import re
import subprocess
import tempfile
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date

from bs4 import BeautifulSoup, Tag

from laws.domain.units import Unit, assign_addresses
from laws.sources.nalegalu import NUM, TAIL_MARK

_PAGE = re.compile(r"(?=<page )")
_PAGE_SIZE = re.compile(r'height="(\d+)" width="(\d+)"')
_FONT = re.compile(r'<fontspec id="(\d+)" size="(-?\d+)" family="([^"]*)"')
_TEXT = re.compile(
    r'<text top="(-?\d+)" left="(-?\d+)" width="(-?\d+)" height="(-?\d+)" font="(\d+)">(.*?)</text>', re.S
)
_SUPERSCRIPT = str.maketrans("0123456789", "⁰¹²³⁴⁵⁶⁷⁸⁹")
_SUBSCRIPT = str.maketrans("0123456789", "₀₁₂₃₄₅₆₇₈₉")

BODY_SIZE = 17  # body type is 18; footnotes, notes and page furniture are 15 or less
MARGIN_COLUMN = 725  # notes about future changes start here (page width 892)

_CONTAINER = re.compile(r"^[<\[]?\s*(?:DZIAŁ|Dział|ROZDZIAŁ|Rozdział|ODDZIAŁ|Oddział|TYTUŁ|Tytuł|KSIĘGA|Księga|CZĘŚĆ|Część)\b")
_ARTICLE = re.compile(rf"^([<\[]?)\s*Art\.\s*({NUM})\.\s*(.*)$")
_PARAGRAPH = re.compile(rf"^([<\[]?)\s*(§\s*)?({NUM})\.(?:\s+(.*)|$)")
_RANGE = re.compile(r"^(§\s*)?(\d+)[a-z]*[–-](\d+)[a-z]*\.\s*(\((?:uchylon|pominięt|skreślon).*)$")
_POINT = re.compile(rf"^([<\[]?)\s*({NUM})\)\s*(.*)$")
_LETTER = re.compile(r"^([<\[]?)\s*([a-z]{1,3})\)\s+(.*)$")


@dataclass
class UpcomingChange:
    """An adopted amendment that is not in force yet, as noted in the margin."""

    article: str  # "72", "182¹a"
    note: str  # "Dodany ust. 3b w art. 72"
    in_force_from: str | None  # ISO date
    amended_by: str | None  # ELI of the amending act


@dataclass
class UnifiedText:
    body: str  # Markdown dialect with "[...]" / "<...>" markers
    printed_on: str | None  # date in the page footer: the text is current as of this day
    upcoming: list[UpcomingChange]


@dataclass
class _Chunk:
    top: int
    left: int
    width: int
    size: int
    bold: bool
    text: str


@dataclass
class _Line:
    top: int
    left: int
    bold: bool
    text: str


def read_unified_pdf(pdf: bytes) -> UnifiedText:
    """Read a unified text; needs poppler's `pdftohtml`."""
    with tempfile.NamedTemporaryFile(suffix=".pdf") as file:  # pdftohtml can't read stdin
        file.write(pdf)
        file.flush()
        xml = subprocess.run(
            ["pdftohtml", "-xml", "-i", "-stdout", file.name], capture_output=True, check=True
        ).stdout.decode("utf-8", "replace")
    return read_unified_xml(xml)


def read_unified_xml(xml: str) -> UnifiedText:
    pages = list(_pages(xml))
    lines = [line for chunks in pages for line in _body_lines(chunks)]
    footer = Counter(
        c.text.strip() for chunks in pages for c in chunks if re.fullmatch(r"\s*\d{4}-\d{2}-\d{2}\s*", c.text)
    )
    return UnifiedText(
        body=_to_markdown(lines),
        printed_on=footer.most_common(1)[0][0] if footer else None,
        upcoming=_upcoming_changes([note for chunks in pages for note in _margin_notes(chunks)]),
    )


def _pages(xml: str):
    fonts: dict[str, tuple[int, str]] = {}
    for page in _PAGE.split(xml)[1:]:
        for font in _FONT.finditer(page):
            fonts[font[1]] = (int(font[2]), font[3])
        height, width = map(int, _PAGE_SIZE.search(page).groups())
        if width > height:
            continue  # landscape pages hold annex tables
        yield [
            _Chunk(
                int(m[1]), int(m[2]), int(m[3]), fonts[m[5]][0],
                "Bold" in fonts[m[5]][1] or "<b>" in m[6], html.unescape(re.sub(r"<[^>]+>", "", m[6])),
            )
            for m in _TEXT.finditer(page)
        ]


def _body_lines(chunks: list[_Chunk]) -> list[_Line]:
    body = [c for c in chunks if c.size >= BODY_SIZE and c.left < MARGIN_COLUMN and c.text.strip()]
    rows: dict[int, list[_Chunk]] = defaultdict(list)
    for c in body:
        rows[next((top for top in rows if abs(top - c.top) <= 5), c.top)].append(c)
    # Small numbers beside body text: raised ones are superscripts, printed "1" or
    # "[1a]" ("Art. 182¹a"), lowered ones subscripts ("CO₂"). "1)" is a footnote
    # mark and is dropped.
    for c in chunks:
        mark = re.fullmatch(r"\s*\[?(\d{1,2}[a-z]{0,2})\]?(\s*)", c.text)
        if c.size < 14 and c.left < MARGIN_COLUMN and mark:
            row = next((top for top in rows if -4 <= c.top - top <= 9), None)
            if row is not None:
                digits = mark[1].translate(_SUPERSCRIPT if c.top - row < 4 else _SUBSCRIPT)
                rows[row].append(_Chunk(c.top, c.left, c.width, c.size, False, digits + mark[2]))
    lines = []
    for top in sorted(rows):
        parts = sorted(rows[top], key=lambda c: c.left)
        text, end = "", None
        for c in parts:
            raised = c.size < 14
            if raised:
                text = text.rstrip()
            elif end is not None and c.left - end > 3 and not text.endswith(" "):
                text += " "
            text += c.text
            end = c.left + c.width
        lines.append(_Line(top, parts[0].left, any(c.bold for c in parts[:2]), re.sub(r"\s+", " ", text).strip()))
    return lines


def _to_markdown(lines: list[_Line]) -> str:
    margin = Counter(line.left for line in lines).most_common(2)
    base = min(left for left, _ in margin)
    out: list[str] = []
    started = heading_open = False
    last_paragraph = 0

    def extend(text: str) -> None:
        # "opiekuńczo-" / "art. 135–" at the end of a line continue without a space.
        out[-1] += text if re.search(r"\w[-–]$", out[-1]) else f" {text}"

    for line in lines:
        text, step = line.text, line.left - base
        if _CONTAINER.match(text) and step > 100:
            out.append(f"#### {text}")
            started = heading_open = True
            continue
        if started and step > 100 and line.bold and re.match(r"Załączniki?\b", text):
            out.append(f"## {text}")
            heading_open = False
            continue
        if (m := _ARTICLE.match(text)) and line.bold and step < 100:
            started, heading_open, last_paragraph = True, False, 0
            # Inside a marker the label stays plain: the marker's resolver formats it.
            out.append(f"{m[1]}Art. {m[2]}. {m[3]}" if m[1] else f"**Art. {m[2]}.** {m[3]}")
            if inner := _PARAGRAPH.match(m[3]):
                last_paragraph = _leading_int(inner[3])
            continue
        if heading_open and step > 60 and line.bold:
            extend(text)
            continue
        if not started:
            continue
        if step >= 20 and (m := _RANGE.match(text)):  # "3–5. (uchylone)"
            sign = "§ " if m[1] else ""
            out += [f"{sign}{n}. {m[4]}" for n in range(int(m[2]), int(m[3]) + 1)]
            last_paragraph = int(m[3])
            continue
        if 20 <= step < 100 and (m := _PARAGRAPH.match(text)):
            number = _leading_int(m[3])
            # A wrapped line can start with a number too ("14. roku życia"): real
            # paragraphs continue the article's numbering, or skip a repealed
            # number at the start of a new sentence.
            follows = last_paragraph <= number <= last_paragraph + 1
            skips = number > last_paragraph and re.search(r"[.;)”>\]]$", out[-1]) and re.match(r"[A-ZĄĆĘŁŃÓŚŹŻ(„]", m[4] or "")
            if m[2] or follows or skips:
                out.append(f"{m[1]}{'§ ' if m[2] else ''}{m[3]}. {m[4] or ''}")
                last_paragraph = number
                heading_open = False
                continue
        if step < 20 and (m := _POINT.match(text)):
            out.append(f"{m[1]}{m[2]}) {m[3]}" if m[1] else f"- **{m[2]})** {m[3]}")
            continue
        if 20 <= step < 60 and (m := _LETTER.match(text)):
            out.append(f"{m[1]}{m[2]}) {m[3]}" if m[1] else f"    - **{m[2]})** {m[3]}")
            continue
        if text.startswith("– "):
            if step >= 60:
                out.append(f"        - {text[2:]}")
                continue
            if out[-1].lstrip().startswith("- "):
                # Wrap-up text after a list belongs to the unit that owns the list.
                out.append(f"{TAIL_MARK}{1 if step < 20 else 2} {text}")
                continue
        if out and not (heading_open and out[-1].startswith("#")):
            extend(text)
    return "\n".join(out)


def _leading_int(number: str) -> int:
    return int(re.match(r"\d+", number)[0])


def _margin_notes(chunks: list[_Chunk]) -> list[str]:
    notes = sorted((c for c in chunks if c.left >= MARGIN_COLUMN and c.text.strip()), key=lambda c: (c.top, c.left))
    blocks: list[str] = []
    last_top = None
    for c in notes:
        if last_top is None or c.top - last_top > 40:
            blocks.append("")
        blocks[-1] = f"{blocks[-1]} {c.text.strip()}"
        last_top = c.top
    return [re.sub(r"\s+", " ", b).strip() for b in blocks]


def _upcoming_changes(notes: list[str]) -> list[UpcomingChange]:
    changes = []
    for note in notes:
        if "życie" not in note or re.search(r"wszed\w+ w życie|weszł\w+ w życie", note):
            continue
        article = re.search(rf"art\.\s*({NUM})", note)
        day = re.search(r"(\d{1,2})\.(\d{2})\.(\d{4})", note)
        source = re.search(r"Dz\.\s*U\.\s*z\s*(\d{4})\s*r\.\s*poz\.\s*(\d+)", note)
        if article:
            changes.append(
                UpcomingChange(
                    article=article[1],
                    note=re.split(r"\s+wejd", note)[0].strip(),
                    in_force_from=date(int(day[3]), int(day[2]), int(day[1])).isoformat() if day else None,
                    amended_by=f"DU/{source[1]}/{source[2]}" if source else None,
                )
            )
    return changes


# --- HTML ---------------------------------------------------------------------

_HTML_KINDS = {
    "unit_arti": "article", "unit_para": "paragraph", "unit_pass": "paragraph",
    "unit_pint": "point", "unit_lett": "letter", "unit_tire": "indent",
}  # fmt: skip


def read_html(text: str, consolidated: bool = False) -> Unit:
    """Parse an act's HTML (provisions only, no chapter headings).

    A consolidated text is an annex to the announcement that publishes it, so
    the act itself is the document's second part.
    """
    soup = BeautifulSoup(text, "html.parser")
    soup = soup.find(id="_002" if consolidated else "_001") or soup
    for noise in soup.select(".gloss-section, a.gloss-link, button, .xHidden"):
        noise.decompose()
    for sup in soup.find_all("sup"):
        sup.replace_with(sup.get_text().strip().translate(_SUPERSCRIPT))
    root = Unit("act")
    top = [u for u in soup.select("div.unit") if _html_kind(u) and "pro-cite-text" not in u["class"]]
    for unit in top:
        if not any(_html_kind(parent) for parent in unit.find_parents("div", class_="unit")):
            root.children.append(_html_unit(unit, top_level=True))
    assign_addresses(root)
    return root


def has_annexes(text: str, consolidated: bool = False) -> bool:
    """Whether the document has parts after the act itself, which `read_html` leaves out."""
    return f'id="_{3 if consolidated else 2:03d}"' in text


def _html_kind(tag: Tag) -> str | None:
    return next((_HTML_KINDS[c] for c in tag.get("class", []) if c in _HTML_KINDS), None)


def _html_unit(tag: Tag, top_level: bool = False) -> Unit:
    kind = _html_kind(tag)
    label = _clean(tag.find("h3").get_text(" ")) if tag.find("h3") else ""
    number = (re.search(NUM, label) or re.search(r"[a-z]{1,3}(?=\))", label) or [None])[0]
    segment = None
    if top_level and kind == "paragraph":  # a regulation's "§ 5." is its basic unit
        kind, segment = "article", f"par_{number}"
    unit = Unit(kind, number, label, segment=segment)
    inner = tag.find("div", class_="unit-inner", recursive=False) or tag
    for child in inner.children:
        if not isinstance(child, Tag) or child.name == "h3":
            continue
        if _html_kind(child):
            unit.children.append(_html_unit(child))
        elif words := _clean(child.get_text(" ")):
            if unit.children:
                unit.tail = f"{unit.tail} {words}".strip()
            else:
                unit.text = f"{unit.text} {words}".strip()
    return unit


def _clean(text: str) -> str:
    return re.sub(r"\s+([,;:.)])", r"\1", re.sub(r"\s+", " ", text)).strip()
