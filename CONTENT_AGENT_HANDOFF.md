# Research endpoints used by the existing main UI

The main UI owns the connection between Research, Content and Publishing. The
research service does not directly call the content service or require a new
content-agent URL, service key, delivery queue or copy/paste workflow.

## Existing API flow

1. The main UI reads topics through GET /topics or paginated GET /api/topics.
2. The human reviews the research and calls POST /topics/{topic_id}/approve.
3. The topic is available through GET /topics?status=Approved and GET /export.
4. The main UI uses its existing endpoint integration to pass approved information
   to Content. Content generation and Publishing remain outside this service.

The approval response retains topic_id, status, previous_status, and event_id.
Approval is an editorial decision, not proof that all facts are true.

## Content-ready fields

Existing export fields remain: title, published_date, summary, key_points,
primary_source_name, primary_source_url, secondary_source_name,
secondary_source_url and status.

Additional fields are evidence, confidence, confidence_reason and content_brief.
content_brief combines the summary, facts, writing angle/open questions when
available, source URLs, review state, evidence and writing constraints. The
original structured fields remain available. A strictly validated receiving
client may need to explicitly pick its supported fields.

GET /export returns approved records as JSON by default. GET /export?format=csv
returns the same selection as CSV. GET /api/topics/{topic_id}/brief is an optional
formatted-text endpoint, not a manual dashboard action. Research cards show the
summary, sources, evidence, Inspect, Approve and Reject.

The current main UI deployment was not available for end-to-end verification.
No remote main-UI, content-service or publishing-service configuration was changed.
