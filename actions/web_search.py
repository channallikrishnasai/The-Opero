#web_search.py
import json
import sys
import warnings
from pathlib import Path

def _get_base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent.parent


BASE_DIR        = _get_base_dir()
API_CONFIG_PATH = BASE_DIR / "config" / "api_keys.json"


def _get_api_key() -> str:
    with open(API_CONFIG_PATH, "r", encoding="utf-8") as f:
        return json.load(f)["gemini_api_key"]


def _gemini_search(query: str) -> str:
    from google import genai

    client   = genai.Client(api_key=_get_api_key())
    response = client.models.generate_content(
        model="gemini-3.6-flash",
        contents=query,
        config={"tools": [{"google_search": {}}]},
    )

    text = ""
    for part in response.candidates[0].content.parts:
        if hasattr(part, "text") and part.text:
            text += part.text

    text = text.strip()
    if not text:
        raise ValueError("Gemini returned an empty response.")
    return text


def _ddg_search(query: str, max_results: int = 6) -> list[dict]:
    try:
        from ddgs import DDGS
    except ImportError:
        with warnings.catch_warnings():
            warnings.filterwarnings(
                "ignore",
                category=RuntimeWarning,
                message=r"This package .* has been renamed to .*",
            )
            from duckduckgo_search import DDGS

    results = []
    try:
        with DDGS() as ddgs:
            for r in ddgs.text(query, max_results=max_results):
                results.append({
                    "title":   r.get("title",  ""),
                    "snippet": r.get("body",   ""),
                    "url":     r.get("href",   ""),
                })
    except Exception as e:
        # "No results found" is an empty answer, not a failure: let the caller say so.
        if "no results" in str(e).lower():
            return []
        raise
    return results


def _ddg_news(query: str, max_results: int = 6) -> list[dict]:
    """DuckDuckGo news articles (title, snippet, url, date)."""
    try:
        from ddgs import DDGS
    except ImportError:
        with warnings.catch_warnings():
            warnings.filterwarnings(
                "ignore",
                category=RuntimeWarning,
                message=r"This package .* has been renamed to .*",
            )
            from duckduckgo_search import DDGS

    results = []
    with DDGS() as ddgs:
        for r in ddgs.news(query, max_results=max_results):
            results.append({
                "title":   r.get("title",  ""),
                "snippet": r.get("body",   ""),
                "url":     r.get("url") or r.get("href", ""),
                "date":    r.get("date",   ""),
            })
    return results


def _format_ddg(query: str, results: list[dict]) -> str:
    if not results:
        return f"No results found for: {query}"

    lines = [f"Search results for: {query}\n"]
    for i, r in enumerate(results, 1):
        if r.get("title"):   lines.append(f"{i}. {r['title']}")
        if r.get("snippet"): lines.append(f"   {r['snippet']}")
        if r.get("url"):     lines.append(f"   {r['url']}")
        lines.append("")
    return "\n".join(lines).strip()

def _compare(items: list[str], aspect: str) -> str:
    query = (
        f"Compare {', '.join(items)} in terms of {aspect}. "
        "Give specific facts and data."
    )
    try:
        return _gemini_search(query)
    except Exception as e:
        print(f"[WebSearch] ⚠️ Gemini compare failed: {e} — falling back to DDG")

    # DDG fallback: fetch results per item and merge
    all_results: dict[str, list] = {}
    for item in items:
        try:
            all_results[item] = _ddg_search(f"{item} {aspect}", max_results=3)
        except Exception:
            all_results[item] = []

    lines = [f"Comparison — {aspect.upper()}", "─" * 40]
    for item in items:
        lines.append(f"\n▸ {item}")
        for r in all_results.get(item, [])[:2]:
            if r.get("snippet"):
                lines.append(f"  • {r['snippet']}")
    return "\n".join(lines)

