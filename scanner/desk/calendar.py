"""Dated hooks known in advance, flagged 0-3 days ahead.

Three sources, all free:
1. Birthdays of people MFO has a page on (desk_people.json, from Wikidata).
2. Dates stated on MFO's own pages: race weekends, release dates, finales,
   ballots, fight nights. A page about Coast to Kosci that says "20-22
   November" becomes "LIVE COVERAGE from Friday" two days ahead.
3. desk_calendar.json: hooks added by hand (one line each), for dates no
   page states yet.
"""

from __future__ import annotations

import json
import re
from datetime import date, timedelta
from pathlib import Path

SCANNER_DIR = Path(__file__).resolve().parent.parent
MANUAL = SCANNER_DIR / "desk_calendar.json"
LEAD_DAYS = 3

MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
_MON = r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
_DATE = re.compile(rf"\b(\d{{1,2}})(?:\s*(?:-|–|to)\s*(\d{{1,2}}))?\s+{_MON}\b(?:\s+(20[2-3]\d))?", re.I)
KINDS = [  # first match in the sentence wins
    ("ballot", r"\bballot|entries (?:open|close)|registrations? (?:open|close)|early bird"),
    ("release", r"\brelease[sd]?\b|premieres?|in cinemas|on netflix|streaming|in theatres|trailer|season \d+ (?:starts|drops)"),
    ("finale", r"\bfinale\b|grand final"),
    ("fight", r"\bufc \d+|\bfight night|\bmain event|\bheadlines?\b|weigh-?ins?|\bvs\.? "),
    ("race", r"\brace\b|marathon|ultra|triathlon|ironman|hyrox|starts? (?:on|at)|start line|gun goes|kosci|run\b|swim|ride\b"),
    ("event", r"\bevent\b|championships?|games\b|festival|competition|show\b|expo"),
]
_KIND_RES = [(k, re.compile(p, re.I)) for k, p in KINDS]
_META = re.compile(r"^\s*(?:(?:sources?|checked|updated|image|photo|credit|read more)\b|live:)|\bas of \d|\bcurrent\b", re.I)
_PAST = re.compile(r"\b(won|finished|was held|took place|last year|record set|died|born|in 19\d\d|in 20[01]\d)\b", re.I)


def _parse(m: re.Match, default_year: int) -> tuple[date, date] | None:
    d1, d2, mon, year = m.group(1), m.group(2), m.group(3), m.group(4)
    try:
        y = int(year) if year else default_year
        start = date(y, MONTHS[mon[:3].lower()], int(d1))
        end = date(y, MONTHS[mon[:3].lower()], int(d2)) if d2 else start
    except ValueError:
        return None
    return (start, end) if end >= start else None


_WEEKDAY = re.compile(r"\b(mon|tues|wednes|thurs|fri|satur|sun)day\s+", re.I)


def _sentences(text: str) -> list[str]:
    text = _WEEKDAY.sub("", text or "")  # "Thursday 26 to Saturday 28 November" -> "26 to 28 November"
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n", text or "") if 15 <= len(s.strip()) <= 400]


def _title_words(page: dict) -> set[str]:
    stop = {"the", "and", "what", "how", "with", "from", "your", "2026", "2027", "for", "who", "its", "his", "her"}
    return {w for w in re.findall(r"[a-z]{3,}", (page.get("title", "") + " " + page.get("slug", "")).lower().replace("-", " "))
            if w not in stop}


def page_hooks(page: dict, today: date) -> list[dict]:
    """Future-dated statements on one page about its own subject."""
    out, seen = [], set()
    title_words = _title_words(page)
    is_calendar = "calendar" in (page.get("slug") or "") or "events" in (page.get("slug") or "")
    published = (page.get("date") or "")[:10]
    year_hint = int(published[:4]) if published[:4].isdigit() else today.year
    page_kind = next((k for k, rx in _KIND_RES if rx.search(page.get("title", "") + " " + page.get("slug", ""))), None)
    for s in _sentences(page.get("text", "")):
        if _PAST.search(s) or _META.search(s) or "(checked" in s.lower():
            continue
        for m in _DATE.finditer(s):
            span = _parse(m, year_hint)
            if not span:
                continue
            start, end = span
            if not m.group(4) and start < today - timedelta(days=150):
                start, end = start.replace(year=start.year + 1), end.replace(year=end.year + 1)
            if end < today - timedelta(days=1) or start > today + timedelta(days=LEAD_DAYS):
                continue
            kind = next((k for k, rx in _KIND_RES if rx.search(s)), None)
            # On a page about an event, its own start / cut-off / opening lines count too.
            own_line = bool(page_kind) and re.search(r"\b(start|starts|cut-?off|finish|opens?|closes?|gates|"
                                                     r"in cinemas|on sale|kick-?off|day \d)\b", s, re.I)
            kind = kind or (page_kind if own_line else None)
            if not kind:
                continue
            about_page = bool(own_line) or len(title_words & set(re.findall(r"[a-z]{3,}", s.lower()))) >= 1
            if not (about_page or is_calendar):
                continue
            key = (start, kind)
            if key in seen:
                continue
            seen.add(key)
            out.append({"source": "calendar", "kind": kind, "start": start.isoformat(), "end": end.isoformat(),
                        "term": page.get("title"), "snippet": s[:240], "mfo_page": {"url": page.get("url")},
                        "from_events_calendar": is_calendar and not about_page})
    return out


def birthdays(people_cache: dict, today: date, lead: int = LEAD_DAYS) -> list[dict]:
    from desk.people import age_on

    out = []
    for person in (people_cache.get("people") or {}).values():
        b = person.get("birth_date")
        if not b:
            continue
        try:
            born = date.fromisoformat(b)
        except ValueError:
            continue
        for y in (today.year, today.year + 1):
            try:
                day = born.replace(year=y)
            except ValueError:  # 29 Feb
                day = date(y, 3, 1)
            if 0 <= (day - today).days <= lead:
                out.append({"source": "calendar", "kind": "birthday", "start": day.isoformat(), "end": day.isoformat(),
                            "term": person["name"], "person": person,
                            "snippet": f"{person['name']} turns {age_on(b, day)} on {day.strftime('%-d %B')}",
                            "mfo_page": {"url": person["mfo_urls"][0]} if person.get("mfo_urls") else None})
    return out


def manual(today: date, path: Path = MANUAL) -> list[dict]:
    try:
        rows = json.loads(path.read_text(encoding="utf-8")).get("hooks") or []
    except (OSError, ValueError):
        return []
    out = []
    for r in rows:
        try:
            start = date.fromisoformat(r["start"])
            end = date.fromisoformat(r.get("end") or r["start"])
        except (KeyError, ValueError):
            continue
        if end >= today and (start - today).days <= int(r.get("lead_days", LEAD_DAYS)):
            out.append({"source": "calendar", "kind": r.get("kind", "event"), "start": start.isoformat(),
                        "end": end.isoformat(), "term": r.get("name"), "snippet": r.get("note", ""),
                        "mfo_page": {"url": r["mfo_url"]} if r.get("mfo_url") else None})
    return out


def hooks(pages: list[dict], people_cache: dict, today: date) -> list[dict]:
    out = birthdays(people_cache, today) + manual(today)
    for p in pages:
        out += page_hooks(p, today)
    for h in out:
        days = (date.fromisoformat(h["start"]) - today).days
        h["days_ahead"] = days
        h["when"] = "today" if days == 0 else ("on now" if days < 0 else f"in {days} day{'s' if days > 1 else ''}")
    out.sort(key=lambda h: (h.get("from_events_calendar", False), h["start"]))
    return out
