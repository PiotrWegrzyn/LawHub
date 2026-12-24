from collections import defaultdict
from datetime import date

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from laws.catalogue import find_acts
from laws.citations import cite
from laws.models import Act, ActVersion, ProvisionText
from laws.reading import in_reading_order
from laws.services import load_act
from laws.sources.sejm_api import TextUnavailable
from tags.models import ProvisionTag, Tag

SEARCH_LIMIT = 100


def acts(request):
    """The catalogue: every statute and regulation in force, found by title."""
    query = request.GET.get("q", "").strip()
    loaded = Act.objects.filter(versions__is_current=True).select_related("jurisdiction").order_by("title")
    return render(
        request,
        "laws/acts.html",
        {
            "query": query,
            "found": find_acts(query, limit=50) if query else [],
            "loaded": loaded,
            "loaded_ids": set(loaded.values_list("id", flat=True)),
            "total": Act.objects.filter(in_force=True).count(),
            "categories": Tag.objects.filter(parent__isnull=True).prefetch_related("children"),
        },
    )


def act_detail(request, jurisdiction, source_id):
    act = get_object_or_404(Act.objects.select_related("jurisdiction"), jurisdiction__code=jurisdiction, source_id=source_id)
    version = act.current_version
    if version is None:
        return render(request, "laws/act_not_loaded.html", {"act": act})
    texts = list(ProvisionText.objects.filter(version=version).select_related("provision").order_by("ordinal"))
    direct_tags = defaultdict(list)
    for link in ProvisionTag.objects.filter(provision__act=act).select_related("tag"):
        direct_tags[link.provision_id].append(link.tag)
    pending = _pending_by_address(version, {pt.provision.address: pt.label for pt in texts})
    rows = []
    for pt, tail in in_reading_order(texts):
        if tail:
            rows.append({"tail": tail, "depth": pt.depth})
        else:
            rows.append({
                "pt": pt, "tags": direct_tags.get(pt.provision_id, []), "changes": pending.pop(pt.provision.address, []),
            })  # fmt: skip
    return render(
        request,
        "laws/act_detail.html",
        {
            "act": act,
            "version": version,
            "rows": rows,
            "added_later": [change for changes in pending.values() for change in changes],
            "act_tags": direct_tags.get(texts[0].provision_id, []) if texts else [],
        },
    )


def _pending_by_address(version: ActVersion, labels: dict[str, str]) -> dict[str, list[dict]]:
    """Pending changes under the provision they change, or the closest existing one they are added to."""
    result = defaultdict(list)
    for change in version.pending:
        address = change["address"]
        while address not in labels and "/" in address:
            address = address.rpartition("/")[0]
        result[address].append(
            {
                "citation": cite(change["address"], labels),
                "is_new": change["address"] not in labels,
                "text": change["text"],
                "in_force_from": date.fromisoformat(change["in_force_from"]) if change["in_force_from"] else None,
                "amended_by": change["amended_by"],
            }
        )
    return result


@login_required
@require_POST
def load(request, jurisdiction, source_id):
    """Fetch the text of an act nobody has opened yet."""
    act = get_object_or_404(Act.objects.select_related("jurisdiction"), jurisdiction__code=jurisdiction, source_id=source_id)
    try:
        load_act(act.source_id)
    except TextUnavailable:
        messages.error(request, "Sejm udostępnia ten akt tylko jako skan, więc nie umiemy go tu pokazać. Otwórz go w ISAP.")
    except OSError:
        messages.error(request, "Serwer Sejmu nie odpowiada. Spróbuj za chwilę.")
    return redirect(act)


def search(request):
    query = request.GET.get("q", "").strip()
    results, titles = [], []
    if len(query) >= 3:
        titles = find_acts(query, limit=8)
        # Beta: substring search on current wording. Postgres full-text
        # search (Polish dictionary) replaces this in production.
        results = (
            ProvisionText.objects.filter(version__is_current=True)
            .filter(Q(text__icontains=query) | Q(heading__icontains=query) | Q(tail__icontains=query))
            .select_related("provision__act__jurisdiction")
            .order_by("provision__act__title", "ordinal")[:SEARCH_LIMIT]
        )
    return render(request, "laws/search.html", {"query": query, "titles": titles, "results": results, "limit": SEARCH_LIMIT})
