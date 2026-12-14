# Research Agent

A research workspace for discovering developments, following primary sources,
checking supporting passages, and recording editorial decisions. The interface
centres on a review queue, evidence drawers, and run history.

## Run locally

Use Python 3.14 (the validated environment) and one application worker. Other Python versions have not been validated. The process owns the scheduler and pipeline; extra workers
are rejected using an OS lock for SQLite or an advisory lock for PostgreSQL.

```powershell
python -m venv venv
.\venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
# Edit .env with your own keys and model.
.\venv\Scripts\python.exe -m uvicorn main:app --host 127.0.0.1 --port 8000
```

Open http://127.0.0.1:8000. Existing `.env` files should be edited, not overwritten.
Paths resolve relative to the project directory. Missing search credentials
produce a failed run with diagnostics. Missing model credentials or an empty
model setting produce clearly labelled extraction fallbacks requiring review.

## Research and review

In Research settings, enter an optional research question and a topic limit. A blank question uses broad AI discovery. The dashboard shows search and model configuration before a run. Run history retains the question and opens the topics saved by that run. Discovery uses a rolling
publication window (`LOOKBACK_DAYS`, default 30). Unknown dates remain unknown;
future or malformed publication dates are rejected. arXiv IDs supply month
precision only. Candidates are sorted by available publication date after
deduplication. Normalized URLs remove fragments and common tracking parameters;
the database enforces their uniqueness for new records.

The Source supported label corresponds to the internal `Verified` status. It
requires a retrieved primary HTML page whose final URL belongs to a primary
publisher, conservative headline relevance, and
verbatim model-selected claim passages found in that page. This establishes
source support, not scientific replication or proof that the summary is correct.
PDFs, blocked pages, JavaScript-only pages, and uncertain matches require manual
review. Summaries may still use discovery snippets when retrieval fails, and are
labelled accordingly. Existing records are not retroactively reverified.

Approve or reject a topic after inspecting its evidence. Undo reverses the latest
recorded decision; a later decision prevents stale undo requests. Approvals mean
editorial acceptance, not automatic fact verification. Editorial decisions and evidence status appear together in the inbox, reader and exports. Approved records can be
exported as JSON or CSV. CSV formula-like cells are escaped for spreadsheet use.

### Handoff to a content agent

New briefs describe who did what, the stated use case, reported results and
limitations. Key points include a suggested writing angle and open questions.
Article extraction prefers the main body or arXiv abstract over page navigation.
When model analysis is unavailable, a deduplicated extractive fallback is labelled
for review and makes no verification claims.

The existing main UI coordinates Research, Content and Publishing through their
endpoints. This research service does not create a separate agent-to-agent
connection or require content-service credentials. Approval makes a topic
available through `GET /topics?status=Approved` and `GET /export` (Approved by
default). Summary, key facts, sources, evidence and review status remain available
for the main UI's existing content-agent handoff. No copy/refresh or execution-trace
buttons are shown on research cards. See [CONTENT_AGENT_HANDOFF.md](CONTENT_AGENT_HANDOFF.md)
for the research endpoints and their backward-compatible export fields.

## Runs and scheduling

The monitor displays the actual timezone, configured daily time, next execution,
catch-up setting, and recent runs. A completed run with no new articles still
counts as a run. Interrupted runs are marked on the next startup. A failed or
partial run exposes failure details; start a new run to retry discovery, with
previously saved URLs skipped. The manual cooldown defaults to 60 seconds.
Each Tavily search retries once on a timeout, connection failure, or selected
server error.

Run states: `running`, `completed`, `partial`, `failed`, `cancelled`, `interrupted`. Run IDs link
saved topic steps to their run. Progress snapshots and final outcomes persist in
`research_runs`. An article and its trace commit together. Missing historical
traces are explicitly unavailable rather than reconstructed. Execution traces
remain available through the authenticated backend API for troubleshooting;
topic cards show the content brief, evidence, sources and review actions.

Keep this process running for scheduled work. Catch-up starts when no run has
been recorded in 24 hours, when both scheduling and catch-up are enabled.

## Access and deployment

Local mode accepts loopback API clients only. To expose it through a host or
reverse proxy, set `DEPLOYMENT_MODE=public`, choose a random `AGENT_API_TOKEN` of
at least 32 characters, and list the public origin in `ALLOWED_ORIGINS`. Serve
through HTTPS. Enter that key using Access key → Connect in the dashboard. It is
stored for the browser tab's session and sent as a bearer header, including for
exports. API docs and research data require the key too. `/health` is a public
liveness check; authenticated `/ready` checks database availability.

On Render, set these variables under the web service’s **Environment** tab.

| Variable | Value |
| --- | --- |
| `DEPLOYMENT_MODE` | `public` |
| `AGENT_API_TOKEN` | A private random token of at least 32 characters |
| `ALLOWED_ORIGINS` | The service’s exact HTTPS origin from the Render dashboard, without a trailing slash. If a separate frontend also calls this API, add its origin with a comma. |

Choose **Save and deploy** to apply the variables to the current build. Open the
deployed dashboard and enter `AGENT_API_TOKEN` under **Access key → Connect**.
Anyone with the token can run research and change review decisions.

Use a trusted proxy configuration. This is a single-owner application with one
shared access key, not a multi-user account system. SQLite is for one host;
PostgreSQL supports exclusive worker ownership across hosts. Database URLs fail
clearly if their driver is missing. Configure PostgreSQL backups with your host.

```powershell
.\venv\Scripts\python.exe -m pip install -r requirements-postgres.txt
```

SQLite schema upgrades are idempotent and create a backup under `backups/` before
upgrading an existing pre-v3 database. Historical duplicate rows are preserved;
the normalized key table prevents new duplicate inserts. Keep backups before
deployments. Do not commit credentials or working databases.

## Development and validation

```powershell
.\venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\venv\Scripts\python.exe -B -m unittest discover -s tests -v
node tests/dashboard.test.js
```

Tests use temporary SQLite databases and mocked retrieval/model/search services;
they consume no provider credits. The labelled matching cases cover unrelated
results, reordered headlines, generic language, model versions, and domain
lookalikes. They are a small regression set, not an estimate of real-world
verification accuracy. Live provider compatibility, PostgreSQL integration, and
additional deployment-specific checks require their respective environments. The
local dashboard was also checked in headless Edge at desktop and mobile widths,
in dark and light themes, including filters, pagination, inspection and navigation.

`static/index.html`, `static/styles.css`, and `static/app.js` contain the active
dashboard. An earlier duplicate dashboard and the unused database-dump script
have been removed. `config.py` validates settings,
`retrieval.py` handles page retrieval, `runs.py` owns run history and worker
ownership, and `database.py` owns storage and review transactions.

To try sample records without altering your research database:

```powershell
.\venv\Scripts\python.exe -m scripts.sample_data
$env:SQLITE_PATH = "sample.db"
$env:DATABASE_URL = ""
$env:SCHEDULER_ENABLED = "false"
.\venv\Scripts\python.exe -m uvicorn main:app --host 127.0.0.1 --port 8000
```
