"""Demand layer for the free daily scan (26 Nov 2026).

Why: since paid scans stopped (14 Nov) no item in the digest carried a search
volume, so picks were judged by MFO's own impressions and gut feel. On 20 Nov
the digest showed "Netflix confirms Physical: Asia season 2" (9 outlets) and
"physical asia season 2: 158 impr #6.8" as two unrelated lines; "physical
asia" is 12,100/mo in AU. The winner page fell from #2 to #11-15 once news
pages took the query. This module:

1. puts AU + US volume and KD (OpenSEO, cached 7 days, daily credit cap) on
   trending items and rising searches, and ranks them by potential clicks;
2. joins news / trend items to entities MFO already ranks for in GSC and flags
   "EVENT ON A RANKING ENTITY"; if the event asks something the page's title
   doesn't answer (season 2 on a winner page), the action is a NEW PAGE;
3. flags GSC drops: queries whose position fell 4+ places in the last 3 days.

Run from seo_opportunity.py --free; the digest reads demand.load().
"""

from __future__ import annotations

import json
import re
import sqlite3
from datetime import date, timedelta
from pathlib import Path

SCANNER_DIR = Path(__file__).resolve().parent
TREND_DB = SCANNER_DIR / "trend_radar.db"
MFO = "https://mensfitnessonline.com.au"

MAX_KEYWORDS = 40            # per day, both markets; ~2 x (15 + 40) credits worst case, cache makes it far less
US_WEIGHT = 0.25             # MFO is an AU site, but US readers click too
CTR = {1: .28, 2: .15, 3: .10, 4: .07, 5: .05, 6: .04, 7: .03, 8: .025, 9: .02, 10: .018}
EASY_KD = 20
DROP_PLACES = 4
DROP_MIN_PRIOR_IMPR = 30     # impressions in the prior 7 days

_NUM = {"one": "1", "two": "2", "three": "3", "four": "4", "five": "5", "six": "6"}
# Sub-questions an event creates, most specific first ("season 2" beats "2027").
_EVENTS = [r"season \d+", r"part \d+", r"cast", r"release date", r"trailer", r"retire(?:s|ment|d)?",
           r"next fight", r"injur(?:y|ed)", r"winners?", r"world record", r"start list", r"tickets?", r"20[2-3]\d"]
# Trailing modifiers stripped to get the head entity of a search ("sam sulek height" -> "sam sulek").
_MODIFIER = re.compile(
    r"\s+(age|height|weight|stage weight|net worth|wife|girlfriend|partner|workout|diet|training|record|"
    r"winner|winners|cast|season \d+|20[2-3]\d|instagram|now|today|injury|retirement|prize money|"
    r"how old|how tall|news|update|results?)(\s+20[2-3]\d)?$")
_STOP = {"the", "a", "an", "of", "for", "to", "in", "on", "and", "is", "how", "what", "why", "does", "do", "with",
         "after", "best", "who", "will", "there", "be", "netflix", "confirms", "says", "new", "at", "by", "as",
         "his", "her", "their", "from", "into", "over", "more", "than", "this", "that", "it", "its"}


def norm(text: str | None) -> str:
    t = (text or "").lower().replace("’", "'").replace("‘", "'")
    t = re.sub(r"[\"“”:!?,.()\[\]|]", " ", t)
    t = re.sub(r"\b(season|part)\s+(one|two|three|four|five|six)\b", lambda m: f"{m.group(1)} {_NUM[m.group(2)]}", t)
    return re.sub(r"\s+", " ", t).strip()


