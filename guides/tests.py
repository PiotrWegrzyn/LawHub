import tempfile
from datetime import date
from pathlib import Path
from unittest import mock

from django.contrib.auth.models import User
from django.http import QueryDict
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from accounts.models import Profile
from guides import content, facts, law
from guides.checklist import build_steps, describe, read_answer
from guides.content import ContentError, Deadline, LawRef, Question
from guides.models import Checklist
from laws.domain.units import ActMetadata, ActText, PendingChange
from laws.services import import_act_text
from laws.sources import nalegalu
from tags.tagger import TagRules

TODAY = date(2026, 12, 24)
PCC = LawRef("DU/2000/959", "art_10/par_1")


def guide(slug):
    return content.load().guide(slug)


def step_ids(slug, profile=None, answers=None):
    return [s.step.id for s in build_steps(guide(slug), profile or {}, answers or {}, [])]


class ContentTests(SimpleTestCase):
    def test_every_guide_loads_and_every_step_can_be_reached_with_a_law_behind_it(self):
        guides = content.load().guides
        self.assertEqual([g.slug for g in guides], ["kupuje-auto", "urodzilo-sie-dziecko", "biore-slub", "zmarla-bliska-osoba"])
        for g in guides:
            for step in g.steps:
                with self.subTest(guide=g.slug, step=step.id):
                    self.assertTrue(step.law or step.link, "a step needs a provision (or a link inside LawHub)")

    def test_every_cited_provision_was_checked(self):
        """Run `manage.py check_guides --accept` after reading a newly cited provision."""
        checked = law.checked_wording()
        self.assertEqual({str(r) for r in content.load().law_refs()}, set(checked))
        self.assertTrue(all(entry["text"] for entry in checked.values()))

    def test_mistakes_in_conditions_are_reported_with_their_place(self):
        seller = Question("seller", "Od kogo?", options=(content.Option("private", "x"),))
        with self.assertRaisesRegex(ContentError, "auto.yaml: pcc.*unknown question 'saler'"):
            content._check_when({"saler": "private"}, {"seller": seller}, "auto.yaml: pcc")
        with self.assertRaisesRegex(ContentError, "can't be \\['privat'\\]"):
            content._check_when({"any": [{"seller": "privat"}]}, {"seller": seller}, "auto.yaml: pcc")


class FactsTests(SimpleTestCase):
    def test_conditions(self):
        known = {"seller": "private", "work": ["employee", "business"], "children_count": 2}
        for when, expected in [
            (None, True),
            ({"seller": "private", "work": "business"}, True),
            ({"seller": ["company", "private"]}, True),
            ({"seller": "private", "work": "student"}, False),
            ({"children_count": {"min": 2}}, True),
            ({"children_count": {"max": 1}}, False),
            ({"not": {"seller": "private", "work": "student"}}, True),
            ({"any": [{"seller": "company"}, {"work": "employee"}]}, True),
            ({"unknown_fact": "x"}, False),
            ({"not": {"unknown_fact": "x"}}, True),
        ]:
            with self.subTest(when=when):
                self.assertIs(facts.matches(when, known), expected)

    def test_facts_derived_from_the_profile(self):
        known = facts.build(
            {"birth_year": 1988, "children_count": "2", "children_years": [2004, 2017], "city": " Kraków "},
            {"date": "2026-12-20"}, TODAY,
        )  # fmt: skip
        self.assertEqual((known["age"], known["youngest_child"], known["oldest_child"], known["children_minor"]), (38, 9, 22, 1))
        self.assertEqual(known["city"], "kraków")
        self.assertTrue(known["event_passed"])

    def test_answers_that_stopped_making_sense_are_forgotten(self):
        questions = content.load().profile
        by_key = {q.key: q for q in questions}
        known = {"marital": "married", "spouse_work": ["employee"], "spouse_occupation": "kierowca", "work": ["employee"], "occupation": "lekarka"}
        facts.remember(known, by_key["work"], ["business"], questions, TODAY)
        self.assertNotIn("occupation", known)  # with your own business the job is obvious
        facts.remember(known, by_key["marital"], "divorced", questions, TODAY)
        self.assertEqual(known, {"marital": "divorced", "work": ["business"]})

    def test_deadlines(self):
        day = date(2026, 8, 31)
        self.assertEqual(facts.deadline_date(Deadline("x", days=14), day), date(2026, 9, 14))
        self.assertEqual(facts.deadline_date(Deadline("x", months=6), day), date(2027, 2, 28))
        self.assertEqual(facts.deadline_date(Deadline("x", months=1, before=True), day), date(2026, 7, 31))
        self.assertEqual(facts.deadline_date(Deadline("x", months=12, starts=True), day), date(2027, 8, 1))
        self.assertIsNone(facts.deadline_date(Deadline("only words"), day))
        self.assertIsNone(facts.deadline_date(Deadline("x", days=14), None))

    def test_answers_are_validated(self):
        years = Question("children_years", "?", kind="years")
        self.assertEqual(read_answer(years, QueryDict("value=2021&value=2017")), ([2017, 2021], ""))
        self.assertTrue(read_answer(years, QueryDict("value=17"))[1])
        choice = guide("kupuje-auto").question("seller")
        self.assertEqual(read_answer(choice, QueryDict("value=private")), ("private", ""))
        self.assertTrue(read_answer(choice, QueryDict("value=martian"))[1])
        self.assertTrue(read_answer(choice, QueryDict("skip=1"))[1])  # this one can't be skipped
        self.assertEqual(describe(choice, "private"), "Od osoby prywatnej")