def web_search(
    parameters:     dict,
    response=None,
    player=None,
    session_memory=None,
) -> str:
    params = parameters or {}
    query  = params.get("query", "").strip()
    mode   = params.get("mode",  "search").lower().strip()
    items  = params.get("items", [])
    aspect = params.get("aspect", "general").strip() or "general"

    if not query and not items:
        return "Please provide a search query, sir."

    if items and mode != "compare":
        mode = "compare"

    if player:
        player.write_log(f"[Search] {query or ', '.join(items)}")

    print(f"[WebSearch] Query: {query!r}  Mode: {mode}")
    if mode == "compare":
        try:
            result = _compare(items or ([query] if query else []), aspect)
            print("[WebSearch] Gemini compare OK.")
            return result
        except Exception as e:
            print(f"[WebSearch] Gemini compare failed ({e}) - trying DDG...")
            all_results: dict[str, list] = {}
            for item in items or ([query] if query else []):
                try:
                    all_results[item] = _ddg_search(f"{item} {aspect}", max_results=3)
                except Exception:
                    all_results[item] = []

            lines = [f"Comparison — {aspect.upper()}", "─" * 40]
            for item in items or ([query] if query else []):
                lines.append(f"\n▸ {item}")
                for r in all_results.get(item, [])[:2]:
                    if r.get("snippet"):
                        lines.append(f"  • {r['snippet']}")
            return "\n".join(lines).strip()

    try:
        results = _ddg_search(query)
        if results:
            if player and hasattr(player, "show_hud_operation"):
                try:
                    sources = [r.get("url") or r.get("title") for r in results[:4] if r.get("url") or r.get("title")]
                    player.show_hud_operation("WEB INTELLIGENCE", f"Retrieved {len(results)} sources for '{query[:30]}'", sources=sources, tool="SEARCH")
                except Exception:
                    pass
            result = _format_ddg(query, results)
            if player and hasattr(player, "show_hud_deliverable"):
                try:
                    bullets = [r.get("title") for r in results[:4] if r.get("title")]
                    player.show_hud_deliverable(f"SEARCH: {query[:25].upper()}", bullets=bullets, kind="search")
                except Exception:
                    pass
            print(f"[WebSearch] DDG OK: {len(results)} result(s).")
            return result
        print("[WebSearch] DDG returned no results, trying Gemini...")
    except Exception as e:
        print(f"[WebSearch] DDG search failed ({e}) - trying Gemini...")
        try:
            result = _gemini_search(query)
            print("[WebSearch] Gemini search OK.")
            return result
        except Exception as gemini_error:
            print(f"[WebSearch] Gemini search failed ({gemini_error})")
            return f"Search failed, sir: {gemini_error}"

    try:
        result = _gemini_search(query)
        print("[WebSearch] Gemini search OK.")
        return result
    except Exception:
        return _format_ddg(query, results)
def _news(query: str = "") -> str:
    """Top headlines for the opening briefing. Never raises."""
    query = (query or "top world news today").strip()
    try:
        results = _ddg_news(query, max_results=6)
    except Exception as e:
        return f"Search failed: {e}"
    if not results:
        return f"No news found for: {query}"
    lines = [f"Top headlines for: {query}\n"]
    for i, r in enumerate(results, 1):
        head = f"{i}. {r['title']}" + (f" ({r['date']})" if r.get("date") else "")
        lines.append(head)
        if r.get("snippet"):
            lines.append(f"   {r['snippet']}")
        if r.get("url"):
            lines.append(f"   {r['url']}")
        lines.append("")
    return "\n".join(lines).strip()

# ── OPERO tool registration ───────────────────────────────────────────────────
TOOL = {
    "name": "web_search",
    "description": (
        "Live web research: DuckDuckGo search with snippets, Gemini answer synthesis, "
        "and side-by-side comparison of several items. Use for any factual, current, "
        "product, price, news or 'search the web' request. Results are mirrored to the "
        "on-screen content panel."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "query": {"type": "STRING", "description": "Search query."},
            "mode": {"type": "STRING", "description": "search (default) | compare"},
            "items": {
                "type": "ARRAY",
                "items": {"type": "STRING"},
                "description": "Two or more items to compare; supplying this forces mode=compare.",
            },
            "aspect": {
                "type": "STRING",
                "description": "Comparison aspect for mode=compare, e.g. price, performance, camera.",
            },
        },
        "required": [],
    },
    "handler": web_search,
}