def head(query: str) -> str:
    """The entity in a search: modifiers stripped from the end, repeatedly."""
    q = norm(query)
    prev = None
    while q != prev:
        prev, q = q, _MODIFIER.sub("", q).strip()
    return q


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+(?:'[a-z0-9]+)?", norm(text))


def event_phrase(text: str) -> str | None:
    t = norm(text)
    for pat in _EVENTS:
        m = re.search(rf"\b({pat})\b", t)
        if m:
            return m.group(1)
    return None


def quoted(text: str) -> list[str]:
    """Quoted titles of 2+ words ("‘Physical: Asia’"); one quoted word is usually a quote, not a title."""
    return [q for q in (norm(x) for x in re.findall(r"[\"'‘“]([^\"'’”]{3,40})[\"'’”]", text or ""))
            if len(q.split()) >= 2]


# --- GSC entity index --------------------------------------------------------

def entity_index(gsc_rows: list[dict]) -> dict[str, dict]:
    """head entity -> {impressions, pages{url: impr}, queries[...]} from GSC
    query x page rows. Only heads of 2+ words: one word matches too much."""
    index: dict[str, dict] = {}
    for row in gsc_rows:
        keys = row.get("keys") or []
        if not keys:
            continue
        q = norm(keys[0])
        h = head(q)
        if len([w for w in h.split() if w not in _STOP]) < 2:
            continue
        e = index.setdefault(h, {"impressions": 0, "pages": {}, "queries": []})
        impr = row.get("impressions") or 0
        e["impressions"] += impr
        if len(keys) > 1 and keys[1]:
            e["pages"][keys[1]] = e["pages"].get(keys[1], 0) + impr
        e["queries"].append({"query": q, "impressions": impr, "position": row.get("position"),
                             "page": keys[1] if len(keys) > 1 else None})
    for e in index.values():
        e["queries"].sort(key=lambda r: -(r["impressions"] or 0))
    return index


def match_entity(text: str, index: dict[str, dict]) -> str | None:
    """The ranking entity a headline / trend term is about: the entity whose
    every word appears in the text, most impressions first, longest on ties."""
    words = set(_words(text))
    best = None
    for h, e in index.items():
        hw = [w for w in h.split() if w not in _STOP]
        if hw and all(w in words for w in hw):
            key = (e["impressions"], len(hw))
            if best is None or key > best[0]:
                best = (key, h)
    return best[1] if best else None


def page_answers(page_url: str | None, phrase: str | None) -> bool:
    """Is the event phrase the page's primary topic? Judged on the slug, not
    the title: /physical-asia-winner/ had "Season 2?" in its title and still
    lost "physical asia season 2" to dedicated pages once the news broke."""
    if not phrase:
        return True
    if not page_url:
        return False
    slug_words = set(_words(page_url.rstrip("/").rsplit("/", 1)[-1].replace("-", " ")))
    return all(w in slug_words for w in phrase.split())


# --- Scoring -----------------------------------------------------------------

def potential_clicks(au: int, us: int, kd) -> int:
    target = 3 if kd is None or kd <= EASY_KD else 7
    return round((au + US_WEIGHT * us) * CTR[target])


def candidates(trending: dict | None, emerging: list[dict], index: dict[str, dict],
               pages_by_url: dict[str, dict]) -> list[dict]:
    """One row per item worth a volume check, before metrics."""
    import trending as trending_mod

    items: list[dict] = []
    seen: set[str] = set()
    pool = list(trending_mod.all_items(trending))
    for src in ("news", "google", "wikipedia"):
        pool += ((trending or {}).get("all") or {}).get(src) or []
    for it in pool:
        term = it.get("term") or ""
        key = norm(term)
        if not key or key in seen:
            continue
        seen.add(key)
        entity = match_entity(term, index)
        if not entity and not it.get("mfo"):
            continue  # unfiltered feed: only items on an entity MFO already ranks for
        phrase = event_phrase(term)
        if it.get("source") == "news":
            base = entity or (quoted(term)[0] if quoted(term) else None)
            kws = [base] if base else []
        else:
            base = entity or head(term)
            kws = [norm(term)] + ([base] if base != norm(term) and len(base.split()) >= 2 else [])
        if not kws:
            continue
        if phrase and base and phrase not in base:
            kws.append(f"{base} {phrase}")
        row = {"kind": "trend", "source": it.get("source"), "term": term, "url": it.get("url"),
               "traffic": it.get("traffic"), "keywords": kws, "entity": entity, "event": phrase}
        if entity:
            e = index[entity]
            page_url = max(e["pages"], key=e["pages"].get) if e["pages"] else None
            row.update({"ranking": True, "our_page": page_url, "our_queries": e["queries"][:3],
                        "new_page": bool(phrase) and not page_answers(page_url, phrase)})
        elif it.get("mfo_page"):
            row.update({"ranking": False, "our_page": it["mfo_page"]["url"], "our_queries": [],
                        "new_page": bool(phrase) and not page_answers(it["mfo_page"]["url"], phrase)})
        items.append(row)
    for r in emerging or []:
        q = norm(r.get("query"))
        if not q or q in seen:
            continue
        seen.add(q)
        h = head(q)
        items.append({"kind": "rising", "term": q, "keywords": [q] + ([h] if h != q and len(h.split()) >= 2 else []),
                      "entity": h, "event": event_phrase(q), "ranking": True, "our_page": r.get("page"),
                      "our_queries": [{"query": q, "impressions": r.get("impressions_7d"),
                                       "position": r.get("position"), "page": r.get("page")}],
                      "new_page": bool(event_phrase(q)) and not page_answers(r.get("page"), event_phrase(q))})
    return items


def keywords_to_fetch(items: list[dict], limit: int = MAX_KEYWORDS) -> list[str]:
    """Ranking entities and events first, then the rest, capped."""
    ordered = sorted(items, key=lambda i: (not i.get("ranking"), not i.get("event"), i["kind"] != "trend"))
    out: list[str] = []
    for i in ordered:
        for k in i["keywords"]:
            k = norm(k)
            if k and len(k) <= 80 and k not in out:
                out.append(k)
    return out[:limit]


def score(items: list[dict], metrics: dict[tuple[str, str], dict]) -> list[dict]:
    """metrics: {(keyword, 'AU'|'US'): {...}}. Adds volumes, best keyword,
    potential clicks and the action; returns items ranked by potential."""
    for i in items:
        best = None
        for k in i["keywords"]:
            k = norm(k)
            au = (metrics.get((k, "AU")) or {}).get("search_volume") or 0
            us = (metrics.get((k, "US")) or {}).get("search_volume") or 0
            kd = (metrics.get((k, "AU")) or {}).get("keyword_difficulty") or None
            if best is None or (au, us) > (best["au"], best["us"]):
                best = {"keyword": k, "au": au, "us": us, "kd": kd}
        i.update(best or {"keyword": None, "au": 0, "us": 0, "kd": None})
        i["potential"] = potential_clicks(i["au"], i["us"], i["kd"])
        i["action"] = action(i)
    items.sort(key=lambda i: (-(i["action"].startswith("NEW PAGE")), -i["potential"]))
    return items


def action(i: dict) -> str:
    page = (i.get("our_page") or "").replace(MFO, "")
    if i.get("new_page") and (i["au"] or i["us"]):
        return f"NEW PAGE within 24h: '{i.get('event')}' isn't what {page or 'our page'} answers; link it from there"
    if i.get("ranking") and page:
        return f"Update {page} today"
    if page:
        return f"Update {page}"
    if i["au"] >= 50 and (i["kd"] is None or i["kd"] <= EASY_KD):
        return "Write now: no MFO page"
    return "Small or hard: news value only"


# --- Drops -------------------------------------------------------------------

def drops(recent: list[dict], prior: list[dict], recent_days: int = 3, prior_days: int = 7) -> list[dict]:
    """(query, page) rows whose average position fell DROP_PLACES+ places."""
    before = {tuple(r.get("keys") or []): r for r in prior}
    out = []
    for r in recent:
        k = tuple(r.get("keys") or [])
        p = before.get(k)
        if not p or (p.get("impressions") or 0) < DROP_MIN_PRIOR_IMPR:
            continue
        pos_now, pos_then = r.get("position"), p.get("position")
        if not isinstance(pos_now, (int, float)) or not isinstance(pos_then, (int, float)):
            continue
        if pos_now - pos_then >= DROP_PLACES:
            out.append({"query": k[0], "page": k[1] if len(k) > 1 else None, "position_before": pos_then,
                        "position_now": pos_now, "impr_per_day_before": round(p["impressions"] / prior_days, 1),
                        "impr_per_day_now": round((r.get("impressions") or 0) / recent_days, 1)})
    out.sort(key=lambda d: -d["impr_per_day_before"])
    return out[:5]


def gsc_drops(client) -> list[dict]:
    from seo_opportunity import gsc_rows

    end = date.today() - timedelta(days=2)
    recent_start = end - timedelta(days=2)
    prior_end = recent_start - timedelta(days=1)
    prior_start = prior_end - timedelta(days=6)
    args = {"dimensions": ["query", "page"], "rowLimit": 1000, "dataState": "all"}
    recent = gsc_rows(client, startDate=recent_start.isoformat(), endDate=end.isoformat(), **args)
    prior = gsc_rows(client, startDate=prior_start.isoformat(), endDate=prior_end.isoformat(), **args)
    return drops(recent, prior)


# --- Run / store -------------------------------------------------------------

def ensure_table(conn: sqlite3.Connection) -> None:
    conn.execute("""CREATE TABLE IF NOT EXISTS seo_demand (
        id INTEGER PRIMARY KEY AUTOINCREMENT, computed_at TEXT NOT NULL, result_json TEXT NOT NULL)""")
    conn.commit()


def compute(client, ledger, db_path: Path = TREND_DB) -> dict:
    import trending as trending_mod
    from seo_opportunity import (CreditCapReached, cached_metrics, ensure_tables, fetch_metrics, gsc_rows,
                                 load_emerging, load_mfo_pages, utc_now)

    trending = trending_mod.load_recent(db_path=db_path)
    emerging = (load_emerging(db_path) or {}).get("rows") or []
    index = entity_index(gsc_rows(client, dateRange="last_28_days", dimensions=["query", "page"], rowLimit=1000))
    pages_by_url = {p.get("url"): p for p in load_mfo_pages() if isinstance(p, dict)}
    items = candidates(trending, emerging, index, pages_by_url)
    keywords = keywords_to_fetch(items)
    conn = sqlite3.connect(db_path)
    ensure_tables(conn)
    errors = []
    for loc in ("AU", "US"):
        try:
            fetch_metrics(conn, client, ledger, keywords, loc)
        except CreditCapReached as exc:
            errors.append(str(exc))
            break
    metrics = {}
    for k in keywords:
        for loc in ("AU", "US"):
            m = cached_metrics(conn, k, loc)
            if isinstance(m, dict):
                metrics[(k, loc)] = m
    ranked = score(items, metrics)
    try:
        drop_rows = gsc_drops(client)
    except Exception as exc:  # noqa: BLE001  (drops are a bonus)
        drop_rows, _ = [], errors.append(f"drops: {exc}")
    result = {"computed_at": utc_now(), "items": ranked[:30], "drops": drop_rows, "errors": errors,
              "keywords": len(keywords)}
    ensure_table(conn)
    conn.execute("INSERT INTO seo_demand (computed_at, result_json) VALUES (?, ?)", (result["computed_at"], json.dumps(result)))
    conn.commit()
    conn.close()
    return result


def load(db_path: Path = TREND_DB) -> dict | None:
    if not db_path.exists():
        return None
    conn = sqlite3.connect(db_path)
    try:
        ensure_table(conn)
        row = conn.execute("SELECT result_json FROM seo_demand ORDER BY id DESC LIMIT 1").fetchone()
    finally:
        conn.close()
    return json.loads(row[0]) if row else None
