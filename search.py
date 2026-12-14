import os
import config
import re
import random
import time
import requests
from typing import List, Dict, Any, Optional
from dotenv import load_dotenv
from tavily import TavilyClient
from tavily.errors import TimeoutError as TavilyTimeout

from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import urlparse
from sources import SOURCES, all_domains, primary_domains, get_source, is_allowed

# Load environment variables
load_dotenv()
TAVILY_API_KEY = os.getenv("TAVILY_API_KEY")

# Date range limits for dynamic searches
START_DATE = (datetime.now(timezone.utc).date() - timedelta(days=config.LOOKBACK_DAYS)).isoformat()
SEARCH_ERRORS = []

class SearchError(RuntimeError):
    pass

def get_search_errors():
    return list(SEARCH_ERRORS)
def get_current_end_date() -> str:
    """Returns today's date formatted as YYYY-MM-DD."""
    return datetime.now(timezone.utc).date().isoformat()

# Diverse discovery query clusters including next-generation & future AI advancements
year = datetime.now(timezone.utc).year
BASE_QUERIES = [
    # Future & Next-Gen Advancements yet to come
    "next-generation AI models roadmap future breakthroughs",
    "future artificial general intelligence AGI timelines breakthroughs",
    "post-transformer architectures quantum AI neuromorphic computing",
    "autonomous self-improving AI agents recursive architectures future",
    "world models spatial intelligence physical AI roadmap",
    "frontier artificial superintelligence alignment and safety frameworks",

    # Latest 2026 breakthroughs & releases
    f"latest AI research papers breakthroughs {year}",
    f"new artificial intelligence models tools releases {year}",
    f"AI agent systems multi-agent autonomous frameworks {year}",
    f"frontier LLM benchmarks evaluation reasoning {year}",
    f"enterprise artificial intelligence real-world deployments {year}",
    f"latest AI company announcements product launches {year}",
    f"machine learning advances multimodal robotics {year}",
    f"AI safety alignment governance standards {year}",
]


def get_tavily_client() -> Optional[TavilyClient]:
    """Returns a TavilyClient instance or None if API key is invalid."""
    if not TAVILY_API_KEY or TAVILY_API_KEY.strip() == "your_tavily_key_here":
        print("Error: TAVILY_API_KEY is missing or invalid in your .env file.")
        return None
    try:
        return TavilyClient(api_key=TAVILY_API_KEY)
    except Exception as e:
        print(f"Error initializing TavilyClient: {e}")
        return None


def extract_arxiv_date(url: str) -> Optional[str]:
    if urlparse(url).hostname not in {"arxiv.org", "www.arxiv.org", "export.arxiv.org"}:
        return None
    match = re.search(r"/(?:abs|pdf)/(\d{2})(\d{2})\.\d+", urlparse(url).path)
    if match and 1 <= int(match[2]) <= 12:
        return f"20{match[1]}-{match[2]}"
    return None


def parse_and_validate_date(date_str: Optional[str], url: str) -> Optional[str]:
    """Parse publication dates; reject malformed, future, and out-of-window dates.

    Missing dates remain unknown. arXiv identifiers provide month precision only.
    """
    value = str(date_str).strip() if date_str else extract_arxiv_date(url)
    if not value:
        return None
    try:
        month_only = bool(re.fullmatch(r"\d{4}-\d{2}", value))
        if month_only:
            parsed = datetime.strptime(value, "%Y-%m").date()
        else:
            try:
                parsed = datetime.fromisoformat(value.replace("Z", "+00:00")).date()
            except ValueError:
                parsed = parsedate_to_datetime(value).date()
        today = datetime.now(timezone.utc).date()
        earliest = today - timedelta(days=config.LOOKBACK_DAYS)
        # Month-only dates are accepted when their month intersects the window.
        if month_only:
            valid = earliest.strftime("%Y-%m") <= value <= today.strftime("%Y-%m")
        else:
            valid = earliest <= parsed <= today
        return value if month_only and valid else parsed.isoformat() if valid else "INVALID_YEAR"
    except (ValueError, TypeError, OverflowError):
        return "INVALID_YEAR"


