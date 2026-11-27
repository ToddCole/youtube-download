"""Read-only copy of MFO's published pages, with their text.

The public WordPress REST API, GET only (the scanner never writes to the
site). Cached in desk_pages.json and refreshed incrementally: only posts
modified since the last refresh are re-read. Used by:
- coverage.py: does a live page already answer a query?
- calendar.py: dated hooks stated on MFO's own pages (race days, releases).
"""

from __future__ import annotations

import html
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode

SCANNER_DIR = Path(__file__).resolve().parent.parent
CACHE = SCANNER_DIR / "desk_pages.json"
SITE = "https://mensfitnessonline.com.au"
FIELDS = "id,slug,link,date,modified,title,content,excerpt"
PER_PAGE = 50


def strip_html(raw: str) -> str:
    text = re.sub(r"(?is)<(script|style|figure|iframe)[^>]*>.*?</\1>", " ", raw or "")
    text = re.sub(r"(?i)</(p|h[1-6]|li|tr|div|table|blockquote)>", "\n", text)
    text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(text)
    return re.sub(r"[ \t\xa0]+", " ", re.sub(r"\n\s*\n+", "\n", text)).strip()


def headings(raw: str) -> list[str]:
    return [strip_html(h) for h in re.findall(r"(?is)<h[2-3][^>]*>(.*?)</h[2-3]>", raw or "")]


def _record(post: dict) -> dict:
    raw = (post.get("content") or {}).get("rendered") or ""
    return {"id": post.get("id"), "url": post.get("link"), "slug": post.get("slug"),
            "date": post.get("date"), "modified": post.get("modified"),
            "title": strip_html((post.get("title") or {}).get("rendered") or ""),
            "excerpt": strip_html((post.get("excerpt") or {}).get("rendered") or "")[:400],
            "headings": headings(raw), "text": strip_html(raw)}


def _fetch(params: dict) -> list[dict]:
    from desk.people import _get

    return _get(f"{SITE}/wp-json/wp/v2/posts?{urlencode(params)}") or []


def load(path: Path = CACHE) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and "pages" in data:
            return data
    except (OSError, ValueError):
        pass
    return {"refreshed_at": None, "pages": {}}


def refresh(path: Path = CACHE, full: bool = False) -> dict:
    """Pull posts modified since the last refresh (all of them the first time).
    Deleted posts drop out on a full refresh."""
    cache = load(path)
    since = None if full or not cache["pages"] else cache.get("refreshed_at")
    started = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
    seen: dict[str, dict] = {}
    page = 1
    while True:
        params = {"per_page": PER_PAGE, "page": page, "_fields": FIELDS, "orderby": "modified", "order": "desc"}
        if since:
            params["modified_after"] = since
        try:
            posts = _fetch(params)
        except Exception:  # noqa: BLE001  (past the last page WordPress answers 400)
            break
        if not posts:
            break
        for p in posts:
            r = _record(p)
            if r["url"]:
                seen[r["url"]] = r
        if len(posts) < PER_PAGE:
            break
        page += 1
    pages = {} if full else cache["pages"]
    pages.update(seen)
    out = {"refreshed_at": started, "pages": pages}
    path.write_text(json.dumps(out, ensure_ascii=False) + "\n", encoding="utf-8")
    return out


def pages_as_of(cache: dict, day_iso: str | None = None) -> list[dict]:
    """Pages published on or before `day_iso` (all if None). The backtest
    uses this so a replayed day can't see pages written later."""
    rows = list((cache.get("pages") or {}).values())
    if day_iso:
        rows = [p for p in rows if (p.get("date") or "") <= day_iso]
    return rows
