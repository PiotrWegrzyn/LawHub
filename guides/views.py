from copy import deepcopy
from datetime import date

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from accounts.models import Profile
from guides import facts as fact_rules
from guides.checklist import build_steps, describe, describe_answers, progress, read_answer
from guides.content import Guide, Question, load
from guides.law import resolve
from guides.models import Checklist


def home(request):
    checklists = []
    if request.user.is_authenticated:
        profile = _profile(request.user)
        for checklist in request.user.checklists.all():
            if guide := load().guide(checklist.guide):
                steps = build_steps(guide, profile.facts, checklist.answers, checklist.done)
                checklists.append({"guide": guide, "checklist": checklist, **progress(steps)})
    return render(request, "guides/home.html", {"guides": load().guides, "checklists": checklists})


# --- a guide, one question at a time -------------------------------------------


@login_required
def start(request, slug):
    """The first question. The checklist is created with the first answer."""
    guide = _guide_or_404(slug)
    profile = _profile(request.user)
    question = fact_rules.next_question(guide, profile.facts, {}, date.today())
    if request.method == "POST":
        checklist = Checklist(user=request.user, guide=guide.slug, answers=deepcopy(profile.facts))
        return _save_answer(request, guide, checklist, question)
    existing = request.user.checklists.filter(guide=guide.slug).first()
    return _render_question(request, guide, question, {}, profile, existing=existing)


@login_required
def checklist(request, pk):
    checklist = _own_checklist(request, pk)
    guide = _guide_or_404(checklist.guide)
    profile = _profile(request.user)
    asked = guide.question(request.GET.get("ask", ""))
    question = asked or fact_rules.next_question(guide, profile.facts, checklist.answers, date.today())
    if question:
        return _render_question(request, guide, question, checklist.answers, profile, checklist=checklist)

    steps = build_steps(guide, profile.facts, checklist.answers, checklist.done)
    phases = [(phase, [s for s in steps if s.step.phase == phase]) for phase in guide.phases]
    return render(
        request,
        "guides/checklist.html",
        {
            "guide": guide,
            "checklist": checklist,
            "phases": [(title, items) for title, items in phases if items],
            "answers": describe_answers(guide, profile.facts, checklist.answers),
            "event_date": fact_rules.event_date(checklist.answers),
            **progress(steps),
        },
    )


@login_required
@require_POST
def answer(request, pk):
    checklist = _own_checklist(request, pk)
    guide = _guide_or_404(checklist.guide)
    question = guide.question(request.POST.get("question", ""))
    if question is None:
        raise Http404("No such question")
    return _save_answer(request, guide, checklist, question)


@login_required
@require_POST
def toggle_step(request, pk, step_id):
    checklist = _own_checklist(request, pk)
    guide = _guide_or_404(checklist.guide)
    if step_id not in {s.id for s in guide.steps}:
        raise Http404("No such step")
    done = set(checklist.done) ^ {step_id}
    checklist.done = sorted(done)
    checklist.save(update_fields=["done", "updated_at"])
    if request.headers.get("Accept") == "application/json":
        steps = build_steps(guide, _profile(request.user).facts, checklist.answers, checklist.done)
        summary = progress(steps)
        return JsonResponse({"done": step_id in done, "finished": summary["finished"], "total": summary["total"]})
    return redirect(f"{checklist.get_absolute_url()}#{step_id}")


@login_required
@require_POST
def delete_checklist(request, pk):
    _own_checklist(request, pk).delete()
    messages.success(request, "Lista usunięta.")
    return redirect("guides:home")


def _save_answer(request, guide: Guide, checklist: Checklist, question: Question):
    value, error = read_answer(question, request.POST)
    profile = _profile(request.user)
    if error:
        return _render_question(
            request, guide, question, checklist.answers, profile, checklist=checklist if checklist.pk else None, error=error
        )
    skipped = [key for key in checklist.answers.get("skipped", []) if key != question.key]
    if value is None:
        skipped.append(question.key)
    checklist.answers["skipped"] = skipped
    if question.in_profile:
        _save_fact(profile, question, value)
        fact_rules.remember(checklist.answers, question, value, load().profile, date.today())
    else:
        checklist.answers[question.key] = value
    checklist.save()
    return redirect(checklist)


def _render_question(request, guide, question, answers, profile, checklist=None, existing=None, error=""):
    today = date.today()
    applicable = [q.key for q in fact_rules.applicable_questions(guide, profile.facts, answers, today)]
    position = applicable.index(question.key) if question.key in applicable else 0
    return render(
        request,
        "guides/question.html",
        {
            "guide": guide,
            "question": question,
            "value": fact_rules.answer_to(question, profile.facts, answers),
            "slots": _slots(question, {**profile.facts, **answers}),
            "action": reverse("guides:answer", args=[checklist.pk]) if checklist else reverse("guides:start", args=[guide.slug]),
            "back": _previous(guide, question, applicable, position, checklist),
            "step_number": position + 1,
            "existing": existing,
            "error": error,
            "this_year": today.year,
        },
        status=400 if error else 200,
    )


