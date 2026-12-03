"""Turn a judged pick into a brief the writing session can use as is.

Adds what the judge can't know offline:
- the person's own Instagram / YouTube / TikTok / X, from Wikidata (real
  handles only; nothing is guessed);
- image options: the Wikimedia Commons photo on their Wikidata entry, plus
  search links for Commons and Shutterstock;
- internal links: MFO pages on the same subject, then related pages;
- source links from the signals.
Set MFO_DESK_OFFLINE=1 to skip the Wikidata lookup (the backtest does).
"""

from __future__ import annotations

import os
import re
from datetime import date
from urllib.parse import quote, quote_plus

SITE = "https://mensfitnessonline.com.au"
SOCIAL = {"P2003": ("Instagram", "https://www.instagram.com/{}/"), "P2397": ("YouTube", "https://www.youtube.com/channel/{}"),
          "P7085": ("TikTok", "https://www.tiktok.com/@{}"), "P2002": ("X", "https://x.com/{}")}


def _wikidata_extras(qid: str) -> dict:
    from desk.people import WIKIDATA_API, _get

    from urllib.parse import urlencode

    try:
        e = (_get(f"{WIKIDATA_API}?{urlencode({'action': 'wbgetentities', 'ids': qid, 'props': 'claims', 'format': 'json'})}")
             .get("entities") or {}).get(qid) or {}
    except Exception:  # noqa: BLE001
        return {}
    claims = e.get("claims") or {}

    def values(prop):
        out = []
        for c in claims.get(prop) or []:
            v = ((c.get("mainsnak") or {}).get("datavalue") or {}).get("value")
            if isinstance(v, str):
                out.append(v)
            elif isinstance(v, dict) and v.get("text"):
                out.append(v["text"])
        return out

    socials = [{"site": name, "url": fmt.format(v)} for prop, (name, fmt) in SOCIAL.items() for v in values(prop)[:1]]
    image = values("P18")[:1]
    return {"socials": socials, "nickname": (values("P1449") or [None])[0],
            "commons_image": f"https://commons.wikimedia.org/wiki/File:{quote(image[0].replace(' ', '_'))}" if image else None}


def internal_links(entity: str, headline: str, pages: list[dict], exclude: str | None, limit: int = 5) -> list[dict]:
    """MFO pages on the same subject first, then pages whose text names it."""
    from desk import coverage

    out, seen = [], {exclude} if exclude else set()
    for p in coverage.pages_for(entity, pages, limit=3):
        if p["url"] not in seen:
            seen.add(p["url"])
            out.append({"url": p["url"].replace(SITE, ""), "title": p.get("title"), "why": "same subject"})
    name = entity.lower()
    if len(name.split()) >= 2:
        hits = []
        for p in pages:
            if p["url"] in seen:
                continue
            n = (p.get("text") or "").lower().count(name)
            if n:
                hits.append((n, p))
        for _, p in sorted(hits, key=lambda t: -t[0])[: max(0, limit - len(out))]:
            seen.add(p["url"])
            out.append({"url": p["url"].replace(SITE, ""), "title": p.get("title"), "why": "names the subject"})
    return out[:limit]


def build(pick: dict, story: dict, cand: dict | None, pages: list[dict], today: date) -> dict:
    cand = cand or {}
    person = dict(cand.get("person") or {})
    p = story.get("person") or {}
    if p.get("qid") and not os.environ.get("MFO_DESK_OFFLINE"):
        person.update(_wikidata_extras(p["qid"]))
    sources = []
    for i in story["items"]:
        if i.get("url") and i["url"] not in [s["url"] for s in sources]:
            label = i.get("outlet") or {"news": "Google News", "news_search": "Google News"}.get(i.get("source"), i.get("source"))
            sources.append({"label": label, "text": (i.get("term") or "")[:100], "url": i["url"]})
    page = pick.get("update_slug")
    name = person.get("name") or story["entity"].title()
    images = []
    if person.get("commons_image"):
        images.append({"what": f"{name} on Wikimedia Commons (check the licence)", "url": person["commons_image"]})
    images += [{"what": "Wikimedia Commons search", "url": f"https://commons.wikimedia.org/w/index.php?search={quote_plus(name)}&title=Special:MediaSearch&type=image"},
               {"what": "Shutterstock search (OK for commercial use)", "url": f"https://www.shutterstock.com/search/{quote_plus(name)}"}]
    if p.get("kind") == "event" or (cand.get("kind") or story["kind"]) == "event":
        images.append({"what": "the organiser's own event photos (credit and link)", "url": None})
    facts = list(pick.get("facts_to_confirm") or [])
    if page and not any((pg.get("slug") or "").strip("/") == page.strip("/") for pg in pages):
        facts.insert(0, f"MFO has no page at {page}: find the right one before updating")
    return {**pick, "facts_to_confirm": facts, "entity": story["entity"], "kind": cand.get("kind") or story["kind"], "person": person or None,
            "searches": cand.get("searches") or [], "sources": sources[:6],
            "internal_links": internal_links(story["entity"], pick.get("headline") or "", pages,
                                             f"{SITE}{page}" if page else None),
            "images": images, "first_seen": cand.get("first_seen"),
            "latest": cand.get("latest")}


def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")[:60]
