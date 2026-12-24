"""Guides for life events ("I'm buying a car"), written as YAML.

`profile.yaml` holds the questions about the person, `events/*.yaml` one guide
each, `acts.yaml` the short names of the acts they cite, `checked.yaml` the
wording of every cited provision as it was when the guide was last checked.

A guide asks its questions one at a time and turns the answers into steps.
`when` decides whether a question, step or note applies:

    when: {seller: private}                 the answer is "private"
    when: {fuel: [combustion, hybrid]}      any of these
    when: {children_count: {min: 2}}        a number in a range (min, max)
    when: {not: {marital: married}}         the opposite
    when: {any: [{...}, {...}]}             at least one of these

Several keys must all hold. An unanswered question matches nothing.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from functools import lru_cache
from pathlib import Path

import yaml

CONTENT = Path(__file__).parent
QUESTION_KINDS = {"choice", "multi", "year", "years", "date", "text"}
# Computed from the profile in `guides.facts`, on top of the answers themselves.
DERIVED_FACTS = {"age", "youngest_child", "oldest_child", "children_minor", "event_passed"}


class ContentError(ValueError):
    """A mistake in the YAML; the message says where."""


@dataclass(frozen=True)
class LawRef:
    act: str  # "DU/2000/959"
    address: str  # "art_10/par_1"

    def __str__(self) -> str:
        return f"{self.act} {self.address}"


@dataclass(frozen=True)
class Option:
    value: str
    label: str
    hint: str = ""


@dataclass(frozen=True)
class Question:
    key: str
    ask: str
    kind: str = "choice"
    hint: str = ""
    options: tuple[Option, ...] = ()
    when: dict | None = None
    short: str = ""  # name on the "about me" page and in the summary of answers
    count: str = ""  # for "years": the question that says how many
    optional: str = ""  # label of the button that leaves the question unanswered
    in_profile: bool = False


@dataclass(frozen=True)
class Deadline:
    label: str  # "14 dni od podpisania umowy"
    days: int = 0
    months: int = 0
    before: bool = False  # counted back from the event ("a month before the wedding")
    starts: bool = False  # the earliest day, not the last one; benefits begin on the 1st of a month


@dataclass(frozen=True)
class Note:
    text: str
    when: dict | None = None
    law: tuple[LawRef, ...] = ()
    link: str = ""


@dataclass(frozen=True)
class Step:
    id: str
    title: str
    text: str
    phase: str
    when: dict | None = None
    where: str = ""
    cost: str = ""
    deadline: Deadline | None = None
    law: tuple[LawRef, ...] = ()
    notes: tuple[Note, ...] = ()
    todo: bool = True  # False: worth knowing, but nothing to tick off
    link: str = ""  # where to do it, inside LawHub


@dataclass(frozen=True)
class Guide:
    slug: str
    title: str
    lead: str
    icon: str
    intro: str
    questions: tuple[Question, ...]
    phases: tuple[str, ...]
    steps: tuple[Step, ...]
    calm: bool = False  # bereavement: no progress bar or cheerful wording

    def question(self, key: str) -> Question | None:
        return next((q for q in self.questions if q.key == key), None)

    def law_refs(self) -> list[LawRef]:
        refs = [r for s in self.steps for r in [*s.law, *(r for n in s.notes for r in n.law)]]
        return list(dict.fromkeys(refs))


@dataclass(frozen=True)
class Content:
    profile: tuple[Question, ...]
    guides: tuple[Guide, ...]
    act_names: dict[str, str] = field(default_factory=dict)

    def guide(self, slug: str) -> Guide | None:
        return next((g for g in self.guides if g.slug == slug), None)

    def law_refs(self) -> list[LawRef]:
        return list(dict.fromkeys(ref for guide in self.guides for ref in guide.law_refs()))


@lru_cache(maxsize=1)
def load() -> Content:
    act_names = _read("acts.yaml")
    profile = tuple(_question(key, q, in_profile=True) for key, q in _read("profile.yaml").items())
    known = {q.key: q for q in profile}
    for question in profile:
        _check_when(question.when, known, f"profile.yaml: {question.key}")
    ordered = sorted(_guide(path, known, act_names) for path in (CONTENT / "events").glob("*.yaml"))
    return Content(profile, tuple(guide for _, _, guide in ordered), act_names)


def _read(name: str) -> dict:
    return yaml.safe_load((CONTENT / name).read_text(encoding="utf-8"))


def _guide(path: Path, profile: dict[str, Question], act_names: dict[str, str]) -> tuple[int, str, Guide]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    where = path.name
    questions = []
    for item in data["questions"]:
        if key := item.get("profile"):
            if key not in profile:
                raise ContentError(f"{where}: unknown profile question {key!r}")
            questions.append(_override(profile[key], item))
        else:
            questions.append(_question(item["key"], item))
    known = {**profile, **{q.key: q for q in questions}}

    steps = []
    for phase in data["phases"]:
        for raw in phase["steps"]:
            steps.append(_step(raw, phase["title"], f"{where}: {raw.get('id')}", act_names))
    ids = [s.id for s in steps]
    if duplicates := {i for i in ids if ids.count(i) > 1}:
        raise ContentError(f"{where}: duplicate step ids {sorted(duplicates)}")
    for question in questions:
        _check_when(question.when, known, f"{where}: {question.key}")
    for step in steps:
        _check_when(step.when, known, f"{where}: {step.id}")
        for note in step.notes:
            _check_when(note.when, known, f"{where}: {step.id} (note)")

    guide = Guide(
        slug=data["slug"], title=data["title"], lead=data["lead"], icon=data["icon"], intro=data["intro"],
        questions=tuple(questions), phases=tuple(p["title"] for p in data["phases"]), steps=tuple(steps),
        calm=data.get("calm", False),
    )  # fmt: skip
    return data["order"], guide.slug, guide


def _question(key: str, data: dict, in_profile: bool = False) -> Question:
    kind = data.get("kind", "choice")
    if kind not in QUESTION_KINDS:
        raise ContentError(f"{key}: unknown kind {kind!r}")
    options = tuple(
        Option(str(value), o["label"], o.get("hint", "")) if isinstance(o, dict) else Option(str(value), o)
        for value, o in data.get("options", {}).items()
    )
    if kind in ("choice", "multi") and not options:
        raise ContentError(f"{key}: a {kind} question needs options")
    return Question(
        key=key, ask=data["ask"], kind=kind, hint=data.get("hint", ""), options=options, when=data.get("when"),
        short=data.get("short", data["ask"]), count=data.get("count", ""),
        optional=data.get("optional", "Pomiń" if in_profile else ""), in_profile=in_profile,
    )  # fmt: skip


def _override(question: Question, data: dict) -> Question:
    """A guide may word a profile question its own way ("not counting the newborn")."""
    return replace(question, **{k: data[k] for k in ("ask", "hint", "when", "optional") if k in data})


def _step(data: dict, phase: str, where: str, act_names: dict[str, str]) -> Step:
    deadline = Deadline(**data["deadline"]) if "deadline" in data else None
    notes = tuple(
        Note(n["text"].strip(), n.get("when"), _refs(n.get("law", []), where, act_names), n.get("link", ""))
        for n in data.get("notes", [])
    )
    return Step(
        id=data["id"], title=data["title"], text=data["text"].strip(), phase=phase, when=data.get("when"),
        where=data.get("where", ""), cost=data.get("cost", ""), deadline=deadline,
        law=_refs(data.get("law", []), where, act_names), notes=notes, todo=data.get("todo", True),
        link=data.get("link", ""),
    )  # fmt: skip


def _refs(items: list[str], where: str, act_names: dict[str, str]) -> tuple[LawRef, ...]:
    refs = []
    for item in items:
        if not (m := re.fullmatch(r"(DU/\d{4}/\d+) (\S+)", item)):
            raise ContentError(f"{where}: write a provision as 'DU/2000/959 art_10/par_1', not {item!r}")
        if m[1] not in act_names:
            raise ContentError(f"{where}: {m[1]} has no short name in acts.yaml")
        refs.append(LawRef(m[1], m[2]))
    return tuple(refs)


def _check_when(when: dict | None, known: dict[str, Question], where: str) -> None:
    for key, expected in (when or {}).items():
        if key == "not":
            _check_when(expected, known, where)
        elif key == "any":
            for branch in expected:
                _check_when(branch, known, where)
        elif key in DERIVED_FACTS:
            continue
        elif key not in known:
            raise ContentError(f"{where}: `when` uses an unknown question {key!r}")
        elif known[key].options and not isinstance(expected, dict):
            allowed = {o.value for o in known[key].options}
            values = {str(v) for v in (expected if isinstance(expected, list) else [expected])}
            if unknown := values - allowed:
                raise ContentError(f"{where}: {key} can't be {sorted(unknown)}, only {sorted(allowed)}")
