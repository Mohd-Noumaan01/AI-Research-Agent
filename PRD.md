# AI Research Agent product requirements

## Goal

Give an AI research editor a daily queue of developments with source links, supporting passages, and a brief suitable for review and handoff to a content writer.

## Users and workflow

The operator runs the service locally or deploys it with a shared access key. The reviewer starts research with an optional question and topic limit, or lets the daily schedule run. The reviewer uses the dashboard to inspect sources and evidence, approve or reject a topic, and undo the latest decision when needed. The existing main UI consumes approved research for Content and Publishing through the documented endpoints.

## Requirements and acceptance criteria

| Area | Acceptance criteria |
| --- | --- |
| Discovery | A blank brief runs broad AI discovery. A supplied brief reaches the pipeline and appears in run history. Discovery uses a configurable publication window with a 30-day default. Unknown dates retain their uncertainty. Known out-of-window, malformed, and future dates are excluded. |
| Deduplication | Canonical URLs prevent repeated inserts for URL variants with tracking parameters or fragments. The title check accounts for meaningful differences such as model versions. |
| Evidence | A topic earns **Source supported** only when a relevant primary HTML page is retrieved, the model suggests likely support, and its supporting passages are found verbatim after whitespace normalization. Weak matches, snippet-only analysis, and extraction fallbacks require review. |
| Editorial queue | Reviewers can search and filter the paginated queue, inspect source and confidence details, and approve or reject a record. Undo applies to the latest matching review event. Editorial status and evidence status remain independently visible. |
| Run operations | The operator can start a manual run, monitor progress, request cancellation, and inspect history. The service prevents overlapping runs. Cancellation preserves committed topics. A completed run with zero new topics is a valid outcome. |
| Handoff | Approved topics are available through the legacy topics endpoint and JSON or CSV export. Handoff data preserves the summary, key facts, source URLs, evidence, confidence, and review state. |

## Scope

The workflow ends when a human approves the research brief and it becomes available through the approved-data endpoints. The existing main UI owns any later content generation and publishing. Source support measures attribution to the retrieved page. Human review decides whether the evidence is sufficient for editorial use.

See [Architecture.md](Architecture.md) for the component and API boundaries and [CONTENT_AGENT_HANDOFF.md](CONTENT_AGENT_HANDOFF.md) for the export contract.