def _request_search(client, kwargs):
    """Retry one temporary provider failure per search."""
    for attempt in range(2):
        try:
            return client.search(**kwargs)
        except (TavilyTimeout, requests.exceptions.Timeout, requests.exceptions.ConnectionError):
            if attempt:
                raise
        except requests.exceptions.HTTPError as exc:
            if attempt or exc.response is None or exc.response.status_code not in {500, 502, 503, 504}:
                raise
        time.sleep(1)


def search_topic(
    query: str,
    max_results: int = 5,
    include_domains_list: Optional[List[str]] = None,
) -> List[Dict[str, Any]]:
    """Run a Tavily search constrained to approved domains and the publication window."""
    client = get_tavily_client()
    if not client:
        raise SearchError("Search service is not configured")

    # Always enforce allowed domains
    domains = include_domains_list or all_domains()

    kwargs: Dict[str, Any] = {
        "query": query,
        "max_results": max_results,
        "include_domains": domains,
    }

    kwargs["start_date"] = (datetime.now(timezone.utc).date() - timedelta(days=config.LOOKBACK_DAYS)).isoformat()
    kwargs["end_date"] = get_current_end_date()
    try:
        try:
            response = _request_search(client, kwargs)
        except TypeError:
            kwargs.pop("start_date", None)
            kwargs.pop("end_date", None)
            response = _request_search(client, kwargs)
    except Exception as e:
        raise SearchError(f"Search request failed: {type(e).__name__}") from e

    raw_results = response.get("results", [])
    clean_results = []

    for item in raw_results:
        url = item.get("url", "")

        # 2a: Strict check - drop if not allowed
        if not is_allowed(url):
            print(f"REJECTED (not on allowed list): {url}")
            continue

        raw_date = item.get("published_date")
        date_check = parse_and_validate_date(raw_date, url)
        if date_check == "INVALID_YEAR":
            continue

        source_info = get_source(url) or {}
        source_name = source_info.get("name", "Unknown Source")
        source_role = source_info.get("role", "discovery_only")

        # 2c: For aggregators linking out, check outbound links if found in content
        clean_results.append({
            "title": item.get("title", "No Title"),
            "url": url,
            "content": item.get("content", ""),
            "published_date": date_check,
            "source_name": source_name,
            "source_role": source_role,
        })

    return clean_results


def primary_title_relevance(title: str, candidate_title: str) -> float:
    """Conservative title match for source discovery, not claim verification.

    Generic research/news words alone cannot establish a match. Prefer leaving
    a source unresolved to assigning an unrelated publication to a story.
    """
    ignored = {
        "a", "an", "the", "and", "or", "of", "to", "in", "on", "for", "with",
        "is", "its", "by", "from", "new", "latest", "ai", "research", "paper",
        "official", "announcement", "announces", "introducing", "introduces",
        "release", "releases", "news", "update", "says",
    }
    def tokens(value: str):
        # Keep model versions intact: GPT-4 and GPT-5 must remain distinct.
        return {t for t in re.findall(r"[a-z0-9]+(?:[.-][a-z0-9]+)*", (value or "").lower()) if t not in ignored}

    original = tokens(title)
    candidate = tokens(candidate_title)
    shared = original & candidate
    if len(shared) < 2:
        return 0.0
    # Reject explicit version/identifier disagreements before lexical scoring.
    original_ids = {t for t in original if any(c.isdigit() for c in t)}
    candidate_ids = {t for t in candidate if any(c.isdigit() for c in t)}
    if original_ids and candidate_ids and original_ids != candidate_ids:
        return 0.0
    coverage = len(shared) / len(original)
    precision = len(shared) / len(candidate)
    if coverage < 0.6 or precision < 0.5:
        return 0.0
    return 2 * coverage * precision / (coverage + precision)


