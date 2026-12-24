"""Finding an act by what people call it."""

from __future__ import annotations

import re

from django.db.models import QuerySet

from laws.models import Act

_AMENDING = re.compile(r"\bo zmianie\b|\bzmieniając[ae]\b|\buchylając[ae]\b", re.I)
_STATUTES = {Act.ActType.STATUTE, Act.ActType.CODE}


def find_acts(query: str, limit: int = 20) -> list[Act]:
    """Acts in force whose title has every word of the query, in any inflected form.

    Statutes come before regulations, and an act before the ones that merely
    amend it (unless the query is about amendments).
    """
    stems = [_stem(word) for word in re.findall(r"\w+", query) if len(word) > 2 or word.isdigit()]
    if not stems:
        return []
    acts: QuerySet[Act] = Act.objects.filter(in_force=True).select_related("jurisdiction")
    for stem in stems:
        acts = acts.filter(title__icontains=stem)
    wants_amendments = any(stem.startswith("zmian") for stem in stems)

    def rank(act: Act) -> tuple:
        amending = bool(_AMENDING.search(act.title)) and not wants_amendments
        return amending, act.act_type not in _STATUTES, len(act.title)

    return sorted(acts, key=rank)[:limit]


def _stem(word: str) -> str:
    """Drop the ending that Polish inflection changes: "podatek", "podatku" -> "podat"."""
    if word.isdigit() or len(word) <= 4:
        return word
    return word[: max(4, len(word) - 2)]