class StepsTests(TestCase):
    """The advice changes with the person. No act is loaded, so these also show that the lists work without the law."""

    def test_buying_a_car(self):
        private = {"seller": "private", "origin": "poland", "value": "over", "fuel": "combustion"}
        self.assertIn("pcc", step_ids("kupuje-auto", {}, private))
        self.assertNotIn("excise", step_ids("kupuje-auto", {}, private))
        self.assertIn("no_pcc_cheap", step_ids("kupuje-auto", {}, {**private, "value": "under"}))
        imported = {"seller": "company", "origin": "eu", "fuel": "electric"}
        steps = step_ids("kupuje-auto", {}, imported)
        self.assertIn("excise_exempt", steps)
        self.assertIn("electric_perks", steps)
        self.assertNotIn("excise", steps)
        leasing = step_ids("kupuje-auto", {}, {"seller": "leasing", "fuel": "combustion"})
        self.assertNotIn("register", leasing)
        self.assertIn("no_registration_leasing", leasing)

    def test_a_third_child_brings_the_big_family_card(self):
        one, two = {"children_count": "1", "children_years": [2020]}, {"children_count": "2", "children_years": [2017, 2020]}
        self.assertNotIn("big_family_card", step_ids("urodzilo-sie-dziecko", one, {"parent": "mother"}))
        self.assertIn("big_family_card", step_ids("urodzilo-sie-dziecko", two, {"parent": "mother"}))

    def test_mother_gets_either_maternity_pay_or_the_benefit_for_the_uninsured(self):
        answers = {"parent": "mother"}
        employed = step_ids("urodzilo-sie-dziecko", {"work": ["employee"]}, answers)
        self.assertIn("maternity_pay_choice", employed)
        self.assertNotIn("parental_benefit", employed)
        uninsured = step_ids("urodzilo-sie-dziecko", {"work": ["business"]}, {**answers, "sickness": "unpaid"})
        self.assertIn("parental_benefit", uninsured)
        self.assertNotIn("maternity_pay_choice", uninsured)

    def notes(self, slug, step, profile, answers):
        return " ".join(n.note.text for s in build_steps(guide(slug), profile, answers, []) if s.step.id == step for n in s.notes)

    def test_the_spouses_job_matters_when_a_child_is_born(self):
        both = {"marital": "married", "work": ["employee"], "spouse_work": ["employee"]}
        one = {**both, "spouse_work": ["none"]}
        father = {"parent": "father"}
        self.assertIn("tylko jedno z Was", self.notes("urodzilo-sie-dziecko", "care_days", both, father))
        self.assertEqual(self.notes("urodzilo-sie-dziecko", "care_days", one, father), "")
        self.assertIn("Oboje pracujecie", self.notes("urodzilo-sie-dziecko", "active_parent", both, father))
        self.assertIn("Jedno z Was nie pracuje", self.notes("urodzilo-sie-dziecko", "active_parent", one, father))
        self.assertIn("parental_benefit_mother", step_ids("urodzilo-sie-dziecko", one, father))
        self.assertNotIn("parental_benefit_mother", step_ids("urodzilo-sie-dziecko", both, father))

    def test_the_partners_job_matters_at_a_wedding(self):
        def steps(work, partner):
            return step_ids("biore-slub", {"work": work}, {"partner_work": partner})

        self.assertIn("health_insurance", steps(["employee"], ["none"]))
        self.assertNotIn("health_insurance", steps(["employee"], ["student", "contract"]))
        self.assertIn("ryczałtem", self.notes("biore-slub", "joint_tax", {"work": ["employee"]}, {"partner_work": ["business"]}))

    def test_a_widow_is_not_asked_what_we_already_know(self):
        g, answers = guide("zmarla-bliska-osoba"), {"who": "spouse"}
        knows = {"marital": "married", "spouse_work": ["employee"]}
        self.assertNotIn("income_source", [q.key for q in facts.applicable_questions(g, knows, answers, TODAY)])
        self.assertIn("employer", step_ids(g.slug, knows, answers))
        self.assertIn("income_source", [q.key for q in facts.applicable_questions(g, knows, {"who": "parent"}, TODAY)])
        self.assertIn("income_source", [q.key for q in facts.applicable_questions(g, {}, answers, TODAY)])

    def test_a_wedding_ends_the_widows_pension(self):
        self.assertIn("widow_pension", step_ids("biore-slub", {}, {"status_before": "widowed"}))
        self.assertNotIn("widow_pension", step_ids("biore-slub", {}, {"status_before": "single"}))

    def test_after_the_wedding_only_what_is_left(self):
        steps = step_ids("biore-slub", {}, {"ceremony": "civil", "date": "2020-06-01", "surname": "change"})
        self.assertNotIn("registry_office", steps)
        self.assertIn("id_card", steps)

    def test_rejecting_an_inheritance_when_children_inherit_themselves(self):
        def notes(who):
            parent = {"children_count": "1", "children_years": [date.today().year - 5]}
            steps = build_steps(guide("zmarla-bliska-osoba"), parent, {"who": who}, [])
            return " ".join(n.note.text for s in steps if s.step.id == "accept_or_reject" for n in s.notes)

        self.assertIn("zgody sądu opiekuńczego", notes("spouse"))
        self.assertIn("bez sądu", notes("parent"))


