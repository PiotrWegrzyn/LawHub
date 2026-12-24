import json
import tempfile
from pathlib import Path
from unittest import SkipTest, mock

from django.contrib.auth.models import User
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from guides.content import LawRef
from laws.catalogue import find_acts
from laws.management.commands import update_law
from laws.models import Act, ActVersion, ProvisionText
from laws.services import SuspiciousText, import_official_text, load_act, sync_catalogue
from laws.sources import nalegalu, sejm_api, sejm_text
from tags.models import ProvisionTag

FIXTURES = Path(__file__).parent / "fixtures" / "sejm"
TRAFFIC = (FIXTURES / "ruch_drogowy_art_53_72.xml").read_text(encoding="utf-8")
LABOUR = (FIXTURES / "kodeks_pracy_art_182.xml").read_text(encoding="utf-8")

# The structure of the Sejm's HTML: the announcement first, then the act it publishes.
CONSOLIDATED_HTML = """
<div id="_001" class="part"><div class="unit unit_pass"><h3>1.</h3><div class="unit-inner">Ogłasza się tekst.</div></div></div>
<div id="_002" class="part">
  <div class="unit unit_chpt"><h3>Rozdział 1</h3><div class="unit-inner">
    <div class="unit unit_para"><h3>§ 15.</h3><div class="unit-inner"><div>Pracodawca zwalnia na:</div>
      <div class="unit unit_pint"><h3>1)</h3><div class="unit-inner"><div>2 dni - w razie ślubu;</div></div></div>
      <div class="unit unit_pint"><h3>2)</h3><div class="unit-inner"><div>1 dzień - w razie ślubu dziecka.</div></div></div>
    </div></div>
  </div></div>
</div>"""


def current_units(xml: str) -> dict:
    body = sejm_text.read_unified_xml(xml).body
    return {u.address: u for u, _ in nalegalu.parse_body(nalegalu.apply_variant(body, "current")).walk()}


def catalogue_item(position=602, title="Ustawa z dnia 20 czerwca 1997 r. - Prawo o ruchu drogowym.", **extra) -> dict:
    return {
        "publisher": "DU", "year": 1997, "pos": position, "address": f"WDU1997{position:07d}", "title": title,
        "type": "Ustawa", "inForce": "IN_FORCE", "promulgation": "1997-08-19", "changeDate": "2026-12-22T14:12:42",
        **extra,
    }  # fmt: skip


class UnifiedTextTests(SimpleTestCase):
    """Real pages of the Chancellery's PDFs, as pdftohtml prints them."""

    def test_structure_comes_from_the_layout(self):
        units = current_units(LABOUR)
        self.assertEqual(units["art_182¹a/par_1/pt_1"].text, "41 tygodni – w przypadku, o którym mowa w art. 180 § 1 pkt 1;")
        self.assertTrue(units["art_182¹a/par_4"].text.startswith("Każdemu z pracowników – rodziców dziecka"))
        self.assertIn("art_182¹b", units)

    def test_text_is_dated_by_the_page_footer(self):
        self.assertEqual(sejm_text.read_unified_xml(TRAFFIC).printed_on, "2026-12-22")

    def test_current_text_hides_what_is_not_in_force_yet(self):
        units = current_units(TRAFFIC)
        self.assertNotIn("art_72a", units)
        self.assertNotIn("art_72/par_3b", units)
        self.assertFalse(any(set("<>[]") & set(u.text) for u in units.values()))

    def test_margin_notes_say_what_changes_when_and_why(self):
        notes = {n.article: n for n in sejm_text.read_unified_xml(TRAFFIC).upcoming}
        self.assertEqual(notes["72a"].in_force_from, "2027-01-18")
        self.assertEqual(notes["72a"].amended_by, "DU/2025/1734")

    def test_pdf_goes_through_poppler(self):
        try:
            sejm_text.read_unified_pdf(b"not a pdf")
        except FileNotFoundError:
            raise SkipTest("pdftohtml is not installed") from None
        except Exception as exc:
            self.assertEqual(type(exc).__name__, "CalledProcessError")


