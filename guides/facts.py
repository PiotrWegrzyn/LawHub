"""What we know about a person and their situation, and what follows from it."""

from __future__ import annotations

import calendar
from collections.abc import Iterable
from datetime import date, timedelta

from guides.content import Deadline, Guide, Question


def build(profile: dict, answers: dict, today: date) -> dict:
    """Profile facts and a guide's answers in one dict, plus the derived ones.

    A checklist's answers include the profile as it was when the list was made,
    and that copy wins: adding the newborn to the profile later must not turn
    "a second child" into "a third" on the list about its birth.

    We only store years of birth, so ages are the age reached this year.
    """
    facts = {k: v for k, v in {**profile, **answers}.items() if v not in (None, "", [])}
    if "birth_year" in facts:
        facts["age"] = today.year - int(facts["birth_year"])
    if "city" in facts:
        facts["city"] = facts["city"].strip().casefold()
    if "children_count" in facts:
        facts["children_count"] = int(facts["children_count"])
    if facts.get("children_count") != 0 and (years := facts.get("children_years")):
        ages = sorted(today.year - int(y) for y in years)
        facts["youngest_child"], facts["oldest_child"] = ages[0], ages[-1]
        facts["children_minor"] = sum(age <= 18 for age in ages)
    if event_day := event_date(answers):
        facts["event_passed"] = event_day <= today
    return facts


def matches(when: dict | None, facts: dict) -> bool:
    """Whether a `when` condition holds (see `guides.content`)."""
    for key, expected in (when or {}).items():
        if key == "not":
            ok = not matches(expected, facts)
        elif key == "any":
            ok = any(matches(branch, facts) for branch in expected)
        else:
            ok = _matches_value(expected, facts.get(key))
        if not ok:
            return False
    return True


def _matches_value(expected, actual) -> bool:
    if actual is None:
        return False
    if isinstance(expected, dict):
        return expected.get("min", float("-inf")) <= int(actual) <= expected.get("max", float("inf"))
    wanted = {str(v) for v in (expected if isinstance(expected, list) else [expected])}
    given = {str(v) for v in (actual if isinstance(actual, list) else [actual])}
    return bool(wanted & given)


def condition_keys(when: dict | None) -> set[str]:
    """The questions a `when` condition looks at."""
    keys = set()
    for key, expected in (when or {}).items():
        if key == "not":
            keys |= condition_keys(expected)
        elif key == "any":
            keys = keys.union(*map(condition_keys, expected))
        else:
            keys.add(key)
    return keys


def remember(known: dict, question: Question, value, questions: Iterable[Question], today: date) -> None:
    """Store an answer (None: forget it) and drop the ones it makes pointless: no spouse, no spouse's job."""
    if value is None:
        known.pop(question.key, None)
    else:
        known[question.key] = value
    # Fewer or more children than before: their years have to be given again.
    if question.key == "children_count" and len(known.get("children_years", [])) != int(value or 0):
        known.pop("children_years", None)
    for other in questions:
        if other.key in known and not matches(other.when, build(known, {}, today)):
            del known[other.key]


def answer_to(question: Question, profile: dict, answers: dict):
    """What we know already: from this checklist, or else from the profile."""
    return answers.get(question.key, profile.get(question.key) if question.in_profile else None)


def applicable_questions(guide: Guide, profile: dict, answers: dict, today: date) -> list[Question]:
    facts = build(profile, answers, today)
    return [q for q in guide.questions if matches(q.when, facts)]


def next_question(guide: Guide, profile: dict, answers: dict, today: date) -> Question | None:
    """The first question that applies and is neither answered nor skipped."""
    skipped = answers.get("skipped", [])
    for question in applicable_questions(guide, profile, answers, today):
        if answer_to(question, profile, answers) in (None, "", []) and question.key not in skipped:
            return question
    return None


def event_date(answers: dict) -> date | None:
    return date.fromisoformat(answers["date"]) if answers.get("date") else None


def deadline_date(deadline: Deadline | None, event_day: date | None) -> date | None:
    if deadline is None or event_day is None or not (deadline.days or deadline.months):
        return None
    sign = -1 if deadline.before else 1
    day = _add_months(event_day, sign * deadline.months) + timedelta(days=sign * deadline.days)
    return day.replace(day=1) if deadline.starts else day


def _add_months(day: date, months: int) -> date:
    """Same day of a later month; its last day if that month is shorter (art. 112 Kodeksu cywilnego)."""
    index = day.year * 12 + day.month - 1 + months
    year, month = divmod(index, 12)
    return date(year, month + 1, min(day.day, calendar.monthrange(year, month + 1)[1]))