def _previous(guide, question, applicable, position, checklist):
    if checklist is None or position == 0:
        return reverse("guides:home")
    return f"{checklist.get_absolute_url()}?ask={applicable[position - 1]}"


# --- "about me": the same tiles, without a guide ---------------------------------


@login_required
def me(request):
    profile = _profile(request.user)
    facts = fact_rules.build(profile.facts, {}, date.today())
    tiles = [
        {"question": q, "answer": describe(q, profile.facts.get(q.key))}
        for q in load().profile
        if fact_rules.matches(q.when, facts)
    ]
    return render(request, "guides/me.html", {"tiles": tiles, "any_answer": any(t["answer"] for t in tiles)})


@login_required
def me_question(request, key):
    profile = _profile(request.user)
    question = next((q for q in load().profile if q.key == key), None)
    if question is None:
        raise Http404("No such question")
    error = ""
    if request.method == "POST":
        value, error = read_answer(question, request.POST)
        if not error:
            _save_fact(profile, question, value)
            # Going through everything for the first time, or changing a single answer?
            everything = request.POST.get("flow") == "all"
            following = _next_tile(profile.facts, key) if everything else _follow_up(profile.facts, key)
            if following:
                return redirect(reverse("guides:me_question", args=[following]) + ("?flow=all" if everything else ""))
            return redirect("guides:me")
    keys = _tile_keys(profile.facts)
    return render(
        request,
        "guides/question.html",
        {
            "question": question,
            "value": profile.facts.get(key),
            "slots": _slots(question, profile.facts),
            "action": reverse("guides:me_question", args=[key]),
            "back": reverse("guides:me"),
            "flow": request.GET.get("flow") or request.POST.get("flow", ""),
            "step_number": keys.index(key) + 1 if key in keys else 1,
            "error": error,
            "this_year": date.today().year,
        },
        status=400 if error else 200,
    )


@login_required
@require_POST
def me_clear(request):
    profile = _profile(request.user)
    profile.facts = {}
    profile.save(update_fields=["facts"])
    keys = {q.key for q in load().profile}
    for checklist in request.user.checklists.all():
        checklist.answers = {key: value for key, value in checklist.answers.items() if key not in keys}
        checklist.save(update_fields=["answers", "updated_at"])
    messages.success(request, "Usunęliśmy wszystko, co było na Twój temat, także z Twoich list.")
    return redirect("guides:me")


def _tile_keys(facts: dict) -> list[str]:
    built = fact_rules.build(facts, {}, date.today())
    return [q.key for q in load().profile if fact_rules.matches(q.when, built)]


def _next_tile(facts: dict, key: str) -> str | None:
    keys = _tile_keys(facts)
    position = keys.index(key) if key in keys else -1
    return keys[position + 1] if position + 1 < len(keys) else None


def _follow_up(facts: dict, key: str) -> str | None:
    """An unanswered question that this answer has just opened: "married" leads to the spouse's job."""
    built = fact_rules.build(facts, {}, date.today())
    for question in load().profile:
        if key in fact_rules.condition_keys(question.when) and question.key not in facts and fact_rules.matches(question.when, built):
            return question.key
    return None


def _save_fact(profile: Profile, question: Question, value) -> None:
    fact_rules.remember(profile.facts, question, value, load().profile, date.today())
    profile.save(update_fields=["facts"])


# --- the state of the law behind the guides ----------------------------------------


@login_required
def review(request):
    """Which steps need another look because the law they rely on changed or will change."""
    basis = resolve(load().law_refs())
    rows = []
    for guide in load().guides:
        for step in guide.steps:
            refs = dict.fromkeys([*step.law, *(r for note in step.notes for r in note.law)])
            touched = [basis[r] for r in refs if basis[r].changed or basis[r].missing or basis[r].upcoming]
            if touched:
                rows.append({"guide": guide, "step": step, "touched": touched})
    return render(
        request,
        "guides/review.html",
        {
            "changed": [r for r in rows if any(b.changed or b.missing for b in r["touched"])],
            "upcoming": [r for r in rows if any(b.upcoming for b in r["touched"])],
            "total": len(basis),
            "not_loaded": sorted({b.ref.act for b in basis.values() if not b.loaded}),
        },
    )


# --- helpers -------------------------------------------------------------------------


def _guide_or_404(slug: str) -> Guide:
    guide = load().guide(slug)
    if guide is None:
        raise Http404("No such guide")
    return guide


def _own_checklist(request, pk) -> Checklist:
    return get_object_or_404(Checklist, pk=pk, user=request.user)


def _profile(user) -> Profile:
    return Profile.objects.get_or_create(user=user)[0]


def _slots(question: Question, facts: dict) -> list[int]:
    """For "years" questions: one input per child."""
    if question.kind != "years":
        return []
    given = facts.get(question.key) or []
    count = int(facts.get(question.count) or 0) or 1
    return [given[i] if i < len(given) else "" for i in range(count)]
