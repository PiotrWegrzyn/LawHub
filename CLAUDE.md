# LawHub – notes for Claude Code

Django 6 project. Laws are versioned in git, tagged per provision, and users
follow tags; their own AI can connect over MCP. See README.md for the model.

## Commands
- Tests: `python manage.py test` (Django test runner, not pytest)
- Load / refresh the law from the Sejm: `python manage.py update_law` (needs `pdftohtml` from poppler-utils)
- Do the guides still match the law: `python manage.py check_guides` (`--accept` after reading the changes)
- Run site + MCP: `uvicorn config.asgi:application --reload` (`runserver` serves the site but not `/mcp`)

## Life-event guides (`guides/`)
- Content is YAML in `guides/content/`: `events/*.yaml` (guides), `profile.yaml` ("about me"), `acts.yaml` (short act
  names). Format and `when` conditions: `guides/content/__init__.py`. The loader rejects unknown questions, options and acts.
- Every step cites provisions (`DU/2000/959 art_10/par_1`). Read the wording in the database before writing a step;
  don't write law from memory, amounts and deadlines change. Then `check_guides --accept` records it in `checked.yaml`
  (generated, never edit by hand).
- Texts are plain Polish, second person, without gendered forms ("Masz dzieci", not "Jesteś ojcem/matką").
- Steps are computed on every request, never stored; `Checklist` keeps answers and ticks only.
- Profile facts are private data about families: years of birth only, everything skippable and erasable.

## Law library (`biblioteka/`)
- Acts as Markdown: one folder per act, one file per article (`art-0081.md`, regulations `par-0001.md`).
  Folder READMEs list their contents in order and are the reader's order manifest.
- Hand-edited: `biblioteka/katalog.yaml` (acts) and `biblioteka/ksiegi/*/ksiega.yaml` (books). Everything under
  `biblioteka/akty/` is generated: `python manage.py build_library biblioteka --nalegalu <checkout>`.
- `laws/library/`: `writer.py` and `reader.py` must round-trip (tests check it on fixtures; rebuild + compare on real acts
  after changing either). `import_library` loads the library into the database.
- nalegalu texts carry "[replaced]" / "<future>" markers; `load_act(variant="current"|"future")` resolves them.
  The library holds today's text; the difference is listed per act as pending changes (future PRs).

## Layout
- `laws/domain/units.py`: framework-free `Unit` tree; every source parses into it. Keep Django out of it.
- `laws/sources/`: `sejm_api.py` (catalogue, texts), `sejm_text.py` (unified PDF and HTML -> units), `nalegalu.py`
  (Markdown dialect both use, and the library's source).
- `laws/services.py`: import pipeline (catalogue, git commit, DB rows, pending changes, rule tags, change report).
- `Act` rows without a version are catalogue entries; `/acts/.../load/` fetches the text on demand.
- `tags/rules/pl_driving.yaml`: tag tree, regex rules and questionnaire; questions are YAML, not code.
- `connect/`: MCP server (`mcp_server.py`, MCP Python SDK v2: `MCPServer`, not `FastMCP`) and OAuth glue
  for MCP clients (RFC 8414 metadata, RFC 7591 registration) on top of django-oauth-toolkit.
- `config/asgi.py` routes `/mcp` and `/.well-known/oauth-protected-resource*` to the MCP app, the rest to Django.

## Conventions
- Provision addresses (`art_81/par_6`) must stay stable across versions; tags and subscriptions hang off them.
- UI text is Polish; code, comments and commits are English.
- MCP tools call the ORM through `sync_to_async`; tests call the sync `_impl` functions directly
  (sync_to_async's second connection can't see a TestCase transaction on SQLite).

## Deployment
- `infra/`: Terraform for Cloud Run, Secret Manager, Artifact Registry, Workload Identity Federation and the
  billing kill switch. Terraform owns config; the deploy workflow only swaps the image (`ignore_changes` on image).
- Workflows: `ci.yml` (tests on Postgres 18, like Neon), `deploy.yml` (main only), `import-data.yml` (*Update law*, daily),
  `backup.yml` (encrypted: the repo is public, so are its artifacts; never upload a plain dump).
- Cloud Run must stay at max 1 instance / min 0 (cost guard). Don't add Cloud SQL or load balancers without asking.
