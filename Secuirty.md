# Security

## Access and deployment

- Bind local development to loopback. If `AGENT_API_TOKEN` is unset, protected routes restrict client addresses to loopback and the test client.
- Public mode requires a shared `AGENT_API_TOKEN` of at least 32 characters. Use a random token, terminate HTTPS at a trusted proxy, and set `ALLOWED_ORIGINS` to the exact frontend origins. Bearer authentication applies to research APIs, readiness, exports, and API documentation.
- The dashboard stores the access key in session storage. A token holder can read research data and change editorial decisions. The dashboard shell and `/health` are public.
- The app restricts browser write origins and supplies `nosniff`, a same-origin referrer policy, and no-store caching on protected responses that pass middleware checks.

## External data and output

- Tavily handles discovery queries. OpenRouter receives the prompts and selected source text used for query rewriting and analysis. Use briefs appropriate for processing by those providers.
- Retrieval checks the approved hostname and HTTPS scheme for each request, including redirects. It applies connect and read timeouts, caps response size, and accepts HTML article content. Review source allowlist changes with the redirect rules in mind.
- Model prompts instruct the model to ignore instructions in article content. The pipeline validates the provenance and grounding of proposed passages. These checks establish the presence of quoted text and leave interpretation to editorial review.
- Dashboard rendering escapes untrusted content. CSV export neutralizes formula-like cell values. Keep those controls in place when adding display or export fields.

## Data and credentials

Set provider keys, the shared token, and any database credentials through `.env` or deployment secrets. Use `.env.example` for placeholders. Treat the database, backups, logs, and exports as research data. Keep working databases and credentials out of version control. Use protected deployment storage and backups.

Authentication is shared across operators. Review events record status transitions and support undo. Individual operator identities are outside the current authentication model.
