"""MFO's people: which pages are about a person, and who that person is.

Each MFO page whose slug or title names a human on Wikipedia is resolved
once (cached in desk_people.json) to the Wikipedia article and its Wikidata
facts: birth date, nationality, occupation and sport. Two feeds use this:

- calendar.py: birthdays 0-3 days ahead ("Alan Ritchson turns 44 on 28 Nov");
- the people watcher below: a person's Wikipedia views jump, so something
  happened; the candidate goes to the merge step, which looks for the news.

Wikipedia per-article views are free, historical (so the backtest can replay
them) and global, not AU-only.
"""

from __future__ import annotations

import json
import re
import statistics
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import quote, urlencode

SCANNER_DIR = Path(__file__).resolve().parent.parent
CACHE = SCANNER_DIR / "desk_people.json"
WIKI_API = "https://en.wikipedia.org/w/api.php"
WIKIDATA_API = "https://www.wikidata.org/w/api.php"
PAGEVIEWS = ("https://wikimedia.org/api/rest_v1/metrics/pageviews/per-article/en.wikipedia/all-access/user/"
             "{title}/daily/{start}/{end}")

SPIKE_RATIO = 3.0        # day's views vs the median of the 14 days before
SPIKE_MIN_VIEWS = 3000   # global daily views; below this a "spike" is noise
BASELINE_DAYS = 14

_NAME_RUN = re.compile(r"\b([A-Z][\w'’.-]+(?:\s+(?:[A-Z][\w'’.-]+|de|da|van|von|bin|el)){1,2})")
_NOT_NAMES = {"how", "what", "why", "the", "who", "best", "world", "average", "physical", "military", "army",
              "navy", "high", "low", "men", "mens", "is", "can", "your", "free", "inside", "lift", "riders"}


def _get(url: str, tries: int = 4) -> dict:
    """GET JSON, backing off on 429/503 (Wikimedia rate-limits bursts)."""
    import time
    from urllib.error import HTTPError

    from trending import http_get

    for n in range(tries):
        try:
            return json.loads(http_get(url, timeout=30))
        except HTTPError as exc:
            if exc.code not in (429, 503) or n == tries - 1:
                raise
            retry = exc.headers.get("Retry-After") if exc.headers else None
            time.sleep(min(float(retry) if retry and retry.isdigit() else 2 ** (n + 1), 30))
    return {}


def name_candidates(page: dict) -> list[str]:
    """Possible person names for one MFO page, most likely first."""
    slug = (page.get("slug") or page.get("url", "").rstrip("/").rsplit("/", 1)[-1]).lower()
    words = [w for w in slug.split("-") if w]
    out: list[str] = []
    if len(words) >= 2 and words[0] not in _NOT_NAMES and not words[0].isdigit():
        for k in (3, 2):
            if len(words) >= k:
                out.append(" ".join(w.capitalize() for w in words[:k]))
    title = (page.get("title") or "").replace("’s", "").replace("'s", "")
    for m in _NAME_RUN.finditer(title):
        name = m.group(1).strip(" .")
        if name.split()[0].lower() not in _NOT_NAMES and name not in out:
            out.append(name)
    return out[:5]


def _plausible(label: str, page: dict) -> bool:
    """Every word of the Wikipedia name appears in the MFO slug or title."""
    hay = (page.get("slug", "") + " " + (page.get("title") or "")).lower().replace("-", " ")
    words = [w for w in re.findall(r"[a-z]+", label.lower()) if len(w) > 1]
    return bool(words) and all(w in hay for w in words)


def _wiki_lookup(titles: list[str]) -> dict[str, dict]:
    """candidate title -> {title, qid, description} for those that exist."""
    out: dict[str, dict] = {}
    for i in range(0, len(titles), 25):
        chunk = titles[i:i + 25]
        q = urlencode({"action": "query", "format": "json", "redirects": 1, "prop": "pageprops|description",
                       "ppprop": "wikibase_item|disambiguation", "titles": "|".join(chunk)})
        data = (_get(f"{WIKI_API}?{q}").get("query") or {})
        back: dict[str, str] = {}
        for r in (data.get("normalized") or []) + (data.get("redirects") or []):
            back[r["to"]] = back.get(r["from"], r["from"])
        for p in (data.get("pages") or {}).values():
            props = p.get("pageprops") or {}
            if "missing" in p or "disambiguation" in props or not props.get("wikibase_item"):
                continue
            original = back.get(p["title"], p["title"])
            out[original] = {"title": p["title"], "qid": props["wikibase_item"], "description": p.get("description", "")}
    return out


