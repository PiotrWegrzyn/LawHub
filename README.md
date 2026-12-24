# LawHub

Polish law for ordinary people. Say what is happening in your life ("I'm buying
a car", "my child was born") and get a list of what to do, where and by when,
fitted to your family, job and car. Every step links to the provision it comes
from, so when the law changes we know which step to correct.

Underneath, laws are code: every act is versioned in git, addressed down to the
paragraph, and people can follow the topics that affect them.

The law comes from the Sejm's public API: a catalogue of every statute and
regulation in force, with texts fetched when somebody first opens an act.

## Quick start

```bash
python -m venv .venv && . .venv/bin/activate
pip install -e .
sudo apt-get install poppler-utils      # or: brew install poppler; reads the Sejm's PDFs

python manage.py migrate
python manage.py update_law             # catalogue + the acts the guides cite, about 2 minutes
python manage.py createsuperuser
uvicorn config.asgi:application --reload   # site + /mcp
```

Then open http://127.0.0.1:8000, sign up and pick a situation. `/admin/` shows
everything.

Run tests with `python manage.py test`.

## Layout

| App | What it owns |
|---|---|
| `guides` | life events: questions, steps and deadlines in YAML (`guides/content/`), the "about me" profile, checklists, and the check that every step still matches the law |
| `laws` | `Jurisdiction`, `Act`, `ActVersion`, `Provision`, `ProvisionText`; the import pipeline (`laws/services.py`), sources (`laws/sources/`), the law git repo writer (`laws/gitstore.py`) and the `update_law` command |
| `tags` | the topic tree (`Tag`), tags on provisions (`ProvisionTag`), the rule-based tagger and its rules (`tags/rules/pl_driving.yaml`) |
| `accounts` | signup and login, the questionnaire, `Profile` and `Subscription` |

`laws/domain/units.py` is framework-free: every source parses its format into
a tree of `Unit`s with stable addresses, and everything downstream (git,
database, tagger) only sees that tree. A new country means a new source
module, nothing else.

## Life-event guides

`guides/content/events/*.yaml` holds one guide per situation. A guide asks its
questions one tile at a time, skips what the profile already answers, and turns
the answers into steps. The format is described in `guides/content/__init__.py`;
a typo in a condition or a citation fails the tests.

```yaml
- id: pcc
  title: Zapłać podatek PCC
  when: {value: over}
  deadline: {days: 14, label: 14 dni od umowy}
  law: [DU/2000/959 art_7/par_1/pt_1/lit_a, DU/2000/959 art_10/par_1]
```

**Keeping steps true.** `checked.yaml` stores the wording of every cited
provision as it was when a person last compared it with the step. After
`update_law`, `python manage.py check_guides` lists the steps whose provision
now reads differently, was repealed, or has an adopted change with a future
date. People see the same warning on their list, and `/law-status/` shows both
wordings side by side. Correct the YAML, then run `check_guides --accept`: the
commit shows the change in the law next to the change in the advice.

The *Update law* workflow does this every morning and fails when a guide needs
attention.

## Where the law comes from

- **Statutes**: the unified text the Sejm Chancellery updates with every
  amendment. It is a PDF, so `laws/sources/sejm_text.py` rebuilds the structure
  from positions and type sizes. Compared with the official HTML of Prawo o
  ruchu drogowym, 96% of the units are found and 96% of those read the same;
  most of the rest are amendments the HTML doesn't have yet.
- **Changes to come**: the same PDF marks adopted amendments that aren't in
  force yet, with their date and the amending act. They are stored per version
  (`ActVersion.pending`) and shown next to the provision they change.
- **Regulations** have no unified text. We read the latest consolidated text
  and name the later amendments it doesn't include. Its annexes are left out,
  and the page says so.
- `update_law` refuses a text that shrank to less than half of the current one:
  that is a parsing or download error, not a change of the law.
- Acts published only as scans can't be opened; the page links to ISAP.

## Data model

- **Provision = stable identity** `(act, address)`, e.g. `(DU/1997/602, "art_81/par_6")`.
  Addresses come from structure (`art_81/par_6/pt_2/lit_a`) and stay the same
  across versions, so tags and subscriptions survive amendments. Chapters are
  not part of article addresses (article numbers are unique within an act);
  `Provision.parent` still follows the document tree so articles inherit
  their chapter's tags.
- **ProvisionText = wording in one ActVersion.** Comparing content hashes
  between versions yields exactly which provisions were added, removed or
  reworded; that drives notifications.
- **Tags are a tree of dotted slugs** (`transport.vehicles.inspection`). A
  parent tag is a category; following it covers everything below. Tags are
  stored where they match and inherited downward when read. Rule tags are
  recomputed on every import, manual and LLM tags are kept.
- **Subscription** targets exactly one tag, act or provision; questionnaire
  suggestions are marked `suggested` and regenerated when it is retaken.

## The law repository

The importer writes a **separate** git repo (`data/law-repo`, configurable via
`LAWHUB_LAW_REPO`):

```
pl/DU/1997/602/
    meta.json     act metadata and version
    text.md       readable text, one provision per line
    units.jsonl   one JSON object per provision (address, label, text, ...)
```

One commit per act version, dated with the version's legal date, so
`git log` is the act's legal history and diffs line up with legal units. Next
step: proposed changes go on branches and become pull requests; merging is
how a change lands.

## Configuration

| Variable | Default |
|---|---|
| `DATABASE_URL` | `sqlite:///data/lawhub.sqlite3` (use Postgres in production) |
| `DJANGO_DEBUG` | `1` |
| `DJANGO_SECRET_KEY` | dev key; required when `DJANGO_DEBUG=0` |
| `DJANGO_ALLOWED_HOSTS` | `localhost,127.0.0.1` |
| `LAWHUB_LAW_REPO` | `data/law-repo` |
| `LAWHUB_NALEGALU` | unset; path to a [nalegalu](https://github.com/nalegaluorg/nalegalu) checkout, only for `build_library` and `import_nalegalu` |

## Known limitations (beta)

- The guides were written from the provisions they cite, but no lawyer has
  reviewed them yet. Do that before opening the site to the public.
- Ages are counted from years of birth, so "under 18" is off by up to a year.
- Local law isn't in the database. Guides can only link to it (Kraków's clean
  transport zone).
- Full-text search covers acts that somebody has opened; the rest are found by
  title. On SQLite it is case-sensitive for Polish letters.
- Topic tags exist only for road traffic law, and the regex rules over-tag.
- Notifications are not sent yet; `ChangeReport` from the importer is the hook.

## Roadmap

1. More situations: buying a flat, starting a business, moving, losing a job.
2. Notifications by e-mail: a deadline is near, or the law behind your list changed.
3. Proposals as pull requests: Sejm bills (`api.sejm.gov.pl/sejm`) and amending
   acts open PRs against the law repo.
4. Local law (wojewódzkie dzienniki urzędowe, BIP), EU law, then other countries.

## Law library

`biblioteka/` holds the law itself as a browsable repository: one folder per
act, one Markdown file per article, books (`ksiegi/`) as curated tables of
contents over the acts, and topics in `tematy.yaml` files. The first book is
**Ruch drogowy** (18 acts). Rebuild it with
`python manage.py build_library biblioteka --nalegalu <nalegalu checkout>` and
load it into the database with `python manage.py import_library biblioteka`.
See `biblioteka/README.md`.

## Connect your AI (MCP)

Run the site with `uvicorn config.asgi:application`; it serves the MCP
endpoint at `/mcp` next to the website. Logged-in users find setup steps at
`/connect/`. Clients log in with OAuth (authorization code + PKCE via
django-oauth-toolkit, discovered through RFC 9728/8414 metadata, with dynamic
client registration). Tools: `find_act`, `get_provision`, `search_law`, `list_topics`,
`my_subscriptions`, `follow_topics`, `unfollow_topics`, `recent_changes`.
Set `LAWHUB_PUBLIC_URL` to the public https URL in production.

Private beta: `LAWHUB_PRIVATE=1` requires login on every page, and
`LAWHUB_SIGNUP_ALLOWLIST=a@x.com,b@y.com` limits who can sign up.

## Deployment

Cloud Run + Neon Postgres, provisioned with Terraform and deployed by GitHub
Actions on every push to `main`, with spending guards. Step-by-step:
[infra/README.md](infra/README.md).
