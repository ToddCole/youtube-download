"""SERP gaps: is Google's page one for a rising search weak, old or foreign?

For the top few candidates (by potential clicks) the Desk reads the live AU
results (OpenSEO get_serp_results, about 5 credits a keyword, cached a day)
and sums them up for the judge in one line:
  "page 1: 2 of 10 Australian, 3 social/forum, 4 dated over a year, MFO #6"
Live runs only: a past day's SERP can't be replayed, so the backtest skips it.
"""

from __future__ import annotations

import json
import re
from datetime import date
from pathlib import Path

SCANNER_DIR = Path(__file__).resolve().parent.parent
CACHE = SCANNER_DIR / "desk_state" / "serp_cache.json"
MAX_PER_DAY = 5
EST_CREDITS = 6
SOCIAL = re.compile(r"(reddit|quora|facebook|instagram|tiktok|youtube|x\.com|twitter|pinterest|spotify)\.")
_DATE = re.compile(r"^(\d{1,2} \w{3,9} (20\d\d))|^(\d+) (days?|hours?) ago")


def summarise(items: list[dict], today: date) -> dict:
    organic = [i for i in items if i.get("type") == "organic"][:10]
    au = sum(1 for i in organic if (i.get("domain") or "").endswith(".au"))
    social = sum(1 for i in organic if SOCIAL.search((i.get("domain") or "") + ".") or "instagram" in (i.get("title") or "").lower())
    old = fresh = 0
    for i in organic:
        m = _DATE.match(i.get("description") or "")
        if not m:
            continue
        if m.group(2) and int(m.group(2)) < today.year:
            old += 1
        if m.group(3):
            fresh += 1
    mfo = next((i.get("bestPosition") for i in organic if "mensfitnessonline" in (i.get("domain") or "")), None)
    news_box = any(i.get("type") == "top_stories" for i in items)
    weak = au <= 2 and (social >= 2 or old >= 3)
    line = (f"page 1: {au} of {len(organic)} Australian, {social} social/forum, {old} a year or older, "
            f"{fresh} from the last few days" + (f", MFO #{mfo}" if mfo else ", MFO not on page 1")
            + (", news box showing" if news_box else ""))
    return {"au": au, "social": social, "old": old, "fresh": fresh, "mfo": mfo, "news_box": news_box,
            "weak": weak, "line": line}


def check(keywords: list[str], client, ledger, today: date, path: Path = CACHE) -> dict[str, dict]:
    try:
        cache = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        cache = {}
    out, todo = {}, []
    for k in keywords[:MAX_PER_DAY]:
        hit = cache.get(k)
        if hit and hit.get("day") == today.isoformat():
            out[k] = hit["summary"]
        else:
            todo.append(k)
    if todo and client is not None:
        try:
            ledger.check(EST_CREDITS * len(todo))
            res = client.call("get_serp_results", {"projectId": __import__("seo_opportunity").MFO_PROJECT_ID,
                                                   "queries": [{"keyword": k, "locationCode": 2036} for k in todo]})
            ledger.add(EST_CREDITS * len(todo))
        except Exception:  # noqa: BLE001  (a bonus signal; never fatal)
            res = {}
        for r in res.get("results") or []:
            if r.get("ok"):
                s = summarise(r.get("items") or [], today)
                out[r["keyword"]] = s
                cache[r["keyword"]] = {"day": today.isoformat(), "summary": s}
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps(cache) + "\n", encoding="utf-8")
    return out
