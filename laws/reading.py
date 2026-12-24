"""Printing provisions in the order a statute prints them."""

from __future__ import annotations

from collections.abc import Iterable, Iterator

from laws.models import ProvisionText


def in_reading_order(texts: Iterable[ProvisionText]) -> Iterator[tuple[ProvisionText, str]]:
    """Yield (provision, "") for each unit and (provision, wrap-up text) once its list is over.

    The wrap-up ("– podlega karze grzywny") is stored with the unit that owns
    the list, but is printed after the list's last item.
    """
    open_tails: list[ProvisionText] = []
    for pt in texts:
        while open_tails and open_tails[-1].depth >= pt.depth:
            closed = open_tails.pop()
            yield closed, closed.tail
        yield pt, ""
        if pt.tail:
            open_tails.append(pt)
    for closed in reversed(open_tails):
        yield closed, closed.tail
