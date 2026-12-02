"""Does MFO already cover this, and does the page answer the search?

On 27 Nov the board sent "sam sulek age", "samson dauda age" and "war machine
2 release date" as new searches to chase. All three were already answered
on the live page. This module reads the page text (site.py cache) and says,
per query:
  primary  the page is built for it (slug or a heading carries it)
  answered the text answers it (an age, a height, a date ...)
  gap      the page is about the entity but doesn't answer this
  none     no MFO page on the entity
"""

from __future__ import annotations

import re

_STOP = {"the", "a", "an", "of", "for", "to", "in", "on", "and", "is", "how", "what", "why", "does", "do", "with",
         "who", "when", "old", "tall", "much", "did", "vs", "2025", "2026", "2027", "new", "his", "her"}

# What counts as an answer in the page text, by query modifier.
ANSWER = {
    "age": r"\b(?:aged?\s+\d{2}|\d{2}[- ]year[- ]old|turn(?:s|ed)\s+\d{2}|born\s+(?:on\s+)?\d{1,2}\s+\w+\s+(?:19|20)\d\d|(?:is|was|now)\s+\d{2}\b|,\s*\d{2},)",
    "height": r"\b\d{3}\s?cm\b|\b\d\s?(?:ft|foot|feet|')\s?\d{1,2}|\b1\.\d{2}\s?m\b",
    "weight": r"\b\d{2,3}(?:\.\d)?\s?(?:kg|kilos|lb|pounds)\b",
    "release date": r"(?:release date|in cinemas|on netflix|premieres?|streaming|out on|arrives?)[^.\n]{0,80}?(?:\d{1,2}\s+\w+|20[2-3]\d)|no (?:release )?date (?:yet|has been)",
    "cast": r"\bcast\b",
    "winner": r"\bwon\b|\bwinner\b|\bwins\b",
    "net worth": r"net worth|\$\d",
    "record": r"\brecord\b",
    "wife": r"\b(?:wife|married|partner|girlfriend)\b",
    "workout": r"\b(?:workout|training|trains|sets|reps)\b",
    "diet": r"\b(?:diet|calories|protein|eats|meal)\b",
    "injury": r"\binjur",
    "next fight": r"next fight|(?:fights?|faces?|meets?)\s+\w+[^.\n]{0,40}(?:on|at)\s+\w+",
    "retirement": r"\bretire",
    "instagram": r"instagram",
    "results": r"\bresults?\b",
    "lineup": r"\bline-?\s?ups?\b|who is competing",
}
ALIASES = {"how old": "age", "birthday": "age", "born": "age", "how tall": "height", "stage weight": "weight",
           "who won": "winner", "winners": "winner", "girlfriend": "wife", "partner": "wife", "married": "wife",
           "training": "workout", "retire": "retirement", "retired": "retirement", "result": "results",
           "release": "release date", "come out": "release date", "out": "release date",
           "line-up": "lineup", "line up": "lineup"}
# Words that don't make a query more specific.
FILLER = {"routine", "plan", "program", "programme", "guide", "tips", "full", "explained", "fitness", "real", "today"}
# Event questions that deserve a dedicated page once they become news.
EVENT = re.compile(r"\b(season \d+|part \d+|cast|release date|trailer|next fight|retirement|world record|lineup)\b")


def words(text: str) -> list[str]:
    return [w for w in re.findall(r"[a-z0-9]+", (text or "").lower().replace("’", "'").replace("'s", ""))
            if w not in _STOP]


def modifier(query: str) -> str | None:
    q = (query or "").lower()
    for k in sorted(list(ANSWER) + list(ALIASES), key=len, reverse=True):
        if re.search(rf"\b{re.escape(k)}\b", q):
            return ALIASES.get(k, k)
    m = re.search(r"\bseason \d+\b", q)
    return m.group(0) if m else None


def entity_words(query: str) -> list[str]:
    """The query minus its modifier: "physical 100 season 3" -> physical, 100."""
    q = (query or "").lower()
    mod = modifier(q)
    if mod:
        q = re.sub(rf"\b{re.escape(mod)}\b", " ", q)
    for k in ALIASES:
        q = re.sub(rf"\b{re.escape(k)}\b", " ", q)
    return words(q) or words(query)


