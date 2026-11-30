"""Read-only Exa search tools for Ecosystem Researcher."""

from copy import deepcopy
import os
from urllib.parse import urlsplit, urlunsplit

import httpx
from langchain_core.tools import tool


EXA_API = "https://api.exa.ai"
REQUEST_TIMEOUT = 20
MAX_PAGE_TEXT = 10_000


def _url_key(url: str) -> str:
    parsed = urlsplit(url)
    return urlunsplit((parsed.scheme.lower(), parsed.netloc.lower(), parsed.path or "/", parsed.query, ""))


def _exa_post(endpoint: str, payload: dict) -> dict:
    api_key = os.getenv("EXA_API_KEY")
    if not api_key:
        raise ValueError("exa_api_key_missing")

    try:
        response = httpx.post(
            f"{EXA_API}{endpoint}",
            headers={"x-api-key": api_key, "Content-Type": "application/json"},
            json=payload,
            timeout=REQUEST_TIMEOUT,
        )
    except httpx.TimeoutException:
        raise RuntimeError("exa_request_timeout") from None
    except httpx.RequestError:
        raise RuntimeError("exa_network_error") from None

    if response.status_code == 401:
        raise RuntimeError("exa_authentication_failed")
    if response.status_code == 429:
        raise RuntimeError("exa_rate_limited")
    if response.is_error:
        raise RuntimeError(f"exa_http_{response.status_code}")
    return response.json()


def _failure(exc: Exception) -> dict:
    diagnostic = str(exc) if str(exc).startswith("exa_") else type(exc).__name__
    return {"status": "unavailable", "diagnostic": diagnostic}


def build_ecosystem_tools():
    """Build search and page-reading tools with per-run URL tracking and caching."""
    searched_urls: set[str] = set()
    page_cache: dict[str, dict] = {}

    @tool("search_web")
    def search_web(query: str, objective: str) -> dict:
        """Search Exa for public web pages relevant to a technology topic.

        Args:
            query: The web search query for this research topic.
            objective: Goal for this search turn; say which documents should rank first, which should be excluded, and what specific facts or figures to pull from them.
        """
        try:
            data = _exa_post("/search", {
                "query": query,
                "objective": objective,
                "contents": {"highlights": True},
            })
            items = []
            for result in data.get("results", []):
                url = result.get("url")
                if not url:
                    continue
                searched_urls.add(_url_key(url))
                items.append({
                    "title": result.get("title"),
                    "url": url,
                    "published_at": result.get("publishedDate"),
                    "author": result.get("author"),
                    "highlights": result.get("highlights", []),
                })
            return {"status": "checked", "count": len(items), "items": items}
        except Exception as exc:
            return _failure(exc)

    @tool("read_webpage")
    def read_webpage(url: str) -> dict:
        """Read clean page text and publication metadata for a URL found by search_web."""
        try:
            parsed = urlsplit(url)
            if parsed.scheme not in {"http", "https"} or not parsed.hostname:
                return {"status": "rejected", "url": url, "diagnostic": "invalid_http_url"}

            key = _url_key(url)
            if key not in searched_urls:
                return {"status": "rejected", "url": url, "diagnostic": "url_not_returned_by_search_web"}
            if key in page_cache:
                result = deepcopy(page_cache[key])
                result["cached"] = True
                return result

            data = _exa_post("/contents", {
                "urls": [url],
                "text": {"maxCharacters": MAX_PAGE_TEXT},
            })
            statuses = data.get("statuses", [])
            if statuses and statuses[0].get("status") != "success":
                error = statuses[0].get("error") or {}
                result = {
                    "status": "unavailable",
                    "url": url,
                    "diagnostic": error.get("tag") or "exa_content_unavailable",
                }
                page_cache[key] = result
                return deepcopy(result)

            pages = data.get("results", [])
            if not pages:
                result = {"status": "unavailable", "url": url, "diagnostic": "exa_content_empty"}
                page_cache[key] = result
                return deepcopy(result)

            page = pages[0]
            text = page.get("text", "")
            result = {
                "status": "checked",
                "title": page.get("title"),
                "url": page.get("url", url),
                "published_at": page.get("publishedDate"),
                "author": page.get("author"),
                "text": text,
                "truncated": len(text) >= MAX_PAGE_TEXT,
            }
            page_cache[key] = result
            return deepcopy(result)
        except Exception as exc:
            return {"status": "unavailable", "url": url, **_failure(exc)}

    return [search_web, read_webpage]
