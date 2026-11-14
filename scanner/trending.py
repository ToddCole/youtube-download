"""Trending now: what Australians are searching for and watching, matched
to MFO's pages and topics. Free sources only, no Claude:

  * Google Trends "Trending now" for Australia (RSS, refreshed through the day)
  * Wikipedia pages with a sudden jump in Australian views (Wikimedia API)
  * Netflix Top 10 TV in Australia, new this week (Netflix's public TSV)
  * Reddit: r/popular (Australia) plus fitness and footy subs, by upvotes
    per hour (needs REDDIT_CLIENT_ID / REDDIT_CLIENT_SECRET, free)
  * YouTube: the AU most-popular charts, plus MFO-topic searches twice a day
    by views per hour (needs YOUTUBE_API_KEY, free)
  * News, most covered: stories 3+ outlets ran in 48h, from the feeds the
    collector already gathers

Two views: "for MFO" (only items matching an MFO page or topic) and
"everywhere" (the top of every source, unfiltered), plus subjects showing
up on two or more platforms at once. A source without its key is skipped.

  python3 trending.py              # compute and store
  python3 trending.py --dry-run    # print, store nothing
  python3 trending.py --dry-run --all
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import os
import re
import sqlite3
import ssl
import sys
import time
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

import settings  # noqa: F401  (loads .env: the Reddit and YouTube keys)

SCANNER_DIR = Path(__file__).resolve().parent
TREND_DB = SCANNER_DIR / "trend_radar.db"
MFO_INDEX = SCANNER_DIR / "mfo_index.json"
NETFLIX_CACHE = SCANNER_DIR / "reports" / "netflix-top10-countries.tsv"
NETFLIX_MAX_AGE_HOURS = 24

GOOGLE_TRENDS_RSS = "https://trends.google.com/trending/rss?geo=AU"
WIKI_TOP_AU = "https://wikimedia.org/api/rest_v1/metrics/pageviews/top-per-country/AU/all-access/{y}/{m:02d}/{d:02d}"
WIKI_API = "https://en.wikipedia.org/w/api.php"
NETFLIX_TSV = "https://www.netflix.com/tudum/top10/data/all-weeks-countries.tsv"
USER_AGENT = "mfo-editorial-desk/1.0 (trending scanner)"

WIKI_BASELINE_DAYS = 7
WIKI_SPIKE_RATIO = 3.0       # today's views vs the article's average over the baseline days
WIKI_MIN_VIEWS = 1500        # AU views (Wikimedia rounds up) to count at all
MAX_ITEMS = {"google": 10, "wikipedia": 10, "netflix": 6}

# MFO's topics. A Trends search (with its news headlines), a Wikipedia
# description or a Netflix show title must hit one of these to count.
TOPIC_TERMS = {
    "Training and gyms": ["workout", "gym", "fitness", "strength training", "weightlifting", "bench press",
                          "deadlift", "squat", "personal trainer", "crossfit", "hyrox", "pilates", "calisthenics"],
    "Bodybuilding and strength sport": ["bodybuild", "mr olympia", "olympia", "physique", "strongman",
                                        "powerlift", "arm wrestl", "steroid"],
    "Fitness TV": ["physical 100", "physical:", "100 physique", "the challenge", "american gladiators",
                   "gladiators", "ninja warrior", "the biggest loser", "squid game"],
    "Endurance": ["marathon", "ultramarathon", "ultra runner", "backyard ultra", "triathlon", "ironman",
                  "cyclist", "swimmer"],
    "Combat sport": ["ufc", "boxer", "boxing", "mixed martial", "mma", "kickboxer", "wrestler"],
    "Australian football codes": ["nrl", "afl", "rugby league", "rugby union", "wallabies", "state of origin",
                                  "australian rules"],
    "Diet, weight loss and supplements": ["diet", "weight loss", "ozempic", "wegovy", "mounjaro", "glp-1",
                                          "semaglutide", "tirzepatide", "protein", "creatine", "supplement",
                                          "peptide", "testosterone", "tga"],  # not bare "recall": car recalls
    "Health and longevity": ["heart attack", "cardiac arrest", "longevity", "men's health", "cancer screening",
                             "prostate"],
}
_TOPIC_RES = {topic: re.compile(r"\b(?:" + "|".join(re.escape(t) for t in terms) + r")", re.I)
              for topic, terms in TOPIC_TERMS.items()}
# Any athlete or Olympian; other sportspeople only when Australian (a
# trending English football manager isn't an MFO story, Ash Barty might be).
# Cricketers left out: a Test series floods the list with no fitness angle.
_TOPIC_RES["Athletes"] = re.compile(
    r"\b(?:athlete|olympian|paralympian|australian [\w ]{0,30}?(?:footballer|swimmer|tennis player|"
    r"sprinter|surfer|cyclist|basketball player|golfer|racing driver|jockey))", re.I)

# Wikipedia articles that are never news (and sports fixtures/seasons, which
# spike every week without being a story).
_WIKI_SKIP = re.compile(r"^(Main_Page|Special:|Wikipedia:|Portal:|File:|Help:|Talk:|Category:|Template:|User:|"
                        r"Deaths_in_|List_of_|\d{4}(–\d{2,4})?_)", re.I)
_STOPWORDS = {"the", "and", "for", "with", "from", "how", "what", "who", "why", "vs", "of", "in", "on", "at",
              "to", "a", "an", "is", "his", "her", "new", "2025", "2026", "2027", "season", "film", "tv", "series"}


# --- HTTP -------------------------------------------------------------------

def _context() -> ssl.SSLContext:
    try:
        import certifi

        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        return ssl.create_default_context()


def http_get(url: str, timeout: int = 30) -> bytes:
    request = Request(url, headers={"User-Agent": USER_AGENT})
    with urlopen(request, timeout=timeout, context=_context()) as response:
        return response.read()


# --- Matching -----------------------------------------------------------------

def _tokens(text: str | None) -> list[str]:
    return [t for t in re.findall(r"[a-z0-9]+", (text or "").lower().replace("'", "")) if t not in _STOPWORDS]


def topics_for(*texts: str | None) -> list[str]:
    blob = " ".join(t for t in texts if t)
    return [topic for topic, rx in _TOPIC_RES.items() if rx.search(blob)]


def load_pages(path: Path = MFO_INDEX) -> list[dict]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    pages = data.get("pages") if isinstance(data, dict) else data
    return [p for p in pages or [] if isinstance(p, dict) and p.get("url")]


def mfo_page_for(term: str, pages: list[dict]) -> dict | None:
    """The MFO page whose slug or title contains every word of `term`
    (e.g. "abdul el sayed" -> /abdul-el-sayed-workout/). Single-word terms
    need an exact slug-word hit, so "magic" doesn't match everything."""
    words = _tokens(term)
    if len(words) < 2:  # one word ("body", "magic") matches far too much
        return None
    best = None
    for page in pages:
        page_words = set(_tokens(page.get("slug"))) | set(_tokens(page.get("title")))
        if all(w in page_words for w in words):
            # Prefer the shortest slug: the page *about* the term, not one that mentions it.
            if best is None or len(page.get("slug") or "") < len(best.get("slug") or ""):
                best = page
    return {"url": best["url"], "title": best.get("title")} if best else None