def _claim_ids(entity: dict, prop: str) -> list[str]:
    ids = []
    for c in (entity.get("claims") or {}).get(prop) or []:
        v = ((c.get("mainsnak") or {}).get("datavalue") or {}).get("value")
        if isinstance(v, dict) and v.get("id"):
            ids.append(v["id"])
    return ids


def _birth(entity: dict) -> str | None:
    for c in (entity.get("claims") or {}).get("P569") or []:
        v = ((c.get("mainsnak") or {}).get("datavalue") or {}).get("value") or {}
        t, precision = v.get("time"), v.get("precision")
        if t and precision and precision >= 11:  # day precision
            return t.lstrip("+")[:10]
    return None


def _height_cm(entity: dict) -> float | None:
    for c in (entity.get("claims") or {}).get("P2048") or []:
        v = ((c.get("mainsnak") or {}).get("datavalue") or {}).get("value") or {}
        try:
            amount = float(v.get("amount"))
        except (TypeError, ValueError):
            continue
        unit = v.get("unit", "")
        if unit.endswith("Q11573"):  # metre
            return round(amount * 100, 1)
        if unit.endswith("Q174728"):  # centimetre
            return amount
    return None


def _wikidata(qids: list[str], props: str = "claims|labels") -> dict[str, dict]:
    out: dict[str, dict] = {}
    for i in range(0, len(qids), 50):
        q = urlencode({"action": "wbgetentities", "format": "json", "ids": "|".join(qids[i:i + 50]),
                       "props": props, "languages": "en"})
        out.update(_get(f"{WIKIDATA_API}?{q}").get("entities") or {})
    return out


def resolve(pages: list[dict], cache: dict | None = None) -> dict:
    """{"people": {wiki_title: person}, "checked": {page_url: wiki_title|None}}.
    Only pages not checked before are looked up."""
    cache = cache or {"people": {}, "checked": {}}
    todo = [p for p in pages if p.get("url") and p["url"] not in cache["checked"]]
    if not todo:
        return cache
    cands = {p["url"]: name_candidates(p) for p in todo}
    found = _wiki_lookup(sorted({c for cs in cands.values() for c in cs}))
    qids = sorted({f["qid"] for f in found.values()})
    entities = _wikidata(qids) if qids else {}
    humans = {q for q, e in entities.items() if "Q5" in _claim_ids(e, "P31")}
    refs = sorted({r for q in humans for p in ("P27", "P106", "P641") for r in _claim_ids(entities[q], p)})
    labels = {k: ((v.get("labels") or {}).get("en") or {}).get("value") for k, v in
              (_wikidata(refs, "labels") if refs else {}).items()}
    for page in todo:
        match = None
        for c in cands[page["url"]]:
            f = found.get(c)
            if f and f["qid"] in humans and _plausible(f["title"].split(" (")[0], page):
                match = f
                break
        cache["checked"][page["url"]] = match["title"] if match else None
        if not match:
            continue
        e = entities[match["qid"]]
        person = cache["people"].setdefault(match["title"], {
            "name": match["title"].split(" (")[0], "wiki_title": match["title"], "qid": match["qid"],
            "description": match["description"], "birth_date": _birth(e), "height_cm": _height_cm(e),
            "nationality": [labels.get(r) for r in _claim_ids(e, "P27") if labels.get(r)][:2],
            "occupation": [labels.get(r) for r in _claim_ids(e, "P106") if labels.get(r)][:4],
            "sport": [labels.get(r) for r in _claim_ids(e, "P641") if labels.get(r)][:2],
            "mfo_urls": []})
        if page["url"] not in person["mfo_urls"]:
            person["mfo_urls"].append(page["url"])
    return cache


def load_cache(path: Path = CACHE) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and "people" in data:
            return data
    except (OSError, ValueError):
        pass
    return {"people": {}, "checked": {}}


