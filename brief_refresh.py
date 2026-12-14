"""Refresh an existing record from its source without repeating discovery."""
from retrieval import fetch_article, grounded_claims
from search import primary_title_relevance
from llm import analyze_topic
from sources import get_source, is_primary


def refresh_analysis(topic):
    primary_url = topic.get("primary_source_url")
    url = primary_url or topic.get("source_url") or topic.get("secondary_source_url")
    if not url:
        raise ValueError("This record has no source URL")
    page = fetch_article(url)
    if page.get("error"):
        raise ValueError("Could not refresh the source: " + page["error"])
    if primary_url and not is_primary(page["url"]):
        raise ValueError("The primary source redirected to a non-primary publisher")
    relevant = primary_title_relevance(topic["title"], page.get("title", "")) > 0
    if not relevant:
        raise ValueError("The retrieved page does not match this topic; review its source URL")
    source = get_source(page["url"])
    name = source["name"] if source else "Source publisher"
    analysis = analyze_topic(topic["title"], page["text"], name)
    passages = grounded_claims(analysis.get("claims"), page["text"]) if primary_url else []
    supported = bool(passages and analysis.get("analysis_method") == "llm" and analysis.get("suggested_status") == "Likely Supported")
    return {
        "summary": analysis["summary"], "key_points": analysis["key_points"],
        "evidence": f"Analysis method: {analysis.get('analysis_method', 'unknown')}. Source: {page['url']}. Retrieved: {page['fetched_at']}. "
                    + ("Source-matched passages: " + " | ".join(passages) if passages else "Supporting passages have not been verified.")
                    + " Independent corroboration has not been checked.",
        "confidence": "medium" if supported else "low",
        "confidence_reason": "Quoted claims match retrieved primary text." if supported else "Source text extracted; claim support requires human review.",
        # Reapproval is required after a brief changes.
        "status": "Verified" if supported else "Needs Verification",
    }
