"""Source cleanup and a consistent, copyable content-agent handoff."""
import re
from html import unescape


def clean_source_text(text):
    text = unescape(re.sub(r"<[^>]+>", " ", text or ""))
    for pattern in (
        r"skip to (?:main content|navigation|footer)",
        r"content selection saved\.?", r"describe the issue below\s*:?",
        r"\(opens in a new window\)",
        r"(?:description:\s*)?license:\s*CC BY(?:-SA)?\s*[\d.]+(?:\s*arXiv:\S+)?",
    ):
        text = re.sub(pattern, " ", text, flags=re.I)
    # Remove whole UI/metadata lines, retaining article paragraphs.
    lines = [line.strip() for line in text.splitlines()]
    lines = [line for line in lines if not re.fullmatch(
        r"(?:log in|sign in|menu|try chatgpt|subscribe|accept cookies|description:|"
        r"submission history|download pdf|view pdf|report an issue|copyright.*|license:.*)", line, re.I)]
    return " ".join(" ".join(lines).split())


def is_usable_summary(summary):
    return isinstance(summary, str) and len(summary.strip()) >= 40 and not re.search(
        r"skip to main|content selection saved|describe the issue below|opens in a new window|license:\s*CC", summary, re.I)


def content_handoff(topic):
    summary = topic.get("summary") or ""
    if not is_usable_summary(summary):
        summary = "A clean summary is unavailable. Refresh the brief before passing it to the content agent."
    status = topic.get("status")
    decision = status if status in {"Approved", "Rejected"} else "Pending"
    evidence_status = topic.get("evidence_status") or ("Source supported" if status == "Verified" else "Needs verification")
    sources = []
    for role in ("primary", "secondary"):
        url = topic.get(f"{role}_source_url")
        if url:
            sources.append(f"- {role.title()}: {topic.get(f'{role}_source_name') or 'Source'} — {url}")
    if not sources and topic.get("source_url"):
        sources.append(f"- Discovery source: {topic['source_url']}")
    return "\n\n".join([
        f"CONTENT BRIEF\nTopic: {topic.get('title', 'Untitled')}\nPublication date: {topic.get('published_date') or 'Not established'}",
        "SUMMARY\n" + summary,
        "FACTS, ANGLE AND OPEN QUESTIONS\n" + (topic.get("key_points") or "Not recorded; review the original source."),
        "SOURCES\n" + ("\n".join(sources) or "No sources recorded."),
        f"REVIEW AND EVIDENCE\nEditorial status: {decision}. Evidence status: {evidence_status}. "
        f"Confidence: {topic.get('confidence') or 'unknown'}.\n"
        + (topic.get("confidence_reason") or "Evidence has not been assessed.") + "\n"
        + (topic.get("evidence") or "No supporting passages recorded."),
        "CONTENT AGENT INSTRUCTIONS\nUse the summary as a starting brief, not as proof. Attribute claims to the linked publisher. "
        "Preserve exact numbers and their conditions. Separate reported facts from suggested angles. "
        "Do not invent dates, availability, performance claims, quotes, or independent validation. "
        "Resolve open questions with the human reviewer before publication.",
    ])
