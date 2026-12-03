"""Competitor first-movers: what the outlets that rank against MFO published
in the last 48 hours, on body / fitness / fight / race subjects.

The outlets come from OpenSEO SERP competitors on MFO's top queries (run
27 Nov 2026, AU market): fight sites for profiles, Men's Health and Muscle &
Fitness for celebrity training, AU sport desks for local athletes, running
calendars for races. Each is read through Google News search with
site: and after:/before: dates, so it costs nothing and the backtest can
replay any past day. A story there about something MFO has no page on (or
a page with a gap) is a candidate.

Edit desk_competitors.json to add or drop an outlet.
"""

from __future__ import annotations

import html
import json
import re
from datetime import date, datetime, timedelta
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import quote_plus

SCANNER_DIR = Path(__file__).resolve().parent.parent
CONFIG = SCANNER_DIR / "desk_competitors.json"
GNEWS = "https://news.google.com/rss/search?q={q}&hl=en-AU&gl=AU&ceid=AU:en"

DEFAULT = {
    "_notes": "Outlets ranking against MFO (OpenSEO SERP competitors, 27 Nov 2026). 'terms' narrows each to body/fitness stories.",
    "body_terms": ["workout", "trains", "training", "diet", "muscle", "body", "weight", "fitness", "strongest",
                   "record", "marathon", "ultra", "UFC", "boxing", "fight", "knockout", "bodybuilder", "strongman",
                   "HYROX", "Olympic", "transformation", "dies", "injury", "retire"],
    "outlets": [
        {"name": "Men's Health", "site": "menshealth.com", "terms": "all"},
        {"name": "Muscle & Fitness", "site": "muscleandfitness.com", "terms": "all"},
        {"name": "Generation Iron", "site": "generationiron.com", "terms": "all"},
        {"name": "ESPN Australia", "site": "espn.com.au", "terms": "body"},
        {"name": "Fox Sports AU", "site": "foxsports.com.au", "terms": "body"},
        {"name": "news.com.au sport", "site": "news.com.au", "terms": "body"},
        {"name": "Sherdog", "site": "sherdog.com", "terms": "all"},
        {"name": "MMA Fighting", "site": "mmafighting.com", "terms": "all"},
        {"name": "Guardian Australia sport", "site": "theguardian.com/sport", "terms": "body"},
        {"name": "ABC sport", "site": "abc.net.au/news/sport", "terms": "body"},
        {"name": "Running Calendar AU", "site": "runningcalendar.com.au", "terms": "all"},
        {"name": "Runner's Tribe", "site": "runnerstribe.com", "terms": "all"},
    ],
}


def config(path: Path = CONFIG) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        path.write_text(json.dumps(DEFAULT, indent=2) + "\n", encoding="utf-8")
        return DEFAULT


def query(outlet: dict, terms: list[str], day: date, days: int = 2) -> str:
    q = f"site:{outlet['site']}"
    if outlet.get("terms") == "body":
        q += " (" + " OR ".join(f'"{t}"' if " " in t else t for t in terms) + ")"
    after = (day - timedelta(days=days)).isoformat()
    return f"{q} after:{after} before:{(day + timedelta(days=1)).isoformat()}"


def parse_rss(xml: str, outlet: str) -> list[dict]:
    out = []
    for item in re.findall(r"<item>(.*?)</item>", xml, re.S):
        title = html.unescape(re.sub(r"<[^>]+>", "", (re.search(r"<title>(.*?)</title>", item, re.S) or [None, ""])[1]))
        link = (re.search(r"<link>(.*?)</link>", item, re.S) or [None, ""])[1]
        pub = (re.search(r"<pubDate>(.*?)</pubDate>", item, re.S) or [None, ""])[1]
        m = re.search(r"\s+-\s+([^-]{2,40})$", title)  # " - Fox Sports"
        by = m.group(1).strip() if m else None
        title = title[:m.start()].strip() if m else title.strip()
        try:
            published = parsedate_to_datetime(pub).isoformat()
        except (TypeError, ValueError):
            published = None
        if title:
            out.append({"source": "competitor", "outlet": outlet if outlet != "news search" else (by or outlet),
                        "term": title, "url": link,
                        "published": published, "traffic": f"{outlet}, first-mover"})
    return out


def fetch(day: date, cfg: dict | None = None, get=None, cutoff: datetime | None = None) -> list[dict]:
    """Competitor posts from the 48 hours before `day` (the run's morning).
    `cutoff` drops anything published after the run time (backtest)."""
    from trending import http_get

    cfg = cfg or config()
    get = get or (lambda url: http_get(url, timeout=30).decode("utf-8", errors="replace"))
    out = []
    for outlet in cfg.get("outlets") or []:
        url = GNEWS.format(q=quote_plus(query(outlet, cfg.get("body_terms") or [], day)))
        try:
            items = parse_rss(get(url), outlet["name"])
        except Exception:  # noqa: BLE001  (one outlet failing never stops the run)
            continue
        floor = (day - timedelta(days=3)).isoformat()
        items = [i for i in items if i["published"] and i["published"][:10] >= floor]  # Google News ignores after: sometimes
        if cutoff:
            items = [i for i in items if i["published"] <= cutoff.isoformat()]
        # Google News returns relevance order; keep the newest 25, or a busy
        # outlet's last day falls off (replay of 3 Dec: 22 ESPN and 14 Sherdog
        # stories from the last 24 hours lost to older ones).
        items.sort(key=lambda i: i["published"], reverse=True)
        out += items[:25]
    return out


def news_for(name: str, day: date, cutoff: datetime | None = None, get=None, limit: int = 4) -> list[dict]:
    """Why is this name moving? Headlines naming it from the 3 days before
    `day` (Google News, date-bounded, so the backtest can replay it)."""
    from trending import http_get

    get = get or (lambda url: http_get(url, timeout=30).decode("utf-8", errors="replace"))
    q = f'"{name}" after:{(day - timedelta(days=3)).isoformat()} before:{(day + timedelta(days=1)).isoformat()}'
    try:
        items = parse_rss(get(GNEWS.format(q=quote_plus(q))), "news search")
    except Exception:  # noqa: BLE001
        return []
    floor = (day - timedelta(days=4)).isoformat()
    items = [i for i in items if i["published"] and i["published"][:10] >= floor
             and (not cutoff or i["published"] <= cutoff.isoformat())]
    for i in items:
        i["source"] = "news_search"
        i["traffic"] = f"{i['outlet']}, news"
    return items[:limit]