_FIXTURE = re.compile(r"\b(?:vs?|versus|results?|scores?|fixtures?|ladder|draw|live stream)\b\.?", re.I)


def classify(term: str, context: list[str], pages: list[dict]) -> dict | None:
    """{"mfo_page", "topics"} when the item lines up with MFO, else None.
    Match fixtures and scoreboards ("england vs japan", "rugby results")
    are results, not stories: skipped."""
    if _FIXTURE.search(term):
        return None
    page = mfo_page_for(term, pages)
    topics = topics_for(term, *context)
    if not page and not topics:
        return None
    return {"mfo_page": page, "topics": topics}


def tag(item: dict, term: str, context: list[str], pages: list[dict]) -> dict:
    """Adds the MFO lens to an item: mfo_page / topics, and "mfo" True when
    it lines up with MFO. Nothing is dropped here; compute() filters."""
    match = classify(term, context, pages)
    item.update({"mfo_page": (match or {}).get("mfo_page"), "topics": (match or {}).get("topics") or [],
                 "mfo": bool(match)})
    return item


# --- Google Trends ----------------------------------------------------------

_HT = "{https://trends.google.com/trending/rss}"


def parse_google_trends(xml_bytes: bytes) -> list[dict]:
    root = ET.fromstring(xml_bytes)
    out = []
    for item in root.iter("item"):
        term = (item.findtext("title") or "").strip()
        if not term:
            continue
        news = []
        for n in item.iter(f"{_HT}news_item"):
            news.append({"title": (n.findtext(f"{_HT}news_item_title") or "").strip(),
                         "url": (n.findtext(f"{_HT}news_item_url") or "").strip(),
                         "source": (n.findtext(f"{_HT}news_item_source") or "").strip()})
        out.append({"term": term, "traffic": (item.findtext(f"{_HT}approx_traffic") or "").strip(),
                    "published": (item.findtext("pubDate") or "").strip(), "news": news})
    return out


