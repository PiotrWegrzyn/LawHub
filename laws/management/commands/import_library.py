from pathlib import Path

from django.core.management.base import BaseCommand

from laws.library.reader import read_act
from laws.services import import_act_text


class Command(BaseCommand):
    help = "Import acts from the law library into the database (the library is the source of truth)."

    def add_arguments(self, parser):
        parser.add_argument("library", nargs="?", default="biblioteka", help="library folder (default: biblioteka)")

    def handle(self, *args, library, **opts):
        for folder in sorted((Path(library) / "akty").iterdir()):
            if not (folder / "akt.yaml").exists():
                continue
            report = import_act_text(read_act(folder), source="biblioteka")
            status = "imported" if report.is_new_version else "unchanged"
            self.stdout.write(f"{folder.name}: {status}")
