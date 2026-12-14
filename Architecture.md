# AI Research Agent architecture

```mermaid
flowchart LR
  Reviewer[Browser dashboard] --> API[FastAPI]
  MainUI[Existing main UI] --> API
  Scheduler[APScheduler] --> Runs[Run coordinator]
  API --> Runs
  Runs --> Pipeline[Research pipeline]
  Pipeline --> Search[Tavily discovery and source matching]
  Pipeline --> Fetch[Approved HTTPS HTML retrieval]
  Pipeline --> Model[OpenRouter analysis]
  API --> DB[(SQLite or PostgreSQL)]
  Runs --> DB
  Pipeline --> DB
```

## Request and data flow

1. At startup, `main.py` acquires worker ownership, initializes storage, recovers interrupted runs, and starts the scheduler when enabled. SQLite uses an OS lock and PostgreSQL uses an advisory lock.
2. A manual, scheduled, or catch-up trigger enters the same run coordinator. The coordinator records an ID and progress in `research_runs`. Outcomes include `completed`, `partial`, `failed`, `cancelled`, and `interrupted`. Cancellation is cooperative at checkpoints.
3. `search.py` discovers candidates through Tavily. `processing.py` checks duplicates and seeks a relevant primary source, using the source rules in `sources.py`. `retrieval.py` extracts bounded article text from approved HTML pages.
4. `llm.py` prepares the brief and proposed passages through OpenRouter, with extractive fallback when analysis is unavailable. `processing.py` assigns evidence status and confidence using the analysis provenance, primary source relevance, and passage checks.
5. `database.py` stores the topic and its `agent_steps` trace in one transaction. `topic_keys` enforces canonical URL uniqueness. `review_events` records editorial changes and supports guarded undo.
6. The browser reads run status and topics through FastAPI. The existing main UI reads approved records from the research service and coordinates downstream handoff. `briefs.py` assembles the formatted handoff from stored data.

## API map

| Purpose | Routes |
| --- | --- |
| Run control and monitoring | `POST /api/research/run`, `POST /api/research/cancel`, `GET /api/research/progress`, `GET /api/research/runs`, `GET /api/schedule` |
| Topics and decisions | `GET /api/topics`, `GET /topics`, `POST /topics/{topic_id}/approve`, `POST /topics/{topic_id}/reject`, `POST /topics/{topic_id}/undo` |
| Handoff and diagnostics | `GET /export`, `GET /api/topics/{topic_id}/brief`, `POST /api/topics/{topic_id}/brief/refresh`, `GET /api/research/{topic_id}/trace` |
| Service checks | `GET /health` for liveness, `GET /ready` for database readiness |

The legacy `POST /run` shares the manual run path. The reviewed deployment uses one application worker. See [README.md](README.md) for setup and configuration and [Secuirty.md](Secuirty.md) for access controls.
