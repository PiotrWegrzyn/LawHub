"""Turns a guide and a person's answers into the steps they should take."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from guides import facts as fact_rules
from guides.content import Guide, Note, Question, Step
from guides.law import Basis, resolve

FIRST_YEAR = 1900


@dataclass
class NoteItem:
    note: Note
    basis: list[Basis]


@dataclass
class StepItem:
    step: Step
    done: bool
    due: date | None
    basis: list[Basis]
    notes: list[NoteItem]

    @property
    def all_basis(self) -> list[Basis]:
        seen = {b.ref: b for b in [*self.basis, *(b for n in self.notes for b in n.basis)]}
        return list(seen.values())

    @property
    def law_summary(self) -> str:
        """The first citation and how many more there are, in correct Polish."""
        basis = self.all_basis
        if not basis:
            return ""
        more = len(basis) - 1
        if more == 0:
            return basis[0].citation
        if more == 1:
            others = "1 inny przepis"
        elif more % 10 in (2, 3, 4) and more % 100 not in (12, 13, 14):
            others = f"{more} inne przepisy"
        else:
            others = f"{more} innych przepisów"
        return f"{basis[0].citation} i {others}"

    @property
    def law_changed(self) -> bool:
        """The wording this step was written from is no longer the law."""
        return any(b.changed or b.missing for b in self.all_basis)

    @property
    def upcoming(self) -> list[Basis]:
        return [b for b in self.all_basis if b.upcoming]

    @property
    def overdue(self) -> bool:
        starts = self.step.deadline is not None and self.step.deadline.starts
        return self.due is not None and not starts and not self.done and self.due < date.today()

    @property
    def days_left(self) -> int | None:
        return (self.due - date.today()).days if self.due else None


def build_steps(guide: Guide, profile: dict, answers: dict, done: list[str]) -> list[StepItem]:
    facts = fact_rules.build(profile, answers, date.today())
    event_day = fact_rules.event_date(answers)
    steps = [s for s in guide.steps if fact_rules.matches(s.when, facts)]
    notes = {s.id: [n for n in s.notes if fact_rules.matches(n.when, facts)] for s in steps}
    basis = resolve(list(dict.fromkeys(r for s in steps for r in [*s.law, *(r for n in notes[s.id] for r in n.law)])))
    return [
        StepItem(
            step=s,
            done=s.id in done,
            due=fact_rules.deadline_date(s.deadline, event_day),
            basis=[basis[r] for r in s.law],
            notes=[NoteItem(n, [basis[r] for r in n.law]) for n in notes[s.id]],
        )
        for s in steps
    ]


def progress(steps: list[StepItem]) -> dict:
    todo = [s for s in steps if s.step.todo]
    dated = [s for s in todo if s.due and not s.done and not (s.step.deadline and s.step.deadline.starts)]
    return {
        "finished": sum(s.done for s in todo),
        "total": len(todo),
        "next_due": min(dated, key=lambda s: s.due, default=None),
        "law_changed": any(s.law_changed for s in steps),
    }


def read_answer(question: Question, data) -> tuple[object, str]:
    """(value, error) from a submitted form; value None means "skipped"."""
    if "skip" in data:
        return (None, "") if question.optional else (None, "Wybierz jedną z odpowiedzi.")
    if question.kind == "choice":
        value = data.get("value", "")
        return (value, "") if value in {o.value for o in question.options} else (None, "Wybierz jedną z odpowiedzi.")
    if question.kind == "multi":
        allowed = [o.value for o in question.options]
        values = [v for v in allowed if v in data.getlist("value")]
        return (values, "") if values else (None, "Zaznacz co najmniej jedną odpowiedź.")
    if question.kind == "text":
        value = data.get("value", "").strip()[:100]
        return (value, "") if value else (None, "Wpisz odpowiedź albo pomiń to pytanie.")
    if question.kind == "date":
        try:
            return date.fromisoformat(data.get("value", "")).isoformat(), ""
        except ValueError:
            return None, "Podaj datę."
    try:
        years = [int(v) for v in data.getlist("value")]
    except ValueError:
        years = []
    if not years or not all(FIRST_YEAR <= y <= date.today().year for y in years):
        return None, f"Podaj rok czterema cyframi, nie późniejszy niż {date.today().year}."
    return (years[0] if question.kind == "year" else sorted(years)), ""


def describe(question: Question, value) -> str:
    """An answer as a person would say it: "Od osoby prywatnej", "2017, 2020"."""
    if value in (None, "", []):
        return ""
    if question.options:
        labels = {o.value: o.label for o in question.options}
        chosen = value if isinstance(value, list) else [value]
        return ", ".join(labels.get(str(v), str(v)) for v in chosen)
    if question.kind == "date":
        return date.fromisoformat(value).strftime("%d.%m.%Y")
    return ", ".join(map(str, value)) if isinstance(value, list) else str(value)


def describe_answers(guide: Guide, profile: dict, answers: dict) -> list[dict]:
    result = []
    for question in fact_rules.applicable_questions(guide, profile, answers, date.today()):
        known = profile if question.in_profile else answers
        result.append({"question": question, "answer": describe(question, known.get(question.key))})
    return result