def _traffic_number(traffic: str) -> int:
    digits = re.sub(r"[^\d]", "", (traffic or "").replace("K", "000").replace("k", "000"))
    return int(digits) if digits else 0


def google_trends(pages: list[dict]) -> list[dict]:
    items = []
    for t in parse_google_trends(http_get(GOOGLE_TRENDS_RSS)):
        items.append(tag({"source": "google", "term": t["term"], "traffic": t["traffic"],
                          "score": _traffic_number(t["traffic"]),
                          "detail": t["news"][0]["title"] if t["news"] else "",
                          "url": t["news"][0]["url"] if t["news"] else None, "news": t["news"][:3]},
                         t["term"], [n["title"] for n in t["news"]], pages))
    items.sort(key=lambda i: -i["score"])
    return items


# --- Wikipedia --------------------------------------------------------------

def _wiki_day(day: date) -> dict[str, int]:
    raw = json.loads(http_get(WIKI_TOP_AU.format(y=day.year, m=day.month, d=day.day)))
    articles = (raw.get("items") or [{}])[0].get("articles") or []
    return {a["article"]: a.get("views_ceil") or a.get("views") or 0
            for a in articles if a.get("project") == "en.wikipedia"}


def wiki_spikes(today_views: dict[str, int], baseline: list[dict[str, int]]) -> list[tuple[str, int, float]]:
    """(article, views, ratio) for articles well above their recent level.
    An article absent from a baseline day's top list counts as zero there,
    so a name nobody looked up last week and everyone looks up today wins."""
    out = []
    for article, views in today_views.items():
        if views < WIKI_MIN_VIEWS or _WIKI_SKIP.search(article):
            continue
        avg = sum(day.get(article, 0) for day in baseline) / max(len(baseline), 1)
        ratio = views / avg if avg else float("inf")
        if ratio >= WIKI_SPIKE_RATIO:
            out.append((article, views, ratio))
    out.sort(key=lambda x: -x[1])
    return out


def wiki_descriptions(titles: list[str]) -> dict[str, str]:
    """Wikipedia's one-line short description for each title ("Australian
    rugby league footballer"), 50 titles per request."""
    out: dict[str, str] = {}
    for i in range(0, len(titles), 50):
        chunk = titles[i:i + 50]
        query = urlencode({"action": "query", "prop": "description", "format": "json", "redirects": 1,
                           "titles": "|".join(t.replace("_", " ") for t in chunk)})
        data = json.loads(http_get(f"{WIKI_API}?{query}"))
        q = data.get("query") or {}
        back = {r["to"]: r["from"] for r in q.get("redirects") or []}
        back.update({n["to"]: n["from"] for n in q.get("normalized") or []})
        for page in (q.get("pages") or {}).values():
            title = page.get("title", "")
            original = back.get(back.get(title, title), back.get(title, title))
            out[original.replace(" ", "_")] = page.get("description") or ""
            out[title.replace(" ", "_")] = page.get("description") or ""
    return out


