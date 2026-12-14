import cancellation
import os
from datetime import datetime, timezone
import uuid
from difflib import SequenceMatcher
from typing import Dict, Any, List, Optional, Callable

from database import init_db, add_topic, get_topics, url_exists, add_agent_steps_batch
from search import run_all_searches, find_primary_source, primary_title_relevance, get_search_errors, parse_and_validate_date
from retrieval import fetch_article, grounded_claims
from llm import (
    analyze_topic,
    extract_fallback_analysis,
    rewrite_query_for_primary_source,
)
from sources import (
    is_allowed,
    is_primary,
    get_source,
    official_primary_domains,
    extract_outbound_primary_urls,
    primary_domains,
)

# Configurable retries and safety caps
MAX_PRIMARY_RETRIES = int(os.getenv("MAX_PRIMARY_RETRIES", "2"))
MAX_EXTRA_SEARCHES_PER_RUN = int(os.getenv("MAX_EXTRA_SEARCHES_PER_RUN", "15"))

# Global step reporter callback hook
_progress_callback: Optional[Callable[..., None]] = None


def register_step_callback(cb: Optional[Callable[..., None]]) -> None:
    """Registers a callback function to report progress steps, details, and live counts."""
    global _progress_callback
    _progress_callback = cb


def report_progress(
    step: Optional[int] = None,
    detail: Optional[str] = None,
    counts_update: Optional[Dict[str, Any]] = None,
    active_source: Optional[str] = None,
) -> None:
    """Helper to notify registered progress observer of step transitions and live metrics."""
    cancellation.check()
    if _progress_callback is not None:
        try:
            _progress_callback(
                step=step,
                detail=detail,
                counts_update=counts_update,
                active_source=active_source,
            )
        except TypeError:
            if step is not None:
                _progress_callback(step)
        except Exception as e:
            print(f"[Progress] Failed to invoke progress callback: {e}")


def set_step(step_index: int, detail: Optional[str] = None) -> None:
    """Helper to notify registered progress observer of step transitions."""
    report_progress(step=step_index, detail=detail)


def get_source_chip_name(name_or_url: str) -> Optional[str]:
    """Maps domain or source name to one of the 11 approved dashboard chips."""
    val = (name_or_url or "").lower()
    if "openai" in val:
        return "OpenAI"
    if "deepmind" in val:
        return "DeepMind"
    if "anthropic" in val:
        return "Anthropic"
    if "huggingface" in val or "hugging face" in val:
        return "Hugging Face Papers"
    if "arxiv" in val:
        return "arXiv"
    if "techcrunch" in val:
        return "TechCrunch"
    if "theverge" in val or "the verge" in val:
        return "The Verge"
    if "wired" in val:
        return "WIRED"
    if "stanford" in val or "hai.stanford" in val:
        return "Stanford AI Index"
    if "rundown" in val or "tldr" in val:
        return "The Rundown / TLDR AI"
    if "news.google" in val or "google news" in val:
        return "Google News"
    return None


def clean_snippet_text(text: str) -> str:
    """Cleans raw web snippet text by stripping markdown headers, nav artifacts, and excess symbols."""
    if not text:
        return "No content available."
    import re
    # Strip HTML tags
    cleaned = re.sub(r"<[^>]+>", " ", text)
    # Strip Markdown table rows
    cleaned = re.sub(r"\|[^\n]+\|", " ", cleaned)
    # Strip markdown headers (#, ##, ###)
    cleaned = re.sub(r"#+\s*", "", cleaned)
    # Strip markdown bold/italic markers (*, _, ~, `) without stripping currency symbols
    cleaned = re.sub(r"[*_~`]{1,3}", "", cleaned)
    # Remove image captions and metadata labels
    cleaned = re.sub(r"Image\s*\d+:?[^\n]*", " ", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"Author\s+[A-Za-z0-9_\-]+", " ", cleaned, flags=re.IGNORECASE)

    # Common navigation, footer, login, and UI button phrases
    nav_patterns = [
        r"\bskip to (?:main content|footer|navigation)\b",
        r"\blog in\s*try (?:chatgpt|claude)\b[^\n]*",
        r"\btry (?:chatgpt|claude)\b[^\n]*",
        r"\(opens in a new window\)",
        r"\b(?:view all|keep reading|read more|back to top)\b",
        r"\b(?:researchrelease|feature requests|comments:|subjects:|cite as:|submission history|from:)\b",
    ]
    for pattern in nav_patterns:
        cleaned = re.sub(pattern, " ", cleaned, flags=re.IGNORECASE)

    # Remove divider rows (---, ===, ___)
    cleaned = re.sub(r"[-=—_]{2,}\s*", " ", cleaned)

    # Filter standalone leading navigation words
    nav_words = {"research", "products", "business", "developers", "company", "foundation", "societal impacts", "global affairs", "login", "menu"}
    words = cleaned.split()
    while words and words[0].lower() in nav_words:
        words.pop(0)

    # Normalize whitespaces
    cleaned = " ".join(words)
    cleaned = " ".join(cleaned.split())
    if len(cleaned) > 380:
        cut = cleaned[:380]
        last_punct = max(cut.rfind("."), cut.rfind("!"), cut.rfind("?"))
        if last_punct > 120:
            cleaned = cut[:last_punct + 1]
        else:
            cleaned = cut.rstrip() + "..."
    return cleaned or "No content available."


