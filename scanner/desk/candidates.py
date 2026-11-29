"""Merge every feed into stories, one per entity, then enrich them.

gather()  pools the feeds for the 24 hours before `run_at` (now, or a past
          morning in the backtest): trending snapshots (Google Trends AU,
          Wikipedia AU, Netflix, Reddit, YouTube, most-covered news),
          GSC rising searches, the people watcher, the calendar and the
          competitor first-movers.
cluster() resolves each item to an entity (a person MFO covers, an MFO
          page subject, a Wikipedia article, a name in a headline) and
          merges items about the same entity across sources.
enrich()  adds demand (OpenSEO AU+US volume and KD), MFO coverage per
          query (coverage.py) and freshness (first seen, how many sources).
"""

from __future__ import annotations

import json
import re
import sqlite3
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

SCANNER_DIR = Path(__file__).resolve().parent.parent
TREND_DB = SCANNER_DIR / "trend_radar.db"
SOURCES = ("google", "wikipedia", "netflix", "reddit", "youtube", "news")
MAX_STORIES = 600
FEED_HOURS = 36

_STOP = {"the", "a", "an", "of", "for", "to", "in", "on", "and", "is", "how", "what", "why", "does", "do", "with",
         "after", "best", "who", "will", "be", "says", "new", "at", "by", "as", "his", "her", "from", "into", "over",
         "more", "this", "that", "it", "its", "vs", "v", "live", "watch", "video", "official", "news", "update"}
_CAP_RUN = re.compile(r"(?<![\w'’])([A-Z][a-zà-ÿ'’.-]+(?:\s+(?:[A-Z][a-zà-ÿ'’.-]+|de|da|van|von|el|al)){1,2})")
_NOT_LEAD = {"The", "A", "An", "How", "Why", "What", "When", "Who", "Watch", "Breaking", "Live", "New", "Report",
             "Exclusive", "Update", "Video", "Photos", "Inside", "Meet", "This", "These", "Here", "After", "Before",
             "Netflix", "Former", "Ex", "Aussie", "Australian", "Australia", "American", "British", "World", "UFC",
             "NRL", "AFL", "NBA", "NFL", "Olympic", "Olympics", "Premier", "League", "Champions", "Fox", "Sports"}


def norm(text: str | None) -> str:
    from demand import norm as dnorm

    return dnorm(text)


def words(text: str | None) -> list[str]:
    return [w for w in re.findall(r"[a-z0-9]+", norm(text).replace("'", "")) if w not in _STOP]


# --- Gather ---------------------------------------------------------------------

