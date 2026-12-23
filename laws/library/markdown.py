"""Markdown dialect of the library's article files.

An article file is the article's heading followed by one provision per line,
so a git diff of a law change is a diff of provisions:

    # Art. 81.

    **1.** Właściciel pojazdu ... jest obowiązany przedstawiać go do badania technicznego.

    **4.** Badaniu, o którym mowa w ust. 3, nie podlega:

    - **1)** nowy pojazd, dla którego wydano:
      - **a)** świadectwo zgodności WE ...
        - – tiret

Text before the first sub-unit is the article's own text; plain text after
the sub-units is wrap-up text ("tail"). Text is escaped so that GitHub shows it
verbatim and `parse_article` gets it back unchanged.
"""

from __future__ import annotations

import json
import re

from laws.domain.units import Unit

_ESCAPE = re.compile(r"([\\`*_\[\]<>])")
_UNESCAPE = re.compile(r"\\([\\`*_\[\]<>#+|.)-])")
_META = re.compile(r"^<!-- lawhub (\{.*\}) -->$")

_PARAGRAPH_LINE = re.compile(r"^\*\*(.+?)\*\*(?: (.*))?$")
_ITEM_LINE = re.compile(r"^( *)- \*\*(.+?)\*\*(?: (.*))?$")
_TIRET_LINE = re.compile(r"^( *)- – ?(.*)$")
_POINT_LABEL = re.compile(r"^(\d+[a-z]*[⁰¹²³⁴⁵⁶⁷⁸⁹]*)\)$")
_LETTER_LABEL = re.compile(r"^([a-z]{1,3})\)$")
_LABEL_NUMBER = re.compile(r"(\d+[a-z]*[⁰¹²³⁴⁵⁶⁷⁸⁹]*)")


def escape(text: str, line_start: bool = True) -> str:
    """Escape Markdown syntax. `line_start=False` for text that follows a label
    on the same line, where list and heading markers can't trigger."""
    text = _ESCAPE.sub(r"\\\1", text)
    if not line_start:
        return text
    # Characters that would start a heading, list, quote or table at line start.
    text = re.sub(r"^(\s*)([#+|-])", r"\1\\\2", text)
    return re.sub(r"^(\s*\d+)([.)])", r"\1\\\2", text)


def unescape(text: str) -> str:
    return _UNESCAPE.sub(r"\1", text)


def meta_comment(data: dict) -> str:
    """Invisible on GitHub; lets the reader restore a container exactly."""
    return f"<!-- lawhub {json.dumps(data, ensure_ascii=False)} -->"


def read_meta(text: str) -> dict:
    first = text.split("\n", 1)[0]
    m = _META.match(first)
    return json.loads(m.group(1)) if m else {}


def render_article(article: Unit) -> str:
    lines = [f"# {escape(article.label, False)}"]
    if article.text:
        lines += ["", escape(article.text)]
    lines += _render_children(article.children, list_depth=0)
    if article.tail:
        lines += ["", escape(article.tail)]
    return "\n".join(lines) + "\n"


def _render_children(children: list[Unit], list_depth: int) -> list[str]:
    lines: list[str] = []
    for child in children:
        if child.kind == "paragraph":
            lines += ["", f"**{escape(child.label, False)}** {escape(child.text, False)}".rstrip()]
            lines += _render_children(child.children, list_depth=0)
            if child.tail:
                lines += ["", escape(child.tail)]
            continue
        if list_depth == 0 and not (lines and (lines[-1] == "" or lines[-1].lstrip().startswith("- "))):
            lines.append("")  # a list needs a blank line before it
        indent = "  " * list_depth
        if child.kind == "indent":
            lines.append(f"{indent}- – {escape(child.text, False)}".rstrip())
        else:
            lines.append(f"{indent}- **{escape(child.label, False)}** {escape(child.text, False)}".rstrip())
        lines += _render_children(child.children, list_depth + 1)
        if child.tail:
            lines += ["", f"{indent}  {escape(child.tail)}"]
    return lines


def parse_article(text: str) -> Unit:
    lines = text.splitlines()
    label = unescape(lines[0].removeprefix("# ").strip())
    number = _number(label)
    article = Unit("article", number, label, segment=f"par_{number}" if label.startswith("§") else None)
    paragraph: Unit | None = None
    open_items: list[Unit] = []  # current list item at each nesting depth

    for line in lines[1:]:
        if not line.strip():
            continue
        if not line.startswith(" ") and (m := _PARAGRAPH_LINE.match(line)):
            label = unescape(m.group(1))
            paragraph = Unit("paragraph", _number(label), label, text=unescape(m.group(2) or ""))
            article.children.append(paragraph)
            open_items = []
            continue
        if (m := _ITEM_LINE.match(line)) or (m := _TIRET_LINE.match(line)):
            depth = len(m.group(1)) // 2
            owner = open_items[depth - 1] if depth else (paragraph or article)
            if m.re is _TIRET_LINE:
                item = Unit("indent", None, "–", text=unescape(m.group(2)))
            else:
                label = unescape(m.group(2))
                kind = "letter" if _LETTER_LABEL.match(label) else "point"
                item = Unit(kind, label.rstrip(")"), label, text=unescape(m.group(3) or ""))
            owner.children.append(item)
            open_items[depth:] = [item]
            continue
        # Plain text: the article's own text before any sub-unit, else a tail.
        plain = unescape(line.strip())
        if not article.children:
            article.text = f"{article.text} {plain}".strip()
        elif line.startswith(" ") and open_items:
            depth = (len(line) - len(line.lstrip(" "))) // 2 - 1
            open_items[min(depth, len(open_items) - 1)].tail = plain
        elif paragraph is not None and paragraph.children:
            paragraph.tail = plain
        else:
            article.tail = plain
    return article


def _number(label: str) -> str | None:
    m = _LABEL_NUMBER.search(label)
    return m.group(1) if m else None