def wikipedia(pages: list[dict], today: date | None = None) -> list[dict]:
    # Wikimedia publishes a day's per-country numbers the following day.
    day = today or (date.today() - timedelta(days=1))
    try:
        current = _wiki_day(day)
    except Exception:  # noqa: BLE001  (yesterday may not be published yet)
        day -= timedelta(days=1)
        current = _wiki_day(day)
    baseline = []
    for n in range(1, WIKI_BASELINE_DAYS + 1):
        try:
            baseline.append(_wiki_day(day - timedelta(days=n)))
        except Exception:  # noqa: BLE001
            continue
    spikes = wiki_spikes(current, baseline)[:60]
    descriptions = wiki_descriptions([a for a, _, _ in spikes]) if spikes else {}
    items = []
    for article, views, ratio in spikes:
        name = article.replace("_", " ")
        desc = descriptions.get(article, "")
        items.append(tag({"source": "wikipedia", "term": name, "detail": desc, "score": views,
                          "traffic": f"{views:,} AU views" + (f", {ratio:.0f}x usual" if ratio != float("inf") else ", new"),
                          "url": f"https://en.wikipedia.org/wiki/{quote(article)}", "day": day.isoformat()},
                         re.sub(r"\s*\(.*\)$", "", name), [desc], pages))
    return items


# --- Netflix ----------------------------------------------------------------

def _netflix_tsv() -> str:
    fresh = NETFLIX_CACHE.exists() and (time.time() - NETFLIX_CACHE.stat().st_mtime) < NETFLIX_MAX_AGE_HOURS * 3600
    if not fresh:
        NETFLIX_CACHE.parent.mkdir(parents=True, exist_ok=True)
        NETFLIX_CACHE.write_bytes(http_get(NETFLIX_TSV, timeout=120))
    return NETFLIX_CACHE.read_text(encoding="utf-8")


def netflix_au_new(tsv_text: str) -> list[dict]:
    """Australia's TV Top 10 for the latest week, shows new to the list
    (first or second week) only."""
    rows = [r for r in csv.DictReader(io.StringIO(tsv_text), delimiter="\t")
            if r.get("country_iso2") == "AU" and (r.get("category") or "").startswith("TV")]
    if not rows:
        return []
    week = max(r["week"] for r in rows)
    out = []
    for r in sorted((r for r in rows if r["week"] == week), key=lambda r: int(r.get("weekly_rank") or 99)):
        weeks = int(r.get("cumulative_weeks_in_top_10") or 0)
        if weeks <= 2:
            out.append({"show": r["show_title"], "season": r.get("season_title") if r.get("season_title") != "N/A" else "",
                        "rank": int(r.get("weekly_rank") or 0), "weeks": weeks, "week": week})
    return out


def netflix(pages: list[dict]) -> list[dict]:
    return [tag({"source": "netflix", "term": show["show"], "detail": show["season"], "score": 11 - show["rank"],
                 "traffic": f"#{show['rank']} in Australia, week of {show['week']}" + (" (new)" if show["weeks"] == 1 else ""),
                 "url": f"https://www.netflix.com/search?q={quote(show['show'])}"},
                show["show"], [show["season"]], pages)
            for show in netflix_au_new(_netflix_tsv())]


# --- Reddit (needs REDDIT_CLIENT_ID / REDDIT_CLIENT_SECRET) ------------------

REDDIT_TOKEN_URL = "https://www.reddit.com/api/v1/access_token"
REDDIT_API = "https://oauth.reddit.com"
REDDIT_LISTINGS = [
    ("r/popular (Australia)", "/r/popular/hot?geo_filter=AU&limit=50"),
    ("r/australia", "/r/australia/hot?limit=25"),
    ("r/Fitness", "/r/Fitness/hot?limit=25"),
    ("r/bodybuilding", "/r/bodybuilding/hot?limit=25"),
    ("r/weightroom", "/r/weightroom/hot?limit=25"),
    ("r/nrl", "/r/nrl/hot?limit=25"),
    ("r/AFL", "/r/AFL/hot?limit=25"),
]
REDDIT_MIN_UPVOTES = 50


class SourceSkipped(Exception):
    """A source that isn't set up (no key). Not an error."""


