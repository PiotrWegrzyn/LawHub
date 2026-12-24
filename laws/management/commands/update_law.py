from concurrent.futures import ProcessPoolExecutor, as_completed
from multiprocessing import get_context

from django.core.management.base import BaseCommand

from guides.content import load as load_guides
from laws.models import Act
from laws.services import import_official_text, sync_catalogue
from laws.sources import sejm_api


class Command(BaseCommand):
    help = (
        "Bring the law up to date from the Sejm: refresh the catalogue of acts in force, then fetch the texts "
        "that are missing or stale (acts the guides cite, plus every act somebody has already opened)."
    )

    def add_arguments(self, parser):
        parser.add_argument("eli", nargs="*", help='only these acts, e.g. "DU/1964/16"')
        parser.add_argument("--skip-catalogue", action="store_true", help="don't refresh the list of acts")

    def handle(self, *args, **opts):
        if not opts["skip_catalogue"]:
            count = sync_catalogue(sejm_api.iter_catalogue())
            self.stdout.write(f"catalogue: {count} acts in force")

        failed = 0
        # Fetching and parsing happen in worker processes, the database is written here.
        # "spawn" keeps the workers from inheriting our database connection.
        with ProcessPoolExecutor(max_workers=4, mp_context=get_context("spawn")) as pool:
            jobs = {pool.submit(sejm_api.load_act, eli): eli for eli in opts["eli"] or self._outdated()}
            for job in as_completed(jobs):
                eli = jobs[job]
                try:
                    report = import_official_text(job.result())
                except Exception as exc:  # one broken act must not stop the others
                    failed += 1
                    self.stderr.write(self.style.ERROR(f"{eli}: {type(exc).__name__}: {exc}"))
                    continue
                changes = f"+{len(report.added)} -{len(report.removed)} ~{len(report.modified)}" if report.is_new_version else "unchanged"
                self.stdout.write(f"{eli}: {report.version.label} ({changes}; {len(report.version.pending)} pending)")
        if failed:
            raise SystemExit(1)

    def _outdated(self) -> list[str]:
        """Acts to fetch: cited but missing, changed at the source, or statutes still from nalegalu.

        Regulations from nalegalu stay: their official HTML leaves annexes out.
        """
        cited = {ref.act for ref in load_guides().law_refs()}
        current = {
            act.source_id: act.versions.filter(is_current=True).select_related("act").first()
            for act in Act.objects.filter(jurisdiction__code="pl", versions__is_current=True).distinct()
        }
        changed_at = dict(Act.objects.filter(jurisdiction__code="pl", source_id__in={*cited, *current}).values_list("source_id", "source_changed_at"))
        return sorted(
            eli
            for eli in {*cited, *current}
            if not (version := current.get(eli))
            or (version.source == sejm_api.SOURCE_NAME and version.source_changed_at != changed_at[eli])
            or (version.source != sejm_api.SOURCE_NAME and version.act.act_type in {Act.ActType.STATUTE, Act.ActType.CODE})
        )