class LoadActTests(SimpleTestCase):
    def load(self, responses: dict):
        def get(path, **params):
            return responses[path] if isinstance(responses[path], bytes) else json.dumps(responses[path]).encode()

        with mock.patch.object(sejm_api, "_get", side_effect=get), mock.patch.object(
            sejm_text, "read_unified_pdf", side_effect=lambda pdf: sejm_text.read_unified_xml(pdf.decode())
        ):
            return sejm_api.load_act(next(iter(responses)))

    def test_statute_has_current_text_and_pending_changes(self):
        item = catalogue_item(texts=[{"type": "O", "fileName": "x.pdf"}, {"type": "U", "fileName": "D19970602Lj.pdf"}])
        text = self.load({"DU/1997/602": item, "DU/1997/602/text/U/D19970602Lj.pdf": TRAFFIC.encode()})
        self.assertEqual(text.version_date, "2026-12-22")
        pending = {c.address: c for c in text.pending}
        self.assertEqual((pending["art_72a/par_1"].in_force_from, pending["art_72a/par_1"].amended_by), ("2027-01-18", "DU/2025/1734"))
        self.assertEqual(pending["art_53/par_1/pt_12"].in_force_from, "2027-01-01")
        self.assertEqual(pending["art_53/par_1a"].text, "")  # to be repealed

    def test_regulation_names_the_amendments_its_text_misses(self):
        item = catalogue_item(
            281, "Rozporządzenie w sprawie zwolnień od pracy", type="Rozporządzenie", textHTML=False, texts=[],
            references={
                "Inf. o tekście jednolitym": [{"id": "DU/2014/1632"}, {"id": "DU/2009/1"}],
                "Akty zmieniające": [{"id": "DU/2013/1359"}, {"id": "DU/2020/7"}],
            },
        )  # fmt: skip
        consolidated = {"textHTML": True, "displayAddress": "Dz.U. 2014 poz. 1632", "promulgation": "2014-11-25"}
        text = self.load({
            "DU/1997/281": item, "DU/2014/1632": consolidated, "DU/2014/1632/text.html": CONSOLIDATED_HTML.encode(),
        })  # fmt: skip
        self.assertEqual(text.version_label, "tekst jednolity Dz.U. 2014 poz. 1632; nie obejmuje późniejszych zmian: DU/2020/7")
        units = {u.address: u.text for u, _ in text.root.walk()}
        self.assertEqual(units["par_15/pt_1"], "2 dni - w razie ślubu;")
        self.assertNotIn("par_1", units)  # that is the announcement, not the act

    def test_missing_annexes_are_admitted(self):
        item = catalogue_item(2310, "Obwieszczenie w sprawie ogłoszenia jednolitego tekstu", type="Obwieszczenie", textHTML=True, texts=[])
        document = CONSOLIDATED_HTML + '<div id="_003" class="part"><h2>Załącznik nr 1</h2></div>'
        text = self.load({"DU/1997/2310": item, "DU/1997/2310/text.html": document.encode()})
        self.assertTrue(text.version_label.endswith("bez załączników, które są w ISAP"))

    def test_consolidated_text_opened_by_its_own_number(self):
        item = catalogue_item(2310, "Obwieszczenie w sprawie ogłoszenia jednolitego tekstu rozporządzenia", type="Obwieszczenie", textHTML=True, texts=[])
        text = self.load({"DU/1997/2310": item, "DU/1997/2310/text.html": CONSOLIDATED_HTML.encode()})
        self.assertIn("par_15/pt_1", {u.address for u, _ in text.root.walk()})
        self.assertTrue(text.version_label.startswith("tekst jednolity"))

    def test_scan_only_act(self):
        with self.assertRaises(sejm_api.TextUnavailable):
            self.load({"DU/1997/9": catalogue_item(9, textHTML=False, texts=[{"type": "O", "fileName": "scan.pdf"}])})


class CatalogueTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        repo = override_settings(LAWHUB_LAW_REPO=Path(self.tmp.name))
        repo.enable()
        self.addCleanup(repo.disable)
        titles = {
            207: "Ustawa z dnia 28 lipca 1983 r. o podatku od spadków i darowizn.",
            208: "Ustawa z dnia 1 marca 2020 r. o zmianie ustawy o podatku od spadków i darowizn",
            209: "Ustawa z dnia 7 lipca 1994 r. - Prawo budowlane.",
        }
        self.items = [sejm_api.to_metadata(catalogue_item(pos, title)) for pos, title in titles.items()]
        sync_catalogue(self.items)
        self.client.force_login(User.objects.create_user("ola"))

    def official_text(self, source_id="DU/1997/209", xml=TRAFFIC):
        meta = next(m for m in self.items if m.source_id == source_id)
        with mock.patch.object(sejm_text, "read_unified_pdf", side_effect=lambda pdf: sejm_text.read_unified_xml(xml)):
            return sejm_api._from_unified(meta, b"")

    def test_find_acts_understands_inflection_and_puts_the_act_before_its_amendments(self):
        self.assertEqual([a.source_id for a in find_acts("podatek od spadku")], ["DU/1997/207", "DU/1997/208"])
        self.assertEqual([a.source_id for a in find_acts("prawa budowlanego")], ["DU/1997/209"])
        self.assertEqual(find_acts("od"), [])

    def test_catalogue_can_be_refreshed(self):
        self.items[0].status = "uchylony"
        self.assertEqual(sync_catalogue(self.items), 3)
        self.assertEqual(Act.objects.count(), 3)
        self.assertEqual(Act.objects.get(source_id="DU/1997/207").status, "uchylony")

    def test_opening_an_act_fetches_its_text(self):
        url = reverse("laws:act", args=["pl", "DU/1997/209"])
        self.assertContains(self.client.get(url), "Pobierz treść")
        with mock.patch.object(sejm_api, "load_act", return_value=self.official_text()) as fetch:
            self.client.post(reverse("laws:load", args=["pl", "DU/1997/209"]))
        fetch.assert_called_once_with("DU/1997/209")
        page = self.client.get(url)
        self.assertContains(page, "stan na 22.12.2026")
        self.assertContains(page, "18 stycznia 2027")  # the date of a pending change

    def test_wrap_up_text_follows_the_list_it_closes(self):
        import_official_text(self.official_text())
        page = self.client.get(reverse("laws:act", args=["pl", "DU/1997/209"])).content.decode()
        start = page.index('id="art_72-par_1-pt_3"')
        self.assertLess(page.index('id="art_72-par_1-pt_3-lit_a"', start), page.index("jeżeli są wymagane; świadectwa zgodności", start))

    def test_act_published_only_as_a_scan_says_so(self):
        with mock.patch.object(sejm_api, "load_act", side_effect=sejm_api.TextUnavailable("scan")):
            page = self.client.post(reverse("laws:load", args=["pl", "DU/1997/209"]), follow=True)
        self.assertContains(page, "tylko jako skan")

    def test_pending_changes_flag_the_provisions_they_touch(self):
        import_official_text(self.official_text())
        flagged = set(ProvisionText.objects.filter(has_pending_change=True).values_list("provision__address", flat=True))
        # ust. 1b is new, so art. 53 carries the flag; art. 72a has no parent to carry it.
        self.assertEqual(flagged, {"art_53", "art_53/par_1/pt_12", "art_53/par_1a", "art_72"})

    def test_new_pending_change_without_new_wording_updates_the_version(self):
        text = self.official_text()
        pending, text.pending = text.pending, []
        import_official_text(text)
        text.pending = pending
        report = import_official_text(text)
        self.assertFalse(report.is_new_version)
        self.assertEqual(len(Act.objects.get(source_id="DU/1997/209").current_version.pending), len(pending))

    def test_a_text_that_shrank_suspiciously_is_refused(self):
        import_official_text(self.official_text())
        broken = self.official_text()
        broken.root.children = broken.root.children[:1]
        broken.root.children[0].children = []
        with self.assertRaises(SuspiciousText):
            import_official_text(broken)
        self.assertGreater(Act.objects.get(source_id="DU/1997/209").current_version.provision_texts.count(), 50)

    def test_update_law_fetches_only_what_is_missing_or_stale(self):
        """The guides cite none of these acts; pretend they cite one that nobody has opened."""
        import_official_text(self.official_text())  # DU/1997/209, up to date
        for position, act_type in [(207, "statute"), (208, "regulation")]:
            Act.objects.filter(source_id=f"DU/1997/{position}").update(act_type=act_type)
            act = Act.objects.get(source_id=f"DU/1997/{position}")
            ActVersion.objects.create(act=act, version_id="n", version_date="2026-07-08", label="n", source="nalegalu", content_hash="x")

        def outdated():
            with mock.patch.object(update_law, "load_guides") as guides:
                guides.return_value.law_refs.return_value = [LawRef("DU/1959/62", "art_9")]
                return update_law.Command()._outdated()

        self.assertEqual(outdated(), ["DU/1959/62", "DU/1997/207"])
        Act.objects.filter(source_id="DU/1997/209").update(source_changed_at="2027-01-02T08:00:00")
        self.assertEqual(outdated(), ["DU/1959/62", "DU/1997/207", "DU/1997/209"])

    def test_driving_tags_stay_out_of_other_acts(self):
        import_official_text(self.official_text())
        self.assertFalse(ProvisionTag.objects.exists())

    def test_load_act_uses_the_official_source(self):
        with mock.patch.object(sejm_api, "load_act", return_value=self.official_text()):
            self.assertEqual(load_act("DU/1997/209").version.source, "sejm")
