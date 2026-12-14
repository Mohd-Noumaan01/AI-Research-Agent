# Repository guidance for agents

## Where to work

| Change | Entry points |
| --- | --- |
| Dashboard, review, and export | `static/index.html`, `static/styles.css`, `static/app.js`, `main.py` |
| Search and source rules | `search.py`, `sources.py`, `retrieval.py` |
| Evidence and prompt behavior | `processing.py`, `llm.py`, `briefs.py`, `brief_refresh.py` |
| Storage and operations | `database.py`, `runs.py`, `scheduler.py`, `cancellation.py`, `config.py` |

## Project invariants

- Preserve the distinction between evidence status and editorial decisions. The pipeline assigns source support and the reviewer decides approval.
- Keep SQLite and PostgreSQL behavior aligned for persistence changes. Preserve atomic topic and trace writes, canonical URL uniqueness, review events, and stale-undo protection.
- Keep the single-worker ownership model and cancellation checkpoints when changing run coordination. Preserve committed topics when a run fails or is cancelled.
- Preserve legacy topic and export fields used by the main UI. Review [CONTENT_AGENT_HANDOFF.md](CONTENT_AGENT_HANDOFF.md) before changing API shapes or handoff fields.
- Treat retrieved text and model responses as untrusted. Keep source allowlisting, redirect validation, evidence matching, dashboard escaping, and CSV formula protection in place.
- Keep secrets, working databases, and operational artifacts out of commits. Use `.env.example` to document configuration.

Run the relevant mocked tests in [Testing.md](Testing.md) before handing off changes. The runtime prompts live in `llm.py`. [System prompt.md](System%20prompt.md) records the model contract.