def find_primary_source(title: str, content: str = "", domains_list: Optional[List[str]] = None,
                        match_title: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """Search primary domains and require relevance to the original headline.

    match_title preserves the original story when a retry uses a rewritten query.
    An approved domain establishes provenance, not topic relevance.
    """
    if not title:
        return None

    try:
        # Constrain include_domains strictly to primary or official domains
        primaries = domains_list or primary_domains()
        candidates = search_topic(
            query=title,
            max_results=5,
            include_domains_list=primaries,
        )

        best_match = None
        best_ratio = 0.0
        original_title = match_title if match_title is not None else title

        for cand in candidates:
            cand_url = cand.get("url", "")

            # Verify URL is allowed
            if not is_allowed(cand_url):
                print(f"REJECTED (not on allowed list): {cand_url}")
                continue

            # Verify it belongs to an allowed primary source or official paper
            cand_source = get_source(cand_url)
            if not cand_source:
                continue

            is_official = (
                cand_source.get("role") == "primary"
                or "huggingface.co/papers" in cand_url
            )
            if not is_official:
                print(f"REJECTED (not on primary list): {cand_url}")
                continue

            ratio = primary_title_relevance(original_title, cand.get("title", ""))

            if ratio > best_ratio:
                best_ratio = ratio
                best_match = {
                    "title": cand.get("title"),
                    "url": cand_url,
                    "content": cand.get("content"),
                    "source_name": cand_source.get("name"),
                    "match_score": round(ratio, 3),
                    "match_method": "title_token_overlap",
                }

        return best_match
    except Exception as e:
        SEARCH_ERRORS.append({"query": title, "error": str(e)})
        print(f"find_primary_source failed for '{title}': {e}")
        return None


def run_all_searches(on_query_callback: Optional[Any] = None, brief: str = "") -> List[Dict[str, Any]]:
    """Runs thematic discovery searches plus primary source queries with strict URL checking and randomized query ordering."""
    # Build query list and shuffle so every run discovers fresh topics from different angles
    SEARCH_ERRORS.clear()
    queries = [q.replace(str(year), str(datetime.now(timezone.utc).year)) for q in BASE_QUERIES]

    for source in SOURCES:
        if source.get("role") == "primary":
            queries.append(f"{source['name']} research {year}")
            queries.append(f"{source['name']} future roadmap next-generation")

    # Shuffle queries to ensure distinct discoveries on each run
    if brief:
        queries = [brief, f"{brief} research paper", f"{brief} research results"]
    else:
        random.shuffle(queries)

    all_results = []
    seen_urls = set()

    for q in queries:
        print(f"Searching: '{q}'...")
        if on_query_callback:
            try:
                on_query_callback(q)
            except Exception as e:
                print(f"[Search Callback] Error: {e}")

        try:
            results = search_topic(q, max_results=5)
        except SearchError as exc:
            SEARCH_ERRORS.append({"query": q, "error": str(exc)})
            continue
        for item in results:
            url = item.get("url")
            if not url:
                continue

            # Verify again before appending
            if not is_allowed(url):
                print(f"REJECTED (not on allowed list): {url}")
                continue

            if url not in seen_urls:
                seen_urls.add(url)
                all_results.append(item)

    print(f"Discovery complete: {len(all_results)} allowed results found.")
    return all_results


if __name__ == "__main__":
    print("=== Testing search.py ===\n")
    results = run_all_searches()

    print("\n--- Showing 3 Results & Primary Source Lookups ---")
    for idx, item in enumerate(results[:3], 1):
        print(f"\nResult {idx}:")
        print(f"  Title:        {item.get('title')}")
        print(f"  Date:         {item.get('published_date')}")
        print(f"  Source Role:  {item.get('source_role')}")

        if item.get("source_role") in ["secondary", "discovery_only"]:
            prim = find_primary_source(item.get("title", ""), item.get("content", ""))
            prim_url = prim.get("url") if prim else "none"
        else:
            prim_url = item.get("url")

        print(f"  Primary URL:  {prim_url}")