def _reddit_token() -> str:
    import base64

    cid, secret = os.environ.get("REDDIT_CLIENT_ID"), os.environ.get("REDDIT_CLIENT_SECRET")
    if not (cid and secret):
        raise SourceSkipped("Reddit keys not set")
    auth = base64.b64encode(f"{cid}:{secret}".encode()).decode()
    request = Request(REDDIT_TOKEN_URL, data=b"grant_type=client_credentials", method="POST",
                      headers={"User-Agent": USER_AGENT, "Authorization": f"Basic {auth}"})
    with urlopen(request, timeout=20, context=_context()) as response:
        return json.loads(response.read())["access_token"]


def reddit_posts(listing: dict, where: str, now: float | None = None) -> list[dict]:
    """Posts from one Reddit listing, scored by upvotes per hour since posting."""
    now = now or time.time()
    out = []
    for child in (listing.get("data") or {}).get("children") or []:
        d = child.get("data") or {}
        if d.get("stickied") or d.get("over_18") or (d.get("ups") or 0) < REDDIT_MIN_UPVOTES:
            continue
        hours = max((now - (d.get("created_utc") or now)) / 3600, 0.5)
        out.append({"source": "reddit", "term": d.get("title", "").strip(), "where": f"r/{d.get('subreddit')}",
                    "score": round(d["ups"] / hours), "ups": d["ups"], "comments": d.get("num_comments") or 0,
                    "hours": round(hours, 1), "url": f"https://www.reddit.com{d.get('permalink', '')}"})
    return out


def reddit(pages: list[dict]) -> list[dict]:
    token = _reddit_token()
    seen, items = set(), []
    for where, path in REDDIT_LISTINGS:
        request = Request(REDDIT_API + path, headers={"User-Agent": USER_AGENT, "Authorization": f"bearer {token}"})
        with urlopen(request, timeout=20, context=_context()) as response:
            listing = json.loads(response.read())
        for post in reddit_posts(listing, where):
            if post["url"] in seen:
                continue
            seen.add(post["url"])
            post["traffic"] = f"{post['ups']:,} upvotes in {post['hours']:g}h · {post['where']}"
            post["detail"] = f"{post['comments']:,} comments"
            items.append(tag(post, post["term"], [post["where"]], pages))
    items.sort(key=lambda i: -i["score"])
    return items


# --- YouTube (needs YOUTUBE_API_KEY) ----------------------------------------

YOUTUBE_API = "https://www.googleapis.com/youtube/v3"
YOUTUBE_CHARTS = [("", "All"), ("17", "Sports"), ("24", "Entertainment")]
# search.list costs 100 of the 10,000 daily units, so topic searches run only
# in these local hours (on the 3-hourly cycle grid): ~1,700 units a day.
YOUTUBE_SEARCH_HOURS = {7, 16}
YOUTUBE_TOPICS = ["workout", "bodybuilding", "physical 100", "hyrox", "strongman", "nrl", "afl", "weight loss"]


def _yt(path: str, **params) -> dict:
    key = os.environ.get("YOUTUBE_API_KEY")
    if not key:
        raise SourceSkipped("YouTube key not set")
    return json.loads(http_get(f"{YOUTUBE_API}/{path}?{urlencode({**params, 'key': key})}"))


def mostly_latin(text: str) -> bool:
    """False for titles mostly in another script (Tamil, Korean, Hindi...):
    the AU charts and searches pull in plenty that MFO readers can't use."""
    letters = [c for c in text if c.isalpha()]
    return not letters or sum(c.isascii() for c in letters) / len(letters) >= 0.8


def youtube_videos(data: dict, label: str, now: datetime | None = None) -> list[dict]:
    """videos.list items -> trending items scored by views per hour."""
    now = now or datetime.now(timezone.utc)
    out = []
    for v in data.get("items") or []:
        snip, stats = v.get("snippet") or {}, v.get("statistics") or {}
        if not mostly_latin(snip.get("title", "")):
            continue
        views = int(stats.get("viewCount") or 0)
        try:
            published = datetime.fromisoformat((snip.get("publishedAt") or "").replace("Z", "+00:00"))
            hours = max((now - published).total_seconds() / 3600, 1)
        except ValueError:
            hours = 24.0
        out.append({"source": "youtube", "term": snip.get("title", "").strip(), "where": label,
                    "score": round(views / hours), "views": views,
                    "traffic": f"{views:,} views in {hours:.0f}h · {label}",
                    "detail": snip.get("channelTitle", ""), "url": f"https://www.youtube.com/watch?v={v.get('id')}"})
    return out


