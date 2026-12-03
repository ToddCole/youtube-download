"""Enrich the stories Haiku kept: demand, MFO coverage, GSC position,
freshness and the person's facts. The output is what Sonnet judges.

Demand uses OpenSEO through seo_opportunity.py (7-day cache, shared daily
credit cap). At most MAX_KEYWORDS new (uncached) keywords a run. Keywords
are served in rounds: every story's most likely search first, then each
story's next one, so the budget can't all go to the first ten stories.
On 3 Dec it did: four of five picks went out with no numbers at all.
"""

from __future__ import annotations

import sqlite3
from datetime import date, datetime
from pathlib import Path

SCANNER_DIR = Path(__file__).resolve().parent.parent
TREND_DB = SCANNER_DIR / "trend_radar.db"
MAX_KEYWORDS = 40
US_WEIGHT = 0.25


def keywords_for(stories: list[dict], limit: int | None = None) -> list[str]:
    """Every story's searches, in rounds: first search of each story, then the
    second of each, and so on (at most four per story). fetch_demand applies
    the budget to the ones not already cached."""
    from demand import norm

    per_story = []
    for s in stories:
        qs = []
        for q in list(s.get("queries") or [])[:1] + [s["entity"]] + list(s.get("queries") or [])[1:3]:
            k = norm(q)
            if k and len(k) <= 80 and k not in qs:
                qs.append(k)
        per_story.append(qs)
    out: list[str] = []
    for r in range(max((len(q) for q in per_story), default=0)):
        for qs in per_story:
            if r < len(qs) and qs[r] not in out:
                out.append(qs[r])
    return out[:limit] if limit else out


def fetch_demand(keywords: list[str], client, ledger, db_path: Path = TREND_DB,
                 max_new: int = MAX_KEYWORDS) -> dict:
    """{(keyword, 'AU'|'US'): metrics} from cache, fetching up to max_new
    missing keywords (in the order given)."""
    from seo_opportunity import CreditCapReached, cached_metrics, ensure_tables, fetch_metrics

    conn = sqlite3.connect(db_path)
    ensure_tables(conn)
    errors = []
    if client is not None:
        missing = [k for k in keywords if any(cached_metrics(conn, k, loc) is False for loc in ("AU", "US"))]
        fetch = missing[:max_new]
        for loc in ("AU", "US"):
            try:
                fetch_metrics(conn, client, ledger, fetch, loc)
            except CreditCapReached as exc:
                errors.append(str(exc))
                break
            except Exception as exc:  # noqa: BLE001  (demand is a bonus, never fatal)
                errors.append(f"{exc.__class__.__name__}: {exc}"[:160])
                break
    metrics = {}
    for k in keywords:
        for loc in ("AU", "US"):
            m = cached_metrics(conn, k, loc)
            if isinstance(m, dict):
                metrics[(k, loc)] = m
    conn.close()
    return {"metrics": metrics, "errors": errors}


def _gsc_for(query: str, gsc_rows: list[dict]) -> dict | None:
    from demand import norm

    q = norm(query)
    best = None
    for r in gsc_rows:
        keys = r.get("keys") or []
        if keys and norm(keys[0]) == q and (best is None or (r.get("impressions") or 0) > (best.get("impressions") or 0)):
            best = r
    if not best:
        return None
    return {"position": round(best.get("position") or 0, 1), "impressions_28d": best.get("impressions"),
            "clicks_28d": best.get("clicks"), "page": (best.get("keys") or [None, None])[1]}


def enrich(story: dict, *, pages: list[dict], metrics: dict, gsc_rows: list[dict], today: date,
           page_slug: str | None = None) -> dict:
    """The compact candidate the judge sees. With page_slug (the page an
    UPDATE pick names), coverage is checked against that page."""
    from demand import norm, potential_clicks
    from desk import coverage
    from desk.people import age_on

    target = next((p for p in pages if page_slug and (p.get("slug") or "").strip("/") == page_slug.strip("/")), None)

    queries = []
    for q in [story["entity"]] + list(story.get("queries") or [])[:3]:
        k = norm(q)
        if not k or k in [x["query"] for x in queries]:
            continue
        au = (metrics.get((k, "AU")) or {}).get("search_volume")
        us = (metrics.get((k, "US")) or {}).get("search_volume")
        kd = (metrics.get((k, "AU")) or {}).get("keyword_difficulty")
        if target:
            cov = coverage.check(k, target)
        else:
            cov = coverage.coverage(k, pages, story["entity"] if story["kind"] in ("person", "mfo_subject") else None)
            if story["kind"] in ("person", "mfo_subject") and not coverage.is_answered(cov):
                # "2027 arnold classic lineup" on a Hadi Choopan story belongs to
                # /arnold-classic-2027/, not /hadi-choopan/.
                own = coverage.coverage(k, pages)
                if own.get("page") and own["page"] != cov.get("page") and not coverage.pages_for(story["entity"], [
                        p for p in pages if p.get("url") == own["page"]]):
                    cov = own
        queries.append({"query": k, "au": au, "us": us, "kd": kd,
                        "potential_clicks": potential_clicks(au or 0, us or 0, kd) if (au or us) else None,
                        "mfo": cov["status"], "mfo_page": (cov.get("page") or "").replace("https://mensfitnessonline.com.au", "") or None,
                        "evidence": (cov.get("evidence") or "")[:120] or None, "gsc": _gsc_for(k, gsc_rows)})
    times = sorted(t for t in ((i.get("published") or i.get("seen_at") or "") for i in story["items"]) if t)
    p = story.get("person") or {}
    facts = None
    if p:
        facts = {"name": p.get("name"), "age": age_on(p.get("birth_date"), today), "born": p.get("birth_date"),
                 "nationality": p.get("nationality"), "description": p.get("description"),
                 "height_cm": p.get("height_cm"), "sport": p.get("sport") or p.get("occupation")}
    signals = []
    for i in story["items"][:6]:
        signals.append({k: v for k, v in {
            "source": i.get("source"), "outlet": i.get("outlet"), "text": (i.get("term") or "")[:160],
            "detail": (i.get("detail") or i.get("snippet") or "")[:200] or None, "traffic": i.get("traffic"),
            "when": i.get("when") or (i.get("published") or i.get("seen_at") or "")[:16] or None,
            "kind": i.get("kind") if i.get("source") == "calendar" else None}.items() if v})
    best = max((q for q in queries if q["potential_clicks"]), key=lambda q: q["potential_clicks"], default=None)
    return {"id": story["id"], "entity": story["entity"], "kind": story.get("judge_kind") or story["kind"],
            "why_kept": story.get("why"), "person": facts, "signals": signals, "sources": story["sources"],
            "first_seen": times[0][:16] if times else None, "latest": times[-1][:16] if times else None,
            "independent_sources": len(story["sources"]),
            "searches": queries, "best_potential_clicks": best["potential_clicks"] if best else None}


def gsc_rows_for(client, end: date) -> list[dict]:
    """Query x page rows for the 28 days to `end` (GSC lags ~3 days)."""
    from datetime import timedelta

    from seo_opportunity import gsc_rows

    if client is None:
        return []
    try:
        return gsc_rows(client, startDate=(end - timedelta(days=27)).isoformat(), endDate=end.isoformat(),
                        dimensions=["query", "page"], rowLimit=1000)
    except Exception:  # noqa: BLE001
        return []