def save_cache(cache: dict, path: Path = CACHE) -> None:
    path.write_text(json.dumps(cache, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")


def refresh(pages: list[dict], path: Path = CACHE) -> dict:
    cache = resolve(pages, load_cache(path))
    save_cache(cache, path)
    return cache


def age_on(birth: str | None, day: date) -> int | None:
    if not birth:
        return None
    try:
        b = date.fromisoformat(birth)
    except ValueError:
        return None
    return day.year - b.year - ((day.month, day.day) < (b.month, b.day))


# --- People watcher ------------------------------------------------------------

def daily_views(wiki_title: str, start: date, end: date) -> dict[str, int]:
    url = PAGEVIEWS.format(title=quote(wiki_title.replace(" ", "_"), safe=""),
                           start=start.strftime("%Y%m%d"), end=end.strftime("%Y%m%d"))
    try:
        items = _get(url).get("items") or []
    except Exception:  # noqa: BLE001  (404 = no views recorded)
        return {}
    return {i["timestamp"][:8]: int(i.get("views") or 0) for i in items}


def spike(views: dict[str, int], day: date) -> dict | None:
    """Day's views against the median of the BASELINE_DAYS before."""
    key = day.strftime("%Y%m%d")
    today = views.get(key, 0)
    base = [views.get((day - timedelta(days=n)).strftime("%Y%m%d"), 0) for n in range(1, BASELINE_DAYS + 1)]
    med = statistics.median(base) if base else 0
    if today < SPIKE_MIN_VIEWS:
        return None
    ratio = today / med if med else float("inf")
    if ratio < SPIKE_RATIO:
        return None
    return {"views": today, "baseline": med, "ratio": round(ratio, 1) if med else None}


VIEWS_CACHE = SCANNER_DIR / "desk_state" / "pageviews.json"


def cached_views(titles: list[str], start: date, end: date, path: Path = VIEWS_CACHE, fetch=daily_views) -> dict:
    """{title: {yyyymmdd: views}} covering start..end, fetching only what's
    missing (4 at a time). Days before yesterday never change, so the cache
    lets the backtest replay a month without hammering Wikimedia."""
    from concurrent.futures import ThreadPoolExecutor

    try:
        cache = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        cache = {}
    need_end = end.strftime("%Y%m%d")
    need_start = start.strftime("%Y%m%d")
    stale = date.today() - timedelta(days=1)

    def missing(t):
        v = cache.get(t) or {}
        have = v.get("_range") or ["99999999", "00000000"]
        return have[0] > need_start or (have[1] < need_end and have[1] < stale.strftime("%Y%m%d"))

    todo = [t for t in titles if missing(t)]

    def one(t):
        lo = min(start, date.today() - timedelta(days=60))
        return t, fetch(t, lo, min(max(end, stale), date.today()))

    if todo:
        with ThreadPoolExecutor(max_workers=4) as pool:
            for t, views in pool.map(one, todo):
                rng = [min(views) if views else need_start, max(views) if views else need_end]
                cache[t] = {**views, "_range": rng}
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps(cache) + "\n", encoding="utf-8")
    return {t: {k: v for k, v in (cache.get(t) or {}).items() if k != "_range"} for t in titles}


def watch(cache: dict, day: date, fetch=None) -> list[dict]:
    """People MFO has a page on whose Wikipedia views spiked on `day`
    (yesterday, in the live run: Wikimedia publishes a day late)."""
    out = []
    start = day - timedelta(days=BASELINE_DAYS)
    people = cache.get("people") or {}
    views = ({t: fetch(t, start, day) for t in people} if fetch
             else cached_views(list(people), start, day))
    for title, person in people.items():
        s = spike(views.get(title) or {}, day)
        if s:
            out.append({"source": "people_watch", "term": person["name"], "person": person, "day": day.isoformat(),
                        "traffic": f"{s['views']:,} Wikipedia views" + (f", {s['ratio']:.0f}x usual" if s["ratio"] else ", new"),
                        "score": s["views"], "url": f"https://en.wikipedia.org/wiki/{quote(title.replace(' ', '_'))}",
                        "mfo_page": {"url": person["mfo_urls"][0]} if person.get("mfo_urls") else None})
    out.sort(key=lambda i: -i["score"])
    return out