def _snapshots(run_at: datetime, hours: int, db_path: Path) -> list[dict]:
    since = (run_at - timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")
    until = run_at.strftime("%Y-%m-%dT%H:%M:%SZ")
    conn = sqlite3.connect(db_path)
    try:
        rows = conn.execute("SELECT result_json FROM trending WHERE computed_at > ? AND computed_at <= ? ORDER BY id DESC",
                            (since, until)).fetchall()
    except sqlite3.OperationalError:
        rows = []
    finally:
        conn.close()
    return [json.loads(r[0]) for r in rows]


def trending_items(run_at: datetime, hours: int = 24, db_path: Path = TREND_DB) -> list[dict]:
    """Every item every snapshot saw, MFO-matched or not, newest sighting kept,
    with how many snapshots saw it (staying power)."""
    seen: dict[tuple[str, str], dict] = {}
    for snap in _snapshots(run_at, hours, db_path):
        lists = [(s, snap.get(s) or []) for s in SOURCES] + [(s, (snap.get("all") or {}).get(s) or []) for s in SOURCES]
        for src, items in lists:
            for it in items:
                key = (src, norm(it.get("term")))
                if not key[1]:
                    continue
                if key in seen:
                    seen[key]["sightings"] += 1
                    continue
                seen[key] = {**it, "source": src, "sightings": 1, "seen_at": snap.get("computed_at")}
    return list(seen.values())


def rising_items(run_at: datetime, db_path: Path = TREND_DB) -> list[dict]:
    """GSC rising searches stored by seo_opportunity.py on or before run_at."""
    conn = sqlite3.connect(db_path)
    try:
        row = conn.execute("SELECT rows_json, computed_at FROM seo_emerging WHERE computed_at <= ? ORDER BY id DESC LIMIT 1",
                           (run_at.strftime("%Y-%m-%dT%H:%M:%SZ"),)).fetchone()
    except sqlite3.OperationalError:
        row = None
    finally:
        conn.close()
    if not row:
        return []
    return [{"source": "gsc_rising", "term": r["query"], "url": r.get("page"),
             "traffic": f"{r.get('impressions_7d')} impressions this week at #{r.get('position')}",
             "mfo_page": {"url": r["page"]} if r.get("page") else None, "gsc": r} for r in json.loads(row[0])]


def evergreen_items(run_at: datetime, db_path: Path = TREND_DB) -> list[dict]:
    """MFO pages sitting at #5-20 on Google (evergreen.py stores them in the
    seo_free step, before the Desk runs). A refresh is a quiet-day pick."""
    import evergreen

    day = (run_at + timedelta(hours=10)).date()
    try:
        ideas = evergreen.load(evergreen.free_scan(day)["_scan_id"], db_path)
    except sqlite3.OperationalError:
        ideas = []
    out = []
    for i in ideas:
        if i.get("kind") != "refresh" or not i.get("queries"):
            continue
        q = i["queries"][0]
        out.append({"source": "evergreen", "term": q["query"], "url": i.get("url"),
                    "traffic": f"MFO ranks #{q['position']:g} on Google for it ({q['impressions']} impressions in 28 days)",
                    "mfo_page": {"url": i.get("url")}, "headline": i.get("title")})
    return out


def feed_items(run_at: datetime, hours: int = FEED_HOURS, db_path: Path = TREND_DB) -> list[dict]:
    """Every headline the collector stored in the last `hours`: MFO's beats
    (Google News searches), fitness and health RSS, research feeds, creator
    YouTube. Health and science stories mostly arrive only here."""
    since = (run_at - timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")
    until = run_at.strftime("%Y-%m-%dT%H:%M:%SZ")
    conn = sqlite3.connect(db_path)
    try:
        rows = conn.execute("SELECT title, source_name, url, published_at, first_seen_at, lane FROM raw_signals "
                            "WHERE first_seen_at > ? AND first_seen_at <= ? ORDER BY first_seen_at DESC",
                            (since, until)).fetchall()
    except sqlite3.OperationalError:
        rows = []
    finally:
        conn.close()
    out, seen = [], set()
    for title, src, url, published, first_seen, lane in rows:
        t = re.sub(r"\s+-\s+[^-]{2,40}$", "", title or "").strip()
        key = norm(t)
        if not key or key in seen:
            continue
        seen.add(key)
        beat = re.match(r"Beat \(([^)]+)\)", src or "")
        out.append({"source": "feed", "term": t, "url": url, "outlet": (beat.group(1) + " beat") if beat else src,
                    "published": published or first_seen, "lane": lane})
    return out


def gather(run_at: datetime, *, pages: list[dict], people_cache: dict, competitor_items: list[dict] | None = None,
           people_spikes: list[dict] | None = None, db_path: Path = TREND_DB) -> list[dict]:
    from desk import calendar

    local_day = (run_at + timedelta(hours=10)).date()  # AEST morning
    items = trending_items(run_at, db_path=db_path) + rising_items(run_at, db_path) + feed_items(run_at, db_path=db_path) + evergreen_items(run_at, db_path)
    items += calendar.hooks(pages, people_cache, local_day)
    items += people_spikes or []
    items += competitor_items or []
    return items


# --- Entity resolution and clustering ------------------------------------------------

# Health topics that arrive as many differently-worded wire stories.
TOPICS = {"glp-1 drugs": r"\bglp-?1\b|ozempic|wegovy|mounjaro|semaglutide|tirzepatide|orforglipron|foundayo|zepbound",
          "creatine": r"\bcreatine\b", "peptides": r"\bpeptides?\b", "protein": r"\bprotein (?:powder|shake|bar)s?\b|\bwhey\b",
          "testosterone": r"\btestosterone\b|\btrt\b", "steroids": r"\bsteroids?\b|\bpeds?\b"}
_TOPIC_RES = {k: re.compile(v, re.I) for k, v in TOPICS.items()}


class Resolver:
    """Text -> (entity name, kind, person) using what MFO already knows first."""

    def __init__(self, pages: list[dict], people_cache: dict, gsc_index: dict | None = None):
        self.people = list((people_cache.get("people") or {}).values())
        self.people_words = [(set(words(p["name"])), p) for p in self.people if len(words(p["name"])) >= 2]
        self.gsc_index = gsc_index or {}
        self.pages = pages
        # Subjects MFO has pages on: slug heads of 2+ words ("physical-asia-season-2" -> "physical asia").
        from demand import head

        heads = {}
        for p in pages:
            h = head((p.get("slug") or "").replace("-", " "))
            hw = words(h)
            if 2 <= len(hw) <= 4:
                heads.setdefault(" ".join(hw), p)
        self.page_heads = heads

    def resolve(self, item: dict) -> tuple[str, str, dict | None]:
        if item.get("person"):
            p = item["person"]
            return norm(p["name"]), "person", p
        text = " ".join(str(item.get(k) or "") for k in ("term", "detail", "snippet"))
        tw = set(words(text))
        for pw, person in self.people_words:
            if pw <= tw:
                return norm(person["name"]), "person", person
        if self.gsc_index:
            from demand import match_entity

            ent = match_entity(item.get("term") or "", self.gsc_index)
            if ent:
                return ent, "mfo_subject", None
        best = None
        for h, page in self.page_heads.items():
            hw = set(h.split())
            if hw <= tw and (best is None or len(hw) > len(best.split())):
                best = h
        if best:
            return best, "mfo_subject", None
        if item.get("source") == "wikipedia":
            name = re.sub(r"\s*\(.*\)$", "", item.get("term") or "")
            desc = (item.get("detail") or "").lower()
            kind = "person" if re.search(r"\b(born|player|athlete|actor|actress|footballer|boxer|fighter|singer|"
                                         r"runner|swimmer|cricketer|politician|presenter|bodybuilder)\b", desc) else "topic"
            return norm(name), kind, None
        if item.get("source") in ("google", "gsc_rising", "evergreen"):
            from demand import head

            return head(item.get("term") or ""), "query", None
        for topic, rx in _TOPIC_RES.items():
            if rx.search(text):
                return topic, "topic", None
        names = [m.group(1) for m in _CAP_RUN.finditer(item.get("term") or "") if m.group(1).split()[0] not in _NOT_LEAD]
        if names:
            return norm(names[0]), "named", None
        from demand import quoted

        q = quoted(item.get("term") or "")
        if q:
            return q[0], "title", None
        return " ".join(words(item.get("term"))[:4]), "headline", None


def _merge_key(a: str, b: str) -> bool:
    wa, wb = set(a.split()), set(b.split())
    small = wa if len(wa) <= len(wb) else wb
    return len(small) >= 2 and small <= (wa | wb) and small <= (wb if small is wa else wa)


def cluster(items: list[dict], resolver: Resolver) -> list[dict]:
    stories: dict[str, dict] = {}
    for it in items:
        key, kind, person = resolver.resolve(it)
        if not key:
            continue
        target = stories.get(key)
        if target is None:
            for k in stories:
                if _merge_key(k, key):
                    target = stories[k]
                    break
        if target is None and kind in ("headline", "named", "title"):
            tw = set(words(it.get("term")))
            for st in stories.values():
                if st["kind"] in ("headline", "named", "title") and tw:
                    ow = set(words(st["items"][0].get("term")))
                    if len(tw & ow) / max(len(tw | ow), 1) >= 0.35:
                        target = st
                        break
        if target is None:
            target = stories[key] = {"entity": key, "kind": kind, "person": person, "items": []}
        if person and not target.get("person"):
            target.update(person=person, kind="person")
        target["items"].append(it)
    out = list(stories.values())
    for s in out:
        s["sources"] = sorted({i.get("source") for i in s["items"]})
        s["signal"] = _signal(s)
    out.sort(key=lambda s: -s["signal"])
    for n, s in enumerate(out[:MAX_STORIES], 1):
        s["id"] = f"S{n}"
    return out[:MAX_STORIES]


def _signal(story: dict) -> float:
    """Rough pre-judge order: how many independent sources, how much traffic,
    and whether it's on MFO's own turf (a calendar hook, GSC, a person we cover)."""
    srcs = story["sources"]
    score = 10 * len(srcs)
    for i in story["items"]:
        score += min((i.get("score") or 0) / 500, 20) + 2 * (i.get("sightings") or 1)
        if i.get("mfo"):
            score += 8
    if "calendar" in srcs:
        score += 25
    if "people_watch" in srcs or story.get("person"):
        score += 15
    if "gsc_rising" in srcs or "evergreen" in srcs:
        score += 10
    if srcs == ["feed"] and len(story["items"]) == 1:
        score -= 5  # one headline in one feed: the weakest signal there is
    return round(score, 1)


# --- Compact view for the models -------------------------------------------------------

def brief_line(story: dict, limit: int = 3) -> dict:
    """What the pre-filter sees: small on purpose."""
    heads = []
    for i in story["items"][:limit]:
        heads.append({"source": i.get("source"), "outlet": i.get("outlet"), "text": (i.get("term") or "")[:140],
                      "detail": (i.get("detail") or i.get("snippet") or "")[:140] or None, "traffic": i.get("traffic")})
    p = story.get("person") or {}
    return {"id": story["id"], "entity": story["entity"], "kind": story["kind"],
            "who": (p.get("description") or None), "sources": story["sources"], "items": heads}