def youtube(pages: list[dict], hour: int | None = None) -> list[dict]:
    hour = datetime.now().hour if hour is None else hour
    items: dict[str, dict] = {}
    for category, label in YOUTUBE_CHARTS:
        params = {"part": "snippet,statistics", "chart": "mostPopular", "regionCode": "AU", "maxResults": 25}
        if category:
            params["videoCategoryId"] = category
        try:
            data = _yt("videos", **params)
        except SourceSkipped:
            raise
        except Exception:  # noqa: BLE001  (a category can be unavailable in a region)
            continue
        for v in youtube_videos(data, f"AU chart: {label}"):
            items.setdefault(v["url"], v)
    if hour in YOUTUBE_SEARCH_HOURS:
        after = (datetime.now(timezone.utc) - timedelta(hours=48)).strftime("%Y-%m-%dT%H:%M:%SZ")
        for topic in YOUTUBE_TOPICS:
            found = _yt("search", part="id", q=topic, type="video", order="viewCount", regionCode="AU",
                        relevanceLanguage="en", publishedAfter=after, maxResults=10)
            ids = [i["id"]["videoId"] for i in found.get("items") or [] if (i.get("id") or {}).get("videoId")]
            if ids:
                for v in youtube_videos(_yt("videos", part="snippet,statistics", id=",".join(ids)), f"search: {topic}"):
                    items.setdefault(v["url"], v)
    out = [tag(v, v["term"], [v["where"], v["detail"]], pages) for v in items.values()]
    out.sort(key=lambda i: -i["score"])
    return out


# --- News: most covered (the feeds already collected) ----------------------

NEWS_WINDOW_HOURS = 48
NEWS_MIN_OUTLETS = 3
NEWS_MATCH = 0.4  # headline-word overlap to count as the same story


def _outlet_and_headline(row: sqlite3.Row) -> tuple[str, str]:
    title, outlet = row["title"] or "", row["author_or_account"] or row["source_name"] or ""
    if row["platform"] == "google-news" and " - " in title:  # "Headline - Outlet"
        title, tail = title.rsplit(" - ", 1)
        outlet = row["author_or_account"] or tail
    return outlet.strip(), title.strip()


def most_covered(pages: list[dict], db_path: Path = TREND_DB, now: datetime | None = None) -> list[dict]:
    """Stories several different outlets ran in the last 48h, from the news
    the collector already gathers (nothing reads it since the paid scan stopped)."""
    from trend_radar.sent_log import words

    now = now or datetime.now(timezone.utc)
    since = (now - timedelta(hours=NEWS_WINDOW_HOURS)).strftime("%Y-%m-%dT%H:%M:%SZ")
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            """SELECT platform, source_name, author_or_account, title, url FROM raw_signals
               WHERE platform IN ('rss', 'google-news') AND COALESCE(published_at, first_seen_at) >= ?
               ORDER BY COALESCE(published_at, first_seen_at) DESC""", (since,)).fetchall()
    finally:
        conn.close()
    stories: list[dict] = []
    for row in rows:
        outlet, headline = _outlet_and_headline(row)
        w = words(headline)
        if len(w) < 3:
            continue
        for story in stories:
            if len(w & story["words"]) / len(w | story["words"]) >= NEWS_MATCH:
                story["outlets"].add(outlet)
                break
        else:
            stories.append({"words": w, "headline": headline, "url": row["url"], "outlets": {outlet}})
    items = []
    for s in sorted(stories, key=lambda s: -len(s["outlets"])):
        if len(s["outlets"]) < NEWS_MIN_OUTLETS:
            break
        outlets = sorted(o for o in s["outlets"] if o)
        items.append(tag({"source": "news", "term": s["headline"], "score": len(outlets),
                          "traffic": f"{len(outlets)} outlets in {NEWS_WINDOW_HOURS}h",
                          "detail": ", ".join(outlets[:5]) + ("…" if len(outlets) > 5 else ""), "url": s["url"]},
                         s["headline"], [], pages))
    return items


