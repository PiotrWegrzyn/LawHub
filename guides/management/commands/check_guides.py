from datetime import date

import yaml
from django.core.management.base import BaseCommand

from guides.content import load
from guides.law import CHECKED, checked_wording, resolve


class _ReadableDumper(yaml.SafeDumper):
    """One line per provision line, so a pull request shows exactly what changed in the law."""


_ReadableDumper.add_representer(
    str, lambda dumper, text: dumper.represent_scalar("tag:yaml.org,2002:str", text, style="|" if "\n" in text else None)
)


class Command(BaseCommand):
    help = (
        "Compare the law cited by the guides with the wording they were last checked against. "
        "Lists the steps to correct; with --accept, records today's wording as checked."
    )

    def add_arguments(self, parser):
        parser.add_argument("--accept", action="store_true", help="after reading the changes: store today's wording")

    def handle(self, *args, accept, **opts):
        content = load()
        basis = resolve(content.law_refs())
        for guide in content.guides:
            for step in guide.steps:
                for ref in dict.fromkeys([*step.law, *(r for note in step.notes for r in note.law)]):
                    self._report(f"{guide.slug} / {step.id}", basis[ref])

        problems = [b for b in basis.values() if not b.loaded or b.missing]
        stale = [b for b in basis.values() if b.changed or b.checked_text is None]
        if accept and not problems:
            self._store(basis)
            self.stdout.write(self.style.SUCCESS(f"{len(stale)} provisions recorded as checked in {CHECKED.name}."))
        elif problems or stale:
            self.stderr.write(self.style.ERROR(f"{len(problems)} provisions missing, {len(stale)} to check."))
            raise SystemExit(1)
        else:
            self.stdout.write(self.style.SUCCESS(f"All {len(basis)} provisions are as they were when last checked."))

    def _report(self, where, b):
        if not b.loaded:
            self.stdout.write(f"{where}: {b.ref}: act not loaded, run update_law")
        elif b.missing:
            self.stdout.write(self.style.ERROR(f"{where}: {b.citation} no longer exists"))
        elif b.checked_text is None:
            self.stdout.write(f"{where}: {b.citation} never checked")
        elif b.changed:
            self.stdout.write(self.style.WARNING(f"{where}: {b.citation} changed since {b.checked_on}"))
            self.stdout.write(f"  - {b.checked_text}\n  + {b.text}")
        for change in b.upcoming:
            self.stdout.write(f"{where}: {b.citation} will change on {change.in_force_from} ({change.amended_by})")

    def _store(self, basis):
        old, today = checked_wording(), date.today().isoformat()
        data = {
            str(b.ref): {
                "checked_on": today if b.changed or b.checked_text is None else old[str(b.ref)]["checked_on"],
                "text": b.text,
            }
            for b in sorted(basis.values(), key=lambda b: str(b.ref))
        }
        header = "# Written by `manage.py check_guides --accept`: the wording each guide was last checked against.\n"
        CHECKED.write_text(
            header + yaml.dump(data, Dumper=_ReadableDumper, allow_unicode=True, sort_keys=False, width=10**6),
            encoding="utf-8",
        )
        checked_wording.cache_clear()
