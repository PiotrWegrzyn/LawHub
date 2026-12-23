import tempfile
from pathlib import Path

import yaml
from django.core.management import call_command
from django.test import SimpleTestCase, TestCase, override_settings

from laws.domain.units import Unit
from laws.library.build import build_library
from laws.library.markdown import escape, parse_article, render_article, unescape
from laws.library.paths import container_dir, number_key, provision_file
from laws.library.reader import read_act
from laws.models import Act
from laws.sources import nalegalu

FIXTURES = Path(__file__).parent / "fixtures" / "nalegalu"


def signature(text):
    return [(u.address, u.kind, u.number, u.label, u.heading or None, u.text, u.tail) for u, _ in text.root.walk()][1:]


class PathsTests(SimpleTestCase):
    def test_number_keys_sort_in_document_order(self):
        self.assertEqual(number_key("81", 4), "0081")
        self.assertEqual(number_key("81a", 4), "0081a")
        self.assertEqual(number_key("XI", 2), "11")
        self.assertEqual(number_key("10¹", 4), "0010-1")
        self.assertEqual(number_key("ogólna", 2), "ogolna")
        keys = [number_key(n, 4) for n in ["2", "10", "1a", "1", "1aa", "1b"]]
        self.assertEqual(sorted(keys), ["0001", "0001a", "0001aa", "0001b", "0002", "0010"])

    def test_names(self):
        chapter = Unit("chapter", "XI", "Rozdział XI", heading="Wykroczenia przeciwko bezpieczeństwu i porządkowi w komunikacji")
        self.assertEqual(container_dir(chapter), "rozdzial-11-wykroczenia-przeciwko-bezpieczenstwu-i")
        self.assertEqual(provision_file(Unit("article", "5", "§ 5.")), "par-0005.md")
        self.assertEqual(provision_file(Unit("article", "81b", "Art. 81b.")), "art-0081b.md")


class MarkdownTests(SimpleTestCase):
    def test_escape_round_trip(self):
        for text in ["1) zaczyna się jak lista", "- myślnik", "# hash", "a*b_c [x] <y> `z` \\ koniec", "| tabela"]:
            self.assertEqual(unescape(escape(text)), text)

    def test_article_round_trip(self):
        article = Unit("article", "7", "Art. 7.", text="Wstęp do artykułu z <nawiasem>:", children=[
            Unit("paragraph", "1", "1.", text="Ustęp pierwszy.", children=[
                Unit("point", "1", "1)", text="punkt", children=[
                    Unit("letter", "a", "a)", text="litera", children=[Unit("indent", None, "–", text="tiret")]),
                ]),
                Unit("point", "2", "2)", text="drugi punkt"),
            ]),
            Unit("paragraph", "2", "§ 2.", text="Paragraf w kodeksie."),
        ])
        parsed = parse_article(render_article(article))
        flat = lambda u: [(x.kind, x.number, x.label, x.text) for x, _ in u.walk()]  # noqa: E731
        self.assertEqual(flat(parsed), flat(article))


class VariantTests(SimpleTestCase):
    def setUp(self):
        self.dir = nalegalu.find_act_dir(FIXTURES, "DU/2099/3")

    def units(self, variant):
        return {u.address: u for u, _ in nalegalu.load_act(self.dir, variant).root.walk()}

    def test_current_text_drops_future_wording(self):
        now = self.units("current")
        self.assertEqual(now["art_1/par_1"].text, "Dopuszczalna prędkość ciągnika wynosi 30 km/h.")
        self.assertEqual(now["art_1/par_2/pt_2"].text, "po trawniku.")
        self.assertNotIn("art_1/par_3", now)

    def test_future_text_adds_glued_unit_without_closing_marker(self):
        later = self.units("future")
        self.assertEqual(later["art_1/par_1"].text, "Dopuszczalna prędkość ciągnika wynosi 40 km/h.")
        self.assertEqual(later["art_1/par_3"].text, "Zabrania się driftu:")
        self.assertEqual(later["art_1/par_3/pt_2"].text, "na parkingu.")

    def test_annex_and_container_text(self):
        now = self.units("current")
        self.assertEqual(now["zal_1"].label, "Załącznik nr 1")
        self.assertEqual(now["zal_1"].text, "Wniosek o * coś\n1) Imię ........")
        self.assertEqual(now["div_II"].text, "**Art. 3–5.** (pominięte)")


class BuildLibraryTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.library = Path(self.tmp.name)
        (self.library / "ksiegi" / "testowa").mkdir(parents=True)
        (self.library / "katalog.yaml").write_text(yaml.safe_dump({"akty": {
            "prawo-testowe": {"eli": "DU/2099/1", "tytul": "Prawo testowe"},
            "zmiany-testowe": {"eli": "DU/2099/3", "tytul": "Zmiany testowe"},
            "rozporzadzenie-testowe": {"eli": "DU/2099/2", "tytul": "Rozporządzenie testowe"},
        }}, allow_unicode=True), encoding="utf-8")
        (self.library / "ksiegi" / "testowa" / "ksiega.yaml").write_text(yaml.safe_dump({
            "tytul": "Testowa",
            "czesci": [
                {"tytul": "Ustawy", "akty": [{"akt": "prawo-testowe", "zakres": ["Rozdział 1 Badania"]}, {"akt": "zmiany-testowe"}]},
                {"tytul": "Rozporządzenia", "akty": [{"akt": "rozporzadzenie-testowe"}]},
            ],
        }, allow_unicode=True), encoding="utf-8")
        self.report = build_library(self.library, FIXTURES)

    def test_acts_round_trip(self):
        for folder, eli in [("prawo-testowe", "DU/2099/1"), ("zmiany-testowe", "DU/2099/3"), ("rozporzadzenie-testowe", "DU/2099/2")]:
            with self.subTest(folder=folder):
                source = nalegalu.load_act(nalegalu.find_act_dir(FIXTURES, eli), "current")
                self.assertEqual(signature(read_act(self.library / "akty" / folder)), signature(source))

    def test_layout_and_tables_of_contents(self):
        act = self.library / "akty" / "prawo-testowe"
        self.assertTrue((act / "dzial-01-przepisy-ogolne" / "rozdzial-01-badania-techniczne" / "art-0002.md").exists())
        self.assertTrue((self.library / "akty" / "rozporzadzenie-testowe" / "par-0002.md").exists())
        book = (self.library / "ksiegi" / "testowa" / "README.md").read_text(encoding="utf-8")
        self.assertIn("(../../akty/prawo-testowe/dzial-01-przepisy-ogolne/rozdzial-01-badania-techniczne/)", book)
        self.assertIn("Zmiany oczekujące na wejście w życie", book)
        tags = yaml.safe_load((act / "tematy.yaml").read_text(encoding="utf-8"))
        self.assertIn("transport.vehicles.inspection", tags["art_2/par_1"])

    def test_pending_changes(self):
        pending = self.report.acts["zmiany-testowe"].pending
        self.assertEqual(pending.modified, ["art_1/par_1"])
        self.assertEqual(pending.added, ["art_1/par_3", "art_1/par_3/pt_1", "art_1/par_3/pt_2"])

    def test_import_library_into_database(self):
        with override_settings(LAWHUB_LAW_REPO=self.library / ".law-repo"):
            call_command("import_library", str(self.library), stdout=open("/dev/null", "w"))
        act = Act.objects.get(source_id="DU/2099/3")
        self.assertEqual(act.title, "Ustawa z dnia 3 stycznia 2099 r. - Prawo o testowych zmianach")
        self.assertTrue(act.provisions.filter(address="art_1/par_2/pt_2").exists())