# Helper to check title similarity against already known titles
def is_title_duplicate(title: str, existing_titles: List[str], threshold: float = 0.72) -> bool:
    """Returns True if the title is duplicate or shares substantial token overlap with an existing title."""
    import re
    identifiers = lambda value: set(re.findall(r"[a-z]+[-.]?\d+(?:[.-]\d+)*", value.lower()))
    title_ids = identifiers(title)
    title_clean = re.sub(r"[^a-z0-9\s]", "", title.strip().lower())
    words_title = set(title_clean.split())

    for existing in existing_titles:
        existing_ids = identifiers(existing)
        if title_ids and existing_ids and title_ids != existing_ids:
            continue
        ext_clean = re.sub(r"[^a-z0-9\s]", "", existing.strip().lower())
        words_ext = set(ext_clean.split())

        # Exact normalized match
        if title_clean == ext_clean:
            return True

        # String similarity ratio
        similarity = SequenceMatcher(None, title_clean, ext_clean).ratio()
        if similarity > threshold:
            return True

        # Substantial token overlap check (catches rephrased titles)
        if len(words_title) >= 4 and len(words_ext) >= 4:
            overlap = len(words_title & words_ext) / min(len(words_title), len(words_ext))
            if overlap >= 0.78:
                return True

    return False


# Calculates an evidence coverage heuristic (0 to 100) based on strict rubric
def calculate_score(
    has_primary: bool,
    published_date: Optional[str],
    claims: List[Any],
    role: str,
    content: str,
) -> float:
    """Calculates score 0-100:
    +35 primary source found
    +20 publication date in configured discovery window
    +20 at least one claim
    +15 role is primary or secondary
    +10 content longer than 300 characters
    """
    score = 0.0

    if has_primary:
        score += 35.0

    if published_date and parse_and_validate_date(published_date, "") not in (None, "INVALID_YEAR"):
        score += 20.0

    if isinstance(claims, list) and len(claims) > 0:
        score += 20.0

    if role in ["primary", "secondary"]:
        score += 15.0

    if isinstance(content, str) and len(content.strip()) > 300:
        score += 10.0

    return min(100.0, score)