# --- Across platforms -------------------------------------------------------

_COMMON = {"australia", "australian", "world", "first", "best", "today", "game", "live", "video", "official",
           "news", "update", "watch", "people", "years", "after", "over", "time", "back", "against"}


def _key_tokens(text: str) -> set[str]:
    return {t for t in _tokens(text) if len(t) > 2 and t not in _COMMON}


def _same_subject(a: dict, b: dict) -> bool:
    """True when the shorter label's words all appear in the other item
    ("abdul el sayed" inside a Reddit title). One-word labels need 5+ letters."""
    ta, tb = _key_tokens(a["term"]), _key_tokens(b["term"])
    short, other = (ta, tb | _key_tokens(b.get("detail") or "")) if len(ta) <= len(tb) else \
        (tb, ta | _key_tokens(a.get("detail") or ""))
    if not short or (len(short) == 1 and len(next(iter(short))) < 5):
        return False
    return short <= other


def cross_platform(everything: dict[str, list[dict]], matched: dict[str, list[dict]] | None = None) -> list[dict]:
    """Subjects showing up on 2+ platforms, most platforms first. `matched`
    (the MFO lists) is pooled in too: an MFO-relevant name can sit below a
    source's top 15 and still be on three platforms."""
    pool, seen = [], set()
    for lists in (everything, matched or {}):
        for source in SOURCES:
            for i in (lists.get(source) or [])[:ALL_MAX]:
                key = (i["source"], i.get("url") or i["term"])
                if key not in seen:
                    seen.add(key)
                    pool.append(i)
    groups: list[list[dict]] = []
    for item in pool:
        for group in groups:
            if any(_same_subject(item, other) for other in group):
                group.append(item)
                break
        else:
            groups.append([item])
    out = []
    for group in groups:
        sources = sorted({i["source"] for i in group})
        if len(sources) < 2:
            continue
        label = min(group, key=lambda i: len(i["term"]))["term"]
        out.append({"term": label, "sources": sources, "mfo": any(i.get("mfo") for i in group),
                    "mfo_page": next((i["mfo_page"] for i in group if i.get("mfo_page")), None),
                    "items": [{k: i.get(k) for k in ("source", "term", "traffic", "url")} for i in group]})
    out.sort(key=lambda g: -len(g["sources"]))
    return out


# --- Compute and store ------------------------------------------------------

SOURCES = ("google", "wikipedia", "netflix", "reddit", "youtube", "news")
FETCHERS = {"google": google_trends, "wikipedia": wikipedia, "netflix": netflix,
            "reddit": reddit, "youtube": youtube, "news": most_covered}
ALL_MAX = 15  # per source in the "Everywhere" view
MAX_ITEMS.update({"reddit": 6, "youtube": 6, "news": 6})


def ensure_table(conn: sqlite3.Connection) -> None:
    conn.execute("""CREATE TABLE IF NOT EXISTS trending (
        id INTEGER PRIMARY KEY AUTOINCREMENT, computed_at TEXT NOT NULL, result_json TEXT NOT NULL)""")
    conn.commit()


def _for_mfo(items: list[dict], source: str) -> list[dict]:
    kept = [i for i in items if i.get("mfo")]
    kept.sort(key=lambda i: i.get("mfo_page") is None)  # an MFO page to update first
    return kept[:MAX_ITEMS[source]]


