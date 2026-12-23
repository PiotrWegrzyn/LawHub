from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from laws.library.build import build_library


class Command(BaseCommand):
    help = "Generate the law library (acts as Markdown, one file per article) from katalog.yaml and the books."

    def add_arguments(self, parser):
        parser.add_argument("library", nargs="?", default="biblioteka", help="library folder (default: biblioteka)")
        parser.add_argument("--nalegalu", default=settings.LAWHUB_NALEGALU, help="path to the nalegalu checkout")

    def handle(self, *args, library, nalegalu, **opts):
        if not nalegalu:
            raise CommandError("Pass --nalegalu or set LAWHUB_NALEGALU to a nalegalu checkout.")
        report = build_library(Path(library), Path(nalegalu).expanduser())
        for folder, act in report.acts.items():
            pending = f", {act.pending.total} oczekujących zmian" if act.pending and act.pending.total else ""
            self.stdout.write(f"{folder}: {act.articles} jedn.{pending}")
        self.stdout.write(self.style.SUCCESS(f"{len(report.acts)} aktów, księgi: {', '.join(report.books)}"))