class LawTests(TestCase):
    """What happens when a provision changes."""

    WORDING = "Podatnicy są obowiązani złożyć deklarację i wpłacić podatek w terminie 14 dni."

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        repo = override_settings(LAWHUB_LAW_REPO=Path(tmp.name))
        repo.enable()
        self.addCleanup(repo.disable)
        patcher = mock.patch.object(law, "checked_wording", return_value={str(PCC): {"checked_on": "2026-12-24", "text": f"1. {self.WORDING}"}})
        patcher.start()
        self.addCleanup(patcher.stop)

    def publish(self, wording, pending=()):
        meta = ActMetadata("pl", "DU/2000/959", "Ustawa o podatku od czynności cywilnoprawnych", "Ustawa", "statute")
        root = nalegalu.parse_body(f"**Art. 10.** 1. {wording}\n2. Inny ustęp.")
        text = ActText(meta, "v", "2026-12-24", "test", root, pending=list(pending))
        import_act_text(text, source="sejm", rules=TagRules.empty())
        return law.resolve([PCC])[PCC]

    def test_unchanged_wording(self):
        basis = self.publish(self.WORDING)
        self.assertEqual(basis.citation, "ustawa o PCC, art. 10 ust. 1")
        self.assertFalse(basis.changed or basis.missing or basis.upcoming)

    def test_changed_wording_flags_the_step_and_the_review_page(self):
        self.publish(self.WORDING)
        basis = self.publish(self.WORDING.replace("14 dni", "7 dni"))
        self.assertTrue(basis.changed)
        answers = {"seller": "private", "origin": "poland", "value": "over", "fuel": "combustion"}
        steps = {s.step.id: s for s in build_steps(guide("kupuje-auto"), {}, answers, [])}
        self.assertTrue(steps["pcc"].law_changed)
        self.assertFalse(steps["register"].law_changed)

        self.client.force_login(User.objects.create_user("ola"))
        page = self.client.get(reverse("guides:review"))
        self.assertContains(page, "w terminie 7 dni")
        self.assertContains(page, "Zapłać podatek PCC")

    def test_repealed_provision(self):
        self.publish(self.WORDING)
        meta = ActMetadata("pl", "DU/2000/959", "Ustawa", "Ustawa", "statute")
        text = ActText(meta, "v2", "2027-01-01", "test", nalegalu.parse_body("**Art. 11.** Coś innego."), pending=[])
        import_act_text(text, source="sejm", rules=TagRules.empty())
        self.assertTrue(law.resolve([PCC])[PCC].missing)

    def test_adopted_change_is_announced_with_its_date(self):
        change = PendingChange("art_10/par_1", "1. Nowe brzmienie.", "2027-01-01", "DU/2026/1270")
        elsewhere = PendingChange("art_10/par_2", "2. Nowe.", "2027-01-01", "DU/2026/1270")
        [upcoming] = self.publish(self.WORDING, [change, elsewhere]).upcoming
        self.assertEqual((upcoming.in_force_from, upcoming.lines), (date(2027, 1, 1), ["1. Nowe brzmienie."]))


class FlowTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("ola")
        self.client.force_login(self.user)

    def answer(self, checklist, question, value=None, **extra):
        data = {"question": question, **({"value": value} if value is not None else {}), **extra}
        return self.client.post(reverse("guides:answer", args=[checklist.pk]), data)

    def test_from_the_first_tile_to_a_checklist(self):
        start = reverse("guides:start", args=["kupuje-auto"])
        self.assertContains(self.client.get(start), "Od kogo kupujesz?")
        self.assertFalse(Checklist.objects.exists())  # looking is free
        self.client.post(start, {"question": "seller", "value": "private"})
        checklist = Checklist.objects.get()
        url = checklist.get_absolute_url()
        self.assertContains(self.client.get(url), "Gdzie auto jest teraz zarejestrowane?")
        self.answer(checklist, "origin", "poland")
        self.answer(checklist, "value", "over")
        self.answer(checklist, "fuel", "electric")
        self.answer(checklist, "work", ["employee"])
        self.answer(checklist, "car", "none")
        self.answer(checklist, "marital", "married")
        self.answer(checklist, "children_count", "0")
        self.answer(checklist, "city", skip="1")
        self.assertContains(self.client.get(url), "Kiedy kupujesz?")
        self.answer(checklist, "date", "2026-12-20")
        page = self.client.get(url)
        self.assertContains(page, "Zapłać podatek PCC")
        self.assertContains(page, "3 stycznia 2027")
        self.assertContains(page, "należy do Was obojga")  # because of the marriage
        # Facts about the person are kept for the next guide, answers about the car are not.
        self.assertEqual(Profile.objects.get(user=self.user).facts, {"work": ["employee"], "car": "none", "marital": "married", "children_count": "0"})

    def test_the_next_guide_asks_only_what_is_still_unknown(self):
        profile = {"work": ["employee"], "children_count": "0", "car": "none", "marital": "single"}
        asked = [q.key for q in facts.applicable_questions(guide("urodzilo-sie-dziecko"), profile, {}, TODAY)]
        self.assertIn("marital", asked)
        answers = {"parent": "father", "date": "2026-12-15"}
        self.assertEqual(facts.next_question(guide("urodzilo-sie-dziecko"), profile, answers, TODAY).key, "income")

    def test_invalid_answer_asks_again(self):
        response = self.client.post(reverse("guides:start", args=["kupuje-auto"]), {"value": "nonsense"})
        self.assertEqual(response.status_code, 400)
        self.assertFalse(Checklist.objects.exists())

    def test_ticking_steps(self):
        checklist = Checklist.objects.create(user=self.user, guide="biore-slub", answers={"status_before": "single"})
        url = reverse("guides:toggle_step", args=[checklist.pk, "property"])
        self.assertEqual(self.client.post(url, headers={"Accept": "application/json"}).json()["finished"], 1)
        self.assertRedirects(self.client.post(url), f"{checklist.get_absolute_url()}#property", fetch_redirect_response=False)
        checklist.refresh_from_db()
        self.assertEqual(checklist.done, [])
        self.assertEqual(self.client.post(reverse("guides:toggle_step", args=[checklist.pk, "nope"])).status_code, 404)

    def test_other_peoples_lists_are_private(self):
        theirs = Checklist.objects.create(user=User.objects.create_user("jan"), guide="biore-slub")
        for name, args in [("checklist", [theirs.pk]), ("answer", [theirs.pk]), ("toggle_step", [theirs.pk, "property"]), ("delete", [theirs.pk])]:
            url = reverse(f"guides:{name}", args=args)
            response = self.client.get(url) if name == "checklist" else self.client.post(url)
            self.assertEqual(response.status_code, 404, name)

    def test_guides_need_a_login(self):
        self.client.logout()
        self.assertEqual(self.client.get(reverse("guides:home")).status_code, 200)
        for url in [reverse("guides:start", args=["kupuje-auto"]), reverse("guides:me")]:
            self.assertIn("/accounts/login/", self.client.get(url).url)

    def test_about_me_can_be_filled_in_changed_and_erased(self):
        first = reverse("guides:me_question", args=["birth_year"])
        self.assertContains(self.client.get(reverse("guides:me")), "Uzupełnij po kolei")
        response = self.client.post(first, {"value": "1990", "flow": "all"})
        self.assertRedirects(response, reverse("guides:me_question", args=["marital"]) + "?flow=all")
        self.client.post(reverse("guides:me_question", args=["children_count"]), {"value": "2"})
        self.client.post(reverse("guides:me_question", args=["children_years"]), {"value": ["2020", "2017"]})
        page = self.client.get(reverse("guides:me"))
        self.assertContains(page, "2017, 2020")
        self.client.post(reverse("guides:me_question", args=["children_count"]), {"value": "3"})
        self.assertNotIn("children_years", Profile.objects.get(user=self.user).facts)  # one year is missing now
        self.client.post(reverse("guides:me_clear"))
        self.assertEqual(Profile.objects.get(user=self.user).facts, {})

    def test_one_answer_leads_to_the_question_it_opens(self):
        def after(key, value):
            return self.client.post(reverse("guides:me_question", args=[key]), {"value": value}).url

        self.assertEqual(after("marital", "married"), reverse("guides:me_question", args=["spouse_work"]))
        self.assertEqual(after("spouse_work", ["business"]), reverse("guides:me"))  # no job to ask about
        self.assertEqual(after("spouse_work", ["employee"]), reverse("guides:me_question", args=["spouse_occupation"]))
        self.assertEqual(after("work", ["business"]), reverse("guides:me"))
        self.assertEqual(after("marital", "single"), reverse("guides:me"))

    def test_a_list_keeps_the_circumstances_it_was_made_for(self):
        """Adding the newborn to the profile must not make it count twice."""
        profile = Profile.objects.create(user=self.user, facts={"children_count": "1", "children_years": [2020]})
        self.client.post(reverse("guides:start", args=["urodzilo-sie-dziecko"]), {"value": "mother"})
        checklist = Checklist.objects.get()
        self.client.post(reverse("guides:me_question", args=["children_count"]), {"value": "2"})
        profile.refresh_from_db()
        self.assertEqual(profile.facts["children_count"], "2")
        steps = build_steps(guide("urodzilo-sie-dziecko"), profile.facts, checklist.answers, [])
        self.assertNotIn("big_family_card", [s.step.id for s in steps])

    def test_erasing_the_profile_reaches_the_lists(self):
        Profile.objects.create(user=self.user, facts={"marital": "married", "spouse_work": ["none"]})
        self.client.post(reverse("guides:start", args=["kupuje-auto"]), {"value": "private"})
        self.client.post(reverse("guides:me_clear"))
        self.assertEqual(Checklist.objects.get().answers, {"seller": "private", "skipped": []})

    def test_home_shows_progress(self):
        Checklist.objects.create(user=self.user, guide="kupuje-auto", answers={"seller": "leasing", "date": "2026-12-20"}, done=["lease_contract"])
        page = self.client.get(reverse("guides:home"))
        self.assertContains(page, "Twoje listy")
        self.assertContains(page, "1/")
