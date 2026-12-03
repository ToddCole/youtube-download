"""The Opportunity Desk in three places:

1. reports/opportunities-latest.md : the briefs, ready to paste into the
   writing session (plain text, short lines);
2. reports/opportunities-latest.json : what the Today board shows;
3. digest messages (ntfy + email), first in the morning digest.
"""

from __future__ import annotations

import json
from pathlib import Path

SCANNER_DIR = Path(__file__).resolve().parent.parent
REPORTS = SCANNER_DIR / "reports"
MD = REPORTS / "opportunities-latest.md"
JSON = REPORTS / "opportunities-latest.json"
AFTERNOON_MD = REPORTS / "opportunities-afternoon.md"
AFTERNOON_JSON = REPORTS / "opportunities-afternoon.json"
AFTERNOON_RANK = 10   # afternoon picks are ranked 11-15, so votes don't clash with the morning's
SITE = "https://mensfitnessonline.com.au"


def _k(n) -> str:
    if n is None:
        return "?"
    return f"{n / 1000:.1f}k".replace(".0k", "k") if n >= 1000 else str(n)


def _name(pick: dict) -> str:
    return ((pick.get("person") or {}).get("name") or pick.get("entity") or "").strip().lower()


def ordered_searches(pick: dict) -> list[dict]:
    """The pick's own target searches first, the bare name last. A name's
    volume (90.5k for 'ryan gosling') says little about what a workout page
    will win, so it should not lead (4 Dec 2026)."""
    name = _name(pick)
    targets = [t.lower() for t in pick.get("target_queries") or []]
    def key(q):
        ql = q["query"].lower()
        return (ql == name, targets.index(ql) if ql in targets else len(targets))
    return sorted(pick.get("searches") or [], key=key)


def headline_demand(pick: dict) -> str:
    """One line for the email: the pick's most specific search, then the name's
    volume, labelled as such."""
    name = _name(pick)
    searches = ordered_searches(pick)
    specific = [q for q in searches if q["query"].lower() != name]
    best = next((q for q in specific if q.get("au") or q.get("us")), specific[0] if specific else None)
    named = next((q for q in searches if q["query"].lower() == name and (q.get("au") or q.get("us"))), None)
    parts = []
    if best:
        parts.append(f"{best['query']}: " + (f"AU {_k(best.get('au'))}, US {_k(best.get('us'))}"
                                            if best.get("au") or best.get("us") else "no search data yet"))
    if named:
        parts.append(f"name search '{named['query']}': AU {_k(named.get('au'))}, US {_k(named.get('us'))}")
    return " · ".join(parts)


def _aest(stamp: str) -> str:
    """'2026-12-02T15:06' (UTC) -> '3 Dec 01:06 AEST'."""
    from datetime import datetime, timedelta

    t = datetime.fromisoformat(stamp[:16]) + timedelta(hours=10)
    return f"{t.day} {t:%b %H:%M} AEST"


def coverage_window(pick: dict) -> str:
    """When the story's oldest and newest reports came out. 'First seen' alone
    read as 'when the news broke': on 4 Dec it showed Adesanya's City Kickboxing
    story (2 Dec), not the opponent switch (3 Dec), which made a same-day pick
    look a day late."""
    first, last = pick.get("first_seen"), pick.get("latest")
    if not first:
        return ""
    if not last or last[:16] == first[:16]:
        return f"Reported: {_aest(first)}"
    return f"Reports from {_aest(first)} to {_aest(last)}"


def demand_lines(pick: dict, limit: int = 4) -> list[str]:
    out = []
    for q in ordered_searches(pick)[:limit]:
        bits = [f"AU {_k(q.get('au'))}/mo", f"US {_k(q.get('us'))}/mo"]
        if q.get("kd") is not None:
            bits.append(f"KD {q['kd']}")
        g = q.get("gsc")
        if g:
            bits.append(f"MFO #{g['position']} ({g['impressions_28d']} impressions in 28 days)")
        status = {"primary": "MFO page built for it", "answered": "MFO page already answers it",
                  "mentioned": "MFO only mentions it", "gap": "MFO page doesn't answer it", "none": "no MFO page"}[q["mfo"]]
        out.append(f"- \"{q['query']}\": " + ", ".join(bits) + f". {status}" + (f" ({q['mfo_page']})" if q.get("mfo_page") else ""))
    return out


def action_line(pick: dict) -> str:
    if pick["action"] == "UPDATE":
        return f"UPDATE {pick.get('update_slug') or '?'}" + (f": {pick['gap']}" if pick.get("gap") else "")
    if pick["action"] == "LIVE COVERAGE":
        return f"LIVE COVERAGE on {pick.get('update_slug') or 'a new page'}"
    return "NEW PAGE"