def compute(dry_run: bool = False, db_path: Path = TREND_DB) -> dict:
    pages = load_pages()
    result: dict = {"computed_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "errors": [], "skipped": [], "all": {}}
    for name in SOURCES:
        try:
            items = FETCHERS[name](pages)
        except SourceSkipped as exc:
            result["skipped"].append(f"{name}: {exc}")
            items = []
        except Exception as exc:  # noqa: BLE001  (one dead source never sinks the others)
            result["errors"].append(f"{name}: {exc.__class__.__name__}: {exc}"[:200])
            items = []
        result["all"][name] = items[:ALL_MAX]
        result[name] = _for_mfo(items, name)
    result["cross"] = cross_platform(result["all"], {n: result[n] for n in SOURCES})
    if not dry_run:
        conn = sqlite3.connect(db_path)
        try:
            ensure_table(conn)
            conn.execute("INSERT INTO trending (computed_at, result_json) VALUES (?, ?)",
                         (result["computed_at"], json.dumps(result)))
            conn.commit()
        finally:
            conn.close()
    return result


def load(db_path: Path = TREND_DB) -> dict | None:
    if not db_path.exists():
        return None
    conn = sqlite3.connect(db_path)
    try:
        ensure_table(conn)
        row = conn.execute("SELECT result_json FROM trending ORDER BY id DESC LIMIT 1").fetchone()
    finally:
        conn.close()
    return json.loads(row[0]) if row else None


def _pool(lists: list[list[dict]], limit: int, key=lambda i: i["term"].lower()) -> list[dict]:
    seen, out = set(), []
    for items in lists:
        for item in items:
            k = key(item)
            if k not in seen:
                seen.add(k)
                out.append(item)
    return out[:limit]


def load_recent(hours: int = 24, db_path: Path = TREND_DB) -> dict | None:
    """Every run in the last `hours` pooled, newest sighting kept: Google's
    feed only shows ~10 searches at a time and YouTube's topic searches run
    twice a day, so one run alone misses most of the day. Same shape as one
    compute() result, with the cross-platform groups recomputed over the pool."""
    if not db_path.exists():
        return None
    since = (datetime.now(timezone.utc) - timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")
    conn = sqlite3.connect(db_path)
    try:
        ensure_table(conn)
        rows = conn.execute("SELECT result_json FROM trending WHERE computed_at >= ? ORDER BY id DESC",
                            (since,)).fetchall()
    finally:
        conn.close()
    if not rows:
        return None
    runs = [json.loads(r[0]) for r in rows]
    merged: dict = {"computed_at": runs[0]["computed_at"], "errors": runs[0].get("errors") or [],
                    "skipped": runs[0].get("skipped") or [], "all": {}}
    for name in SOURCES:
        pooled = _pool([run.get(name) or [] for run in runs], 10 ** 6)
        pooled.sort(key=lambda i: i.get("mfo_page") is None)
        merged[name] = pooled[:MAX_ITEMS[name]]
        # Latest run first for "Everywhere": what's big *now*, topped up with earlier sightings.
        merged["all"][name] = _pool([(run.get("all") or {}).get(name) or [] for run in runs], ALL_MAX)
    merged["cross"] = cross_platform(merged["all"], {n: merged[n] for n in SOURCES})
    return merged


def all_items(result: dict | None) -> list[dict]:
    """The MFO-matched items, every source."""
    return [i for name in SOURCES for i in (result or {}).get(name) or []]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--all", action="store_true", help="also print everything, not just MFO matches")
    args = parser.parse_args()
    result = compute(dry_run=args.dry_run)
    for group in result["cross"]:
        print(f"[ON {len(group['sources'])} PLATFORMS] {group['term']} · {', '.join(group['sources'])}")
    for item in all_items(result):
        where = item["mfo_page"]["url"].replace("https://mensfitnessonline.com.au", "") if item.get("mfo_page") \
            else ", ".join(item.get("topics") or [])
        print(f"[{item['source']}] {item['term'][:90]} · {item.get('traffic', '')} -> {where}")
    if args.all:
        for name in SOURCES:
            for item in result["all"][name]:
                print(f"  all/{name}: {item['term'][:90]} · {item.get('traffic', '')}")
    counts = ", ".join(f"{n} {len(result['all'][n])}" for n in SOURCES)
    print(f"Trending: {len(all_items(result))} MFO match(es); everywhere: {counts}; "
          f"{len(result['cross'])} on 2+ platforms")
    for note in result["skipped"]:
        print(f"skipped: {note}")
    for error in result["errors"]:
        print(f"WARNING: {error}", file=sys.stderr)
    working = len(SOURCES) - len(result["skipped"])
    # One source down is a warning in the log, not an alert email; every working source down is a failure.
    return 1 if working and len(result["errors"]) >= working else 0


if __name__ == "__main__":
    raise SystemExit(main())