# Main research workflow
def run_research(max_topics: int = 10, run_id: Optional[str] = None, brief: str = "") -> Dict[str, int]:
    """Runs web discovery, resolves primary sources with retries, logs trace steps,

    assesses confidence scores, and saves verified records to the database.
    """
    print("Starting research run...")
    run_id = run_id or uuid.uuid4().hex
    extra_searches_used = 0
    checked_sources: set = set()
    needs_verification_count = 0
    article_cache = {}

    def retrieve(url):
        cancellation.check()
        if url not in article_cache:
            article_cache[url] = fetch_article(url)
        return article_cache[url]

    def on_search_query(q: str):
        chip = get_source_chip_name(q)
        if chip:
            checked_sources.add(chip)
            detail_text = f"Searching {chip}..."
        else:
            detail_text = f"Querying discovery feed: '{q[:32]}...'"
        report_progress(
            step=0,
            detail=detail_text,
            counts_update={"sources_checked": max(len(checked_sources), 1)},
            active_source=chip,
        )

    report_progress(
        step=0,
        detail="Searching approved sources via Tavily...",
        counts_update={
            "sources_checked": 0,
            "sources_total": 11,
            "articles_found": 0,
            "duplicates_skipped": 0,
            "records_saved": 0,
            "needs_verification": 0,
        },
    )

    all_results = run_all_searches(on_query_callback=on_search_query, brief=brief)

    # Tag all detected sources from results
    for item in all_results:
        chip = get_source_chip_name(item.get("source_name", "")) or get_source_chip_name(item.get("url", ""))
        if chip:
            checked_sources.add(chip)
            report_progress(active_source=chip)

    report_progress(
        step=1,  # Step 1: Fetching pages
        detail=f"Fetched {len(all_results)} candidate articles from approved sources",
        counts_update={
            "sources_checked": max(len(checked_sources), 1),
            "articles_found": len(all_results),
        },
    )

    counts = {
        "found": len(all_results),
        "saved": 0,
        "duplicates": 0,
        "skipped": 0,
        "rejected": 0,
        "failed": 0,
        "search_failures": len(get_search_errors()),
        "errors": get_search_errors(),
    }

    if not all_results:
        print("No search results to process.")
        report_progress(
            step=6,
            detail="No search results to process.",
            counts_update={"articles_found": 0},
        )
        return counts

    report_progress(
        step=3,  # Step 3: Checking duplicates
        detail=f"Analyzing duplicates across {len(all_results)} candidate articles...",
        counts_update={"articles_found": len(all_results)},
    )

    # Load existing titles to detect duplicates
    existing_topics = get_topics()
    existing_titles = [t["title"] for t in existing_topics if t.get("title")]

    # Filter out results whose URL is already in DB or whose title is duplicate BEFORE slicing max_topics!
    fresh_candidates = []
    for item in all_results:
        url = item.get("url", "")
        title = item.get("title", "")
        if not is_allowed(url):
            counts["rejected"] += 1
            continue
        if url_exists(url):
            counts["skipped"] += 1
            continue
        if is_title_duplicate(title, existing_titles):
            counts["duplicates"] += 1
            report_progress(
                step=3,
                detail=f"Deduplicating: skipped duplicate '{title[:30]}...'",
                counts_update={"duplicates_skipped": counts["duplicates"]},
            )
            continue
        fresh_candidates.append(item)

    print(f"Fresh new candidates found: {len(fresh_candidates)} (out of {len(all_results)} search results)")

    fresh_candidates.sort(key=lambda item: item.get("published_date") or "", reverse=True)
    if brief:
        import re
        terms = set(re.findall(r"\w+", brief.casefold())) - set("a an the of on for and in to me find recent papers about".split())
        def relevance(item):
            words = set(re.findall(r"\w+", (item.get("title", "") + " " + (item.get("content") or "")).casefold()))
            return len(terms & words)
        fresh_candidates.sort(key=relevance, reverse=True)
    topics_to_process = fresh_candidates[:max_topics]
    print(f"Processing up to {len(topics_to_process)} fresh topics.\n")

    report_progress(
        step=3,
        detail=f"Found {len(fresh_candidates)} fresh articles. Preparing top {len(topics_to_process)} for analysis...",
        counts_update={"duplicates_skipped": counts["duplicates"]},
    )

    for idx, item in enumerate(topics_to_process, start=1):
        cancellation.check()
        title = item.get("title", "No Title")
        url = item.get("url", "")
        snippet = item.get("content", "")
        role = item.get("source_role", "discovery_only")
        source_name = item.get("source_name", "Web Source")
        pub_date = item.get("published_date")
        topic_steps: List[Dict[str, Any]] = []

        print(f"[{idx}/{len(topics_to_process)}] Processing: '{title}' ({role})")

        try:
            # 3. Final verification: source_url MUST be allowed
            if not is_allowed(url):
                print(f"REJECTED (not on allowed list): {url}")
                counts["rejected"] += 1
                continue

            # a. Skip if URL already exists
            if url_exists(url):
                print(f"  -> Skipped: URL already in database ({url})")
                counts["skipped"] += 1
                continue

            # Discovery action log
            topic_steps.append({
                "record_id": None,
                "run_id": run_id,
                "step": "discovery",
                "detail": f"Discovered candidate article at {url} ({source_name})",
                "result": "found",
            })

            # a. Skip if title is duplicate and save as Duplicate
            if is_title_duplicate(title, existing_titles):
                print("  -> Duplicate detected. Saving as Duplicate.")
                topic_steps.append({
                    "record_id": None,
                    "run_id": run_id,
                    "step": "check_duplicate",
                    "detail": f"Duplicate topic detected by title similarity check: '{title[:45]}...'",
                    "result": "skipped duplicate",
                })
                dup_id = add_topic(
                    title=title,
                    source_url=url,
                    summary="Duplicate topic detected by title similarity check.",
                    evidence="",
                    status="Duplicate",
                    score=0.0,
                    published_date=pub_date,
                    secondary_source_url=url,
                    secondary_source_name=source_name,
                    confidence="low",
                    confidence_reason="Flagged as duplicate of an existing research record.",
                    trace_steps=topic_steps,
                )
                existing_titles.append(title)
                counts["duplicates"] += 1
                report_progress(
                    step=3,
                    detail=f"Duplicate skipped: '{title[:30]}...'",
                    counts_update={"duplicates_skipped": counts["duplicates"]},
                )
                continue

            # Verified unique
            topic_steps.append({
                "record_id": None,
                "run_id": run_id,
                "step": "check_duplicate",
                "detail": f"Verified unique topic against existing records: '{title[:45]}...'",
                "result": "unique",
            })

            # Retrieve discovery content before looking for outbound primary links.
            discovered_page = retrieve(url)
            topic_steps.append({
                "record_id": None, "run_id": run_id, "step": "fetch_article",
                "detail": f"{url}: {discovered_page.get('error') or 'Retrieved article text'}",
                "result": "failed" if discovered_page.get("error") else "fetched",
            })

            # b. Primary source resolution & retries
            chip = get_source_chip_name(source_name) or get_source_chip_name(url)
            report_progress(
                step=2,  # Step 2: Tracing primary sources
                detail=f"Tracing primary source [{idx}/{len(topics_to_process)}]: '{title[:32]}...'",
                active_source=chip,
            )
            primary_info: Optional[Dict[str, Any]] = None
            if role == "primary":
                primary_url = url
                primary_name = source_name
                primary_content = snippet
                secondary_url = None
                secondary_name = None
                topic_steps.append({
                    "record_id": None,
                    "run_id": run_id,
                    "step": "trace_primary",
                    "detail": f"Article originated directly from approved primary source ({source_name}) at {url}",
                    "result": "found",
                })
            else:
                secondary_url = url
                secondary_name = source_name
                print("  -> Looking up primary source on primary domains...")
                primary_info = find_primary_source(title, snippet)
                if primary_info and primary_info.get("url") and is_allowed(primary_info.get("url")):
                    primary_url = primary_info.get("url")
                    primary_name = primary_info.get("source_name")
                    primary_content = primary_info.get("content") or snippet
                    print(f"  -> Found primary source: {primary_name} ({primary_url})")
                    p_chip = get_source_chip_name(primary_name) or get_source_chip_name(primary_url)
                    if p_chip:
                        report_progress(active_source=p_chip)
                    topic_steps.append({
                        "record_id": None,
                        "run_id": run_id,
                        "step": "trace_primary",
                        "detail": f"Initial search query '{title[:45]}...' across primary domains",
                        "result": f"found: {primary_url}",
                    })
                else:
                    primary_url = None
                    primary_name = None
                    primary_content = None
                    print("  -> No matching primary source found on initial attempt.")
                    topic_steps.append({
                        "record_id": None,
                        "run_id": run_id,
                        "step": "trace_primary",
                        "detail": f"Initial primary search for '{title[:45]}...' across primary domains",
                        "result": "not found",
                    })

                # RETRY WHEN NO PRIMARY SOURCE IS FOUND
                if not primary_url and MAX_PRIMARY_RETRIES > 0:
                    print(f"  -> Starting primary source retries (up to {MAX_PRIMARY_RETRIES} attempts)...")
                    for retry_idx in range(1, MAX_PRIMARY_RETRIES + 1):
                        if primary_url:
                            break

                        if retry_idx == 1:
                            # Approach (c): follow outbound links in the secondary article
                            outbound_links = extract_outbound_primary_urls(" ".join(discovered_page.get("links", [])))
                            for cand_link in outbound_links[:5]:
                                cand_src = get_source(cand_link)
                                linked_page = retrieve(cand_link)
                                link_matches = (not linked_page.get("error") and
                                                primary_title_relevance(title, linked_page.get("title", "")) > 0)
                                topic_steps.append({
                                    "record_id": None, "run_id": run_id,
                                    "step": "retry_outbound_links",
                                    "detail": f"Retrieved outbound candidate {cand_link}; title matched: {link_matches}",
                                    "result": "found" if cand_src and link_matches else "not found",
                                })
                                if cand_src and link_matches:
                                    primary_url = cand_link
                                    primary_name = cand_src.get("name")
                                    primary_content = linked_page["text"]
                                    p_chip = get_source_chip_name(primary_name) or get_source_chip_name(primary_url)
                                    if p_chip:
                                        report_progress(active_source=p_chip)
                                    break
                            if primary_url:
                                break
                            if not outbound_links:
                                topic_steps.append({
                                    "record_id": None, "run_id": run_id,
                                    "step": "retry_outbound_links",
                                    "detail": "No approved outbound primary links found in retrieved discovery page",
                                    "result": "not found",
                                })

                            # Approach (a): rewrite the search query using LLM
                            if not primary_url:
                                if extra_searches_used < MAX_EXTRA_SEARCHES_PER_RUN:
                                    extra_searches_used += 1
                                    rewritten_q = rewrite_query_for_primary_source(title, snippet)
                                    print(f"  -> Retry 1 LLM rewritten query: '{rewritten_q}'")
                                    match_rewritten = find_primary_source(rewritten_q, snippet, domains_list=primary_domains(), match_title=title)
                                    if match_rewritten and match_rewritten.get("url") and is_allowed(match_rewritten.get("url")):
                                        primary_url = match_rewritten.get("url")
                                        primary_name = match_rewritten.get("source_name")
                                        primary_content = match_rewritten.get("content") or snippet
                                        topic_steps.append({
                                            "record_id": None,
                                            "run_id": run_id,
                                            "step": "retry_rewritten_query",
                                            "detail": f"LLM rewritten query: '{rewritten_q}' searched across primary domains",
                                            "result": f"found: {primary_url}",
                                        })
                                        print(f"  -> Retry 1 succeeded via rewritten query: {primary_url}")
                                        p_chip = get_source_chip_name(primary_name) or get_source_chip_name(primary_url)
                                        if p_chip:
                                            report_progress(active_source=p_chip)
                                        break
                                    else:
                                        topic_steps.append({
                                            "record_id": None,
                                            "run_id": run_id,
                                            "step": "retry_rewritten_query",
                                            "detail": f"LLM rewritten query: '{rewritten_q}' searched across primary domains",
                                            "result": "not found",
                                        })
                                else:
                                    topic_steps.append({
                                        "record_id": None,
                                        "run_id": run_id,
                                        "step": "retry_rewritten_query",
                                        "detail": f"Per-run extra search cap ({MAX_EXTRA_SEARCHES_PER_RUN}) reached",
                                        "result": "cap_exceeded",
                                    })

                        elif retry_idx >= 2:
                            # Approach (b): search only the official sites from approved-sites list
                            official_sites = official_primary_domains()
                            if extra_searches_used < MAX_EXTRA_SEARCHES_PER_RUN:
                                extra_searches_used += 1
                                official_q = f"{title[:45]} official paper announcement"
                                print(f"  -> Retry 2 searching official sites with: '{official_q}'")
                                match_official = find_primary_source(official_q, snippet, domains_list=official_sites, match_title=title)
                                if match_official and match_official.get("url") and is_allowed(match_official.get("url")):
                                    primary_url = match_official.get("url")
                                    primary_name = match_official.get("source_name")
                                    primary_content = match_official.get("content") or snippet
                                    topic_steps.append({
                                        "record_id": None,
                                        "run_id": run_id,
                                        "step": "retry_official_sites",
                                        "detail": f"Constrained search on official sites ({', '.join(official_sites[:3])}) with query: '{official_q}'",
                                        "result": f"found: {primary_url}",
                                    })
                                    print(f"  -> Retry 2 succeeded on official sites: {primary_url}")
                                    p_chip = get_source_chip_name(primary_name) or get_source_chip_name(primary_url)
                                    if p_chip:
                                        report_progress(active_source=p_chip)
                                    break
                                else:
                                    topic_steps.append({
                                        "record_id": None,
                                        "run_id": run_id,
                                        "step": "retry_official_sites",
                                        "detail": f"Constrained search on official sites ({', '.join(official_sites[:3])}) with query: '{official_q}'",
                                        "result": "not found",
                                    })
                            else:
                                topic_steps.append({
                                    "record_id": None,
                                    "run_id": run_id,
                                    "step": "retry_official_sites",
                                    "detail": f"Per-run extra search cap ({MAX_EXTRA_SEARCHES_PER_RUN}) reached",
                                    "result": "cap_exceeded",
                                })

                    if not primary_url:
                        print("  -> All primary retries exhausted. Marking as Needs Verification.")
                        topic_steps.append({
                            "record_id": None,
                            "run_id": run_id,
                            "step": "primary_resolution_result",
                            "detail": f"All {MAX_PRIMARY_RETRIES} retry approaches completed without primary match. Retained as Needs Verification.",
                            "result": "Needs Verification",
                        })

            # Validate secondary_url if present
            if secondary_url and not is_allowed(secondary_url):
                print(f"REJECTED (not on allowed list): {secondary_url}")
                secondary_url = None
                secondary_name = None

            # Only a retrieved, relevant primary page can support verification.
            primary_page = retrieve(primary_url) if primary_url else None
            primary_retrieved = bool(primary_page and not primary_page.get("error"))
            primary_destination = bool(primary_retrieved and is_primary(primary_page["url"]))
            primary_title_matches = bool(primary_retrieved and
                                         primary_title_relevance(title, primary_page.get("title", "")) > 0)
            primary_relevant = primary_destination and primary_title_matches
            if primary_page:
                topic_steps.append({
                    "record_id": None, "run_id": run_id, "step": "fetch_primary",
                    "detail": f"{primary_url}: {primary_page.get('error') or 'Retrieved article text'}; title relevance: {primary_title_matches}",
                    "result": "fetched" if primary_retrieved else "failed",
                })
            analysis_text = (primary_page["text"] if primary_relevant else
                             discovered_page.get("text") or snippet)
            if primary_relevant:
                primary_url = primary_page["url"]
                primary_name = get_source(primary_url)["name"]
            analysis_source_name = primary_name if primary_relevant else source_name

            # Call analyze_topic
            report_progress(
                step=4,  # Step 4: Summarizing
                detail=f"Editorial analysis [{idx}/{len(topics_to_process)}]: '{title[:32]}...'",
            )
            print("  -> Analyzing with LLM...")
            try:
                analysis = analyze_topic(title, analysis_text, analysis_source_name)
            except Exception as e:
                print(f"  -> analyze_topic failed: {e}")
                analysis = None

            # e. Safe analysis resolution with guaranteed completeness
            if not analysis or not isinstance(analysis, dict):
                analysis = extract_fallback_analysis(title, analysis_text, analysis_source_name)

            raw_summary = analysis.get("summary", "")
            if not raw_summary or raw_summary.startswith("Analysis failed") or "###" in raw_summary:
                summary = clean_snippet_text(analysis_text)
            else:
                summary = raw_summary

            key_points = analysis.get("key_points", "")
            evidence = analysis.get("evidence_notes", "")
            claims = analysis.get("claims", [])
            suggested_status = analysis.get("suggested_status", "Needs Verification")

            # Guaranteed completeness: ensure key_points and evidence are NEVER empty
            if not key_points or not key_points.strip():
                fb = extract_fallback_analysis(title, analysis_text, analysis_source_name)
                key_points = fb["key_points"]

            if not evidence or evidence.strip() in ("No evidence analyzed.", "AI analysis unavailable - snippet only"):
                fb = extract_fallback_analysis(title, analysis_text, analysis_source_name)
                evidence = fb["evidence_notes"]

            topic_steps.append({
                "record_id": None,
                "run_id": run_id,
                "step": "summarize_analysis",
                "detail": f"Analysis method: {analysis.get('analysis_method', 'unknown')}; source: {analysis_source_name}",
                "result": "analyzed",
            })

            # Verification means passages were checked against retrieved primary text;
            # it does not establish independent scientific replication.
            passages = grounded_claims(claims, primary_page["text"] if primary_relevant else "")
            supported = bool(primary_relevant and passages and
                             analysis.get("analysis_method") == "llm" and
                             suggested_status == "Likely Supported")
            status = "Verified" if supported else "Needs Verification"
            evidence = (
                f"Analysis method: {analysis.get('analysis_method', 'unknown')}. "
                f"Primary page retrieved: {primary_retrieved}. Title matched: {primary_title_matches}. "
                f"Retrieved from a primary-source domain: {primary_destination}. "
                f"All quoted claims found in primary text: {bool(passages)}. "
                "This checks source support, not independent replication."
            )
            if primary_page:
                evidence += f" Source: {primary_page['url']}. Retrieved: {primary_page['fetched_at']}."
                if primary_page.get("error"):
                    evidence += f" Retrieval failure: {primary_page['error']}."
            if passages:
                evidence += " Supporting passages: " + " | ".join(passages)
            topic_steps.append({
                "record_id": None, "run_id": run_id, "step": "check_evidence",
                "detail": evidence, "result": "supported" if supported else "needs review",
            })

            if status == "Needs Verification":
                needs_verification_count += 1

            # g. Score 0-100 calculation
            score = calculate_score(
                has_primary=primary_relevant,
                published_date=pub_date,
                claims=passages,
                role=role,
                content=primary_page["text"] if primary_relevant else "",
            )

            # A retrieved primary quotation is source support, not corroboration.
            confidence = "medium" if supported else "low"
            confidence_reason = (
                "Quoted claims matched retrieved primary text; independent corroboration has not been checked."
                if supported else
                "Primary evidence checks are incomplete; manual review is required."
            )
            topic_steps.append({
                "record_id": None,
                "run_id": run_id,
                "step": "compute_confidence",
                "detail": f"Assessed confidence as {confidence.upper()}: {confidence_reason}",
                "result": f"confidence: {confidence}",
            })

            # i. Save topic to database
            report_progress(
                step=5,  # Step 5: Saving records
                detail=f"Saving record #{counts['saved'] + 1}: '{title[:30]}...'",
                counts_update={
                    "records_saved": counts["saved"],
                    "needs_verification": needs_verification_count,
                },
            )
            new_record_id = add_topic(
                title=title,
                source_url=url,
                summary=summary,
                evidence=evidence,
                status=status,
                score=score,
                published_date=pub_date,
                primary_source_url=primary_url,
                primary_source_name=primary_name,
                secondary_source_url=secondary_url,
                secondary_source_name=secondary_name,
                key_points=key_points,
                confidence=confidence,
                confidence_reason=confidence_reason,
                trace_steps=topic_steps,
            )

            existing_titles.append(title)
            counts["saved"] += 1
            report_progress(counts_update={"records_saved": counts["saved"]})
            print(f"  -> Saved topic #{counts['saved']} (ID: {new_record_id}) as '{status}' [{confidence.upper()}] with score {score}/100")

        except Exception as e:
            print(f"  -> Error processing '{title}': {e}")
            counts["failed"] += 1
            counts["errors"].append({"title": title, "error": str(e)})

    report_progress(
        step=6,
        detail="Research run completed",
        counts_update={
            "records_saved": counts["saved"],
            "duplicates_skipped": counts["duplicates"],
            "needs_verification": needs_verification_count,
            "sources_checked": len(checked_sources),
        },
    )
    counts["search_failures"] = len(get_search_errors())
    counts["errors"].extend(e for e in get_search_errors() if e not in counts["errors"])
    print("\nResearch run completed.")
    return counts


if __name__ == "__main__":
    print("=== Testing processing.py ===")
    init_db()
    counts = run_research(max_topics=3)
    print("\n=== Research Run Summary ===")
    print(f"Found:      {counts['found']}")
    print(f"Saved:      {counts['saved']}")
    print(f"Duplicates: {counts['duplicates']}")
    print(f"Skipped:    {counts['skipped']}")
    print(f"Rejected:   {counts['rejected']}")
    print(f"Failed:     {counts['failed']}")