def brief_markdown(pick: dict, n: int) -> str:
    person = pick.get("person") or {}
    lines = [f"## {n}. {pick['headline']}", "", f"Action: {action_line(pick)}",
             f"Deadline: {pick['deadline']}. Confidence: {pick['confidence']} ({pick['would_change']})", "",
             f"Why now: {pick['why_now']}"]
    when = coverage_window(pick)
    if when:
        lines.append(when)
    lines += ["", "Demand:"] + (demand_lines(pick) or ["- no search data yet"])
    if person:
        who = [person.get("name")]
        if person.get("age") is not None:
            who.append(f"age {person['age']}")
        if person.get("nickname"):
            who.append(f"nickname \"{person['nickname']}\"")
        if person.get("nationality"):
            who.append("/".join(person["nationality"]))
        if person.get("description"):
            who.append(person["description"])
        lines += ["", "The person: " + ", ".join(str(w) for w in who if w)]
    lines += ["", f"Angle: {pick['angle']}", "", "Facts to confirm:"] + [f"- {f}" for f in pick.get("facts_to_confirm") or []]
    if pick.get("sources"):
        lines += ["", "Sources:"] + [f"- {s['label']}: {s['text']} {s['url']}" for s in pick["sources"]]
    if person:
        socials = person.get("socials") or []
        lines += ["", "Their own channels to embed:"] + ([f"- {s['site']}: {s['url']}" for s in socials]
                                                        or ["- none listed on Wikidata; check their verified accounts"])
    lines += ["", "Images:"] + [f"- {i['what']}" + (f": {i['url']}" if i.get("url") else "") for i in pick.get("images") or []]
    if pick.get("internal_links"):
        lines += ["", "Link from / to:"] + [f"- {l['url']} ({l['title']})" for l in pick["internal_links"]]
    lines += ["", f"Search targets: {', '.join(pick.get('target_queries') or [])}",
              f"Why this one: {pick['reason']}"]
    return "\n".join(lines)


def markdown(result: dict) -> str:
    day = result["day"]
    label = "Afternoon Desk" if result.get("slot") == "afternoon" else "Opportunity Desk"
    head = [f"# MFO {label}: {day}", "", result.get("note") or ""]
    if result.get("nothing_today") or not result.get("picks"):
        return "\n".join(head + ["", "Nothing worth writing today."]) + "\n"
    body = [brief_markdown(p, n) for n, p in enumerate(result["picks"], 1)]
    names = {c["id"]: c.get("entity") for c in result.get("candidates") or []}
    turned = [f"- {(names.get(r['id']) or r['id']).title()}: {r['reason']}" for r in result.get("rejected") or []]
    tail = ["", "## Turned down", ""] + turned if turned else []
    cost = f"\nDesk cost today: US${result.get('cost_usd', 0):.3f}\n"
    return "\n".join(head) + "\n\n" + "\n\n".join(body) + "\n" + "\n".join(tail) + cost


def scan_id(day_iso: str) -> int:
    """Stand-in scan id for votes: 8YYYYMMDD (free days use 9YYYYMMDD)."""
    return int("8" + day_iso.replace("-", ""))


def write(result: dict) -> tuple[Path, Path]:
    REPORTS.mkdir(exist_ok=True)
    result["scan_id"] = scan_id(result["day"])
    afternoon = result.get("slot") == "afternoon"
    for n, p in enumerate(result.get("picks") or [], 1):
        p["brief_md"] = brief_markdown(p, n)
        if afternoon:
            p["rank"] = AFTERNOON_RANK + n
    md, js = (AFTERNOON_MD, AFTERNOON_JSON) if afternoon else (MD, JSON)
    md.write_text(markdown(result), encoding="utf-8")
    js.write_text(json.dumps(result, indent=1, ensure_ascii=False, default=str) + "\n", encoding="utf-8")
    return md, js


def digest_messages(result: dict | None) -> list[dict]:
    """ntfy messages: one header, then one per pick (short; the full brief is in the .md)."""
    if not result:
        return []
    pm = result.get("slot") == "afternoon"
    if result.get("nothing_today") or not result.get("picks"):
        title = ("🗞 Afternoon Desk: nothing new since this morning" if pm
                 else "🗞 Opportunity Desk: nothing worth writing today")
        return [{"title": title, "message": result.get("note") or "", "priority": 2 if pm else 3, "tags": ["newspaper"]}]
    n_picks = len(result["picks"])
    msgs = [{"title": f"🗞 {'Afternoon Desk' if pm else 'Opportunity Desk'}: {n_picks} pick{'s' if n_picks > 1 else ''} "
                      f"{'since this morning' if pm else 'today'}",
             "message": result.get("note") or "", "priority": 4, "tags": ["newspaper"]}]
    for n, p in enumerate(result["picks"], 1):
        line = headline_demand(p)
        demand = f"\n{line}" if line else ""
        msgs.append({"title": f"{n}. {p['headline']}", "priority": 4 if p["deadline"] == "today" else 3,
                     "message": f"{action_line(p)}\n{p['why_now']}{demand}\nDeadline: {p['deadline']} · {p['confidence']} confidence",
                     "tags": ["dart"], "desk_rank": n})
    return msgs


def load_latest(afternoon: bool = False) -> dict | None:
    try:
        return json.loads((AFTERNOON_JSON if afternoon else JSON).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