def pages_for(entity: str, pages: list[dict], limit: int = 3) -> list[dict]:
    """MFO pages about an entity: every entity word in the slug or title,
    slug hits first, newest first on ties."""
    ew = words(entity)
    if not ew:
        return []
    scored = []
    for p in pages:
        slug = set(words((p.get("slug") or "").replace("-", " ")))
        title = set(words(p.get("title")))
        if all(w in slug for w in ew):
            scored.append((0, p))
        elif all(w in (slug | title) for w in ew):
            scored.append((1, p))
    scored.sort(key=lambda t: (t[0], -(int(re.sub(r"\D", "", t[1].get("date") or "0")[:8] or 0))))
    return [p for _, p in scored[:limit]]


def check(query: str, page: dict) -> dict:
    """How one page handles one query."""
    mod = modifier(query)
    slug = (page.get("slug") or "").replace("-", " ")
    heads = " | ".join(page.get("headings") or [])
    text = page.get("text") or ""
    qwords = words(query)
    out = {"page": page.get("url"), "query": query, "modifier": mod}
    title = (page.get("title") or "").lower()
    if all(w in words(slug) for w in qwords) or (mod and re.search(rf"\b{re.escape(mod)}\b", slug)) \
            or (mod and (not EVENT.search(mod) or set(words(slug)) <= set(qwords))
                and re.search(rf"\b{re.escape(mod)}\b", title)):
        # An event in the title counts only on a page built for this entity alone
        # (/war-machine-2/ "release date, cast"), not on another subject's page.
        # An event ("season 2") must be in the slug: /physical-asia-winner/ had
        # "Season 2?" in its title and still lost the search once news broke.
        return {**out, "status": "primary", "evidence": f"slug /{page.get('slug')}/"}
    # The query's own detail ("35 minute", "61") must be on the page: on 3 Dec
    # "robert downey jr 35 minute workout" counted as answered by /wing-chun/
    # because the page says "training".
    known = set(words(slug)) | set(words(title)) | set(words(heads)) | set(words(mod or "")) | FILLER
    detail_ok = set(w for w in qwords if w not in known) <= set(words(text))
    if mod and EVENT.search(mod) is None and mod in ANSWER and detail_ok:
        m = re.search(ANSWER[mod], text, re.I)
        if m:
            start = max(0, m.start() - 60)
            return {**out, "status": "answered", "evidence": text[start:m.end() + 40].replace("\n", " ")}
    if mod and re.search(rf"\b{re.escape(mod)}\b", heads, re.I):
        # A section on an event ("Season 2: what we know") is not enough on its own.
        return {**out, "status": "mentioned" if EVENT.search(mod) else "primary", "evidence": "heading: " + next(
            h for h in page.get("headings") or [] if re.search(rf"\b{re.escape(mod)}\b", h, re.I))}
    if mod and mod in ANSWER and detail_ok and re.search(ANSWER[mod], text, re.I):
        m = re.search(ANSWER[mod], text, re.I)
        return {**out, "status": "mentioned", "evidence": text[max(0, m.start() - 60):m.end() + 40].replace("\n", " ")}
    if not mod and all(w in words(page.get("title")) + words(slug) + words(heads) for w in qwords):
        return {**out, "status": "primary", "evidence": "title/headings"}
    return {**out, "status": "gap", "evidence": None}


def coverage(query: str, pages: list[dict], entity: str | None = None) -> dict:
    """Best MFO page for the query's entity and how well it answers it.
    status: primary | answered | mentioned | gap | none."""
    found = pages_for(entity or " ".join(entity_words(query)), pages)
    if not found:
        return {"query": query, "status": "none", "page": None, "evidence": None, "modifier": modifier(query)}
    rank = {"primary": 0, "answered": 1, "mentioned": 2, "gap": 3}
    results = sorted((check(query, p) for p in found), key=lambda r: rank[r["status"]])
    best = results[0]
    best["other_pages"] = [p.get("url") for p in found if p.get("url") != best["page"]]
    return best


def is_answered(cov: dict) -> bool:
    """Nothing to do: MFO's page already answers this search."""
    if cov["status"] in ("primary", "answered"):
        return True
    # "mentioned" answers a fact query (age, height) but not an event (season 2).
    return cov["status"] == "mentioned" and not EVENT.search(cov.get("modifier") or "")
