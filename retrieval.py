"""Bounded retrieval of article text from approved sources."""
import re
from datetime import datetime, timezone
from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse

import requests

from sources import is_allowed
from briefs import clean_source_text


class ArticleParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts, self.title_parts, self.links = [], [], []
        self.article_parts, self.main_parts, self.abstract_parts = [], [], []
        self.stack = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        parent = self.stack[-1] if self.stack else {}
        skip = (parent.get("skip", False) or tag in {"script", "style", "nav", "footer", "header", "noscript", "form", "button", "dialog"}
                or "hidden" in attrs or attrs.get("aria-hidden") == "true"
                or attrs.get("role") in {"navigation", "banner", "contentinfo"})
        frame = {"tag": tag, "skip": skip,
                 "title": tag == "title" or parent.get("title", False),
                 "article": tag == "article" or parent.get("article", False),
                 "main": tag == "main" or attrs.get("role") == "main" or parent.get("main", False),
                 "abstract": "ltx_abstract" in attrs.get("class", "").split() or parent.get("abstract", False)}
        if tag not in {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}:
            self.stack.append(frame)
        if tag == "a" and not skip and attrs.get("href"):
            self.links.append(attrs["href"])

    def handle_endtag(self, tag):
        if tag in {"p", "div", "section", "h1", "h2", "h3", "li"}:
            self.handle_data("\n")
        for index in range(len(self.stack) - 1, -1, -1):
            if self.stack[index]["tag"] == tag:
                del self.stack[index:]
                break

    def handle_data(self, data):
        frame = self.stack[-1] if self.stack else {}
        if frame.get("title"):
            self.title_parts.append(data)
        elif not frame.get("skip"):
            self.parts.append(data)
            for key, parts in (("abstract", self.abstract_parts), ("article", self.article_parts), ("main", self.main_parts)):
                if frame.get(key):
                    parts.append(data)

    def article_text(self):
        for parts in (self.abstract_parts, self.article_parts, self.main_parts, self.parts):
            text = clean_source_text(" ".join(parts))
            if len(text) >= 200:
                return text
        return clean_source_text(" ".join(self.parts))


def fetch_article(url):
    """Return retrieved text or a recorded failure; never substitute a snippet.

    Validate each redirect before requesting it. PDF and JavaScript-only pages
    remain unresolved until an appropriate extractor is available.
    """
    result = {"url": url, "text": "", "title": "", "links": [],
              "fetched_at": datetime.now(timezone.utc).isoformat(), "error": None}
    try:
        current = url
        for _ in range(4):
            if urlparse(current).scheme != "https" or not is_allowed(current):
                raise ValueError("Destination is not an approved HTTPS source")
            with requests.get(current, timeout=(5, 15), allow_redirects=False,
                              stream=True, headers={"User-Agent": "ResearchAgent/1.0"}) as response:
                if response.status_code in {301, 302, 303, 307, 308}:
                    location = response.headers.get("Location")
                    if not location:
                        raise ValueError("Redirect has no destination")
                    current = urljoin(current, location)
                    continue
                response.raise_for_status()
                if "text/html" not in response.headers.get("Content-Type", "").lower():
                    raise ValueError("Source is not an HTML article")
                chunks = []
                size = 0
                for chunk in response.iter_content(16384):
                    size += len(chunk)
                    if size > 2_000_000:
                        raise ValueError("Page exceeds retrieval size limit")
                    chunks.append(chunk)
                parser = ArticleParser()
                parser.feed(b"".join(chunks).decode(response.encoding or "utf-8", errors="replace"))
                result.update(url=current, title=" ".join(parser.title_parts).strip(),
                              text=parser.article_text()[:24000],
                              links=[urljoin(current, link) for link in parser.links])
                if len(result["text"]) < 500:
                    raise ValueError("Insufficient article text; manual review required")
                return result
        raise ValueError("Too many redirects")
    except (requests.RequestException, ValueError) as exc:
        result.update(text="", error=str(exc))
        return result


def grounded_claims(claims, article_text):
    """Require every claim to be a substantive verbatim source passage."""
    normalize = lambda value: re.sub(r"\s+", " ", value).strip()
    if not isinstance(claims, list) or not claims or not article_text:
        return []
    text = normalize(article_text)
    passages = []
    for claim in claims:
        if not isinstance(claim, str):
            return []
        quote = normalize(claim)
        if len(quote) < 40 or len(quote) > 1000 or quote not in text:
            return []
        passages.append(quote)
    return passages
