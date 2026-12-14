# Testing

Run from the repository root with the project virtual environment. The README identifies Python 3.14 as the validated environment. Use Node.js for the dashboard checks.

```powershell
.\venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\venv\Scripts\python.exe -B -m unittest discover -s tests -v
node tests/dashboard.test.js
```

The automated backend suite uses temporary SQLite databases and mocked provider calls. The default dashboard test uses a simulated browser environment.

## Regression coverage

| Test file | Checks |
| --- | --- |
| `tests/test_operations.py` | Startup, run overlap, cooldown, interrupted recovery, persistence, authentication, origin restrictions, pagination, review and undo, migrations, exports, and brief refresh. |
| `tests/test_cancellation.py` | Cooperative cancellation, stale run IDs, repeated requests, and persisted outcomes. |
| `tests/test_evidence.py` | HTML extraction and redirects, unresolved retrieval, fabricated quotations, primary source relevance, and fallback provenance. |
| `tests/test_primary_matching.py` | Reordered titles, model versions, lookalike domains, generic titles, and candidate ranking. |
| `tests/test_briefs.py` | Article and abstract cleanup, grounded fallback, handoff fields, and refresh behavior. |
| `tests/test_trace.py` | Existing traces, missing history, and unknown topic responses. |
| `tests/dashboard.test.js` | Assets, escaping, content cards, authentication, pagination, counts, and topic limits. |

## Environment-dependent checks

- Use the sample database setup in [README.md](README.md) to inspect desktop and mobile layouts, both themes, filters, pagination, and review actions.
- With Tavily and OpenRouter credentials in a test environment, run a narrow brief and inspect discovery, retrieval provenance, evidence labels, and provider failure reporting. Live calls may use provider quota.
- For PostgreSQL deployments, check initialization, exclusive worker ownership, duplicate prevention, review transactions, and backup restore against a disposable database.
- For public deployments, check HTTPS, allowed origins, authenticated reads and writes, readiness, and downloads through the actual proxy. For downstream integration, verify that the existing main UI consumes the approved export fields.
