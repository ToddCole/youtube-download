"""One Desk run: gather -> cluster -> Haiku keep -> enrich -> Sonnet judge -> briefs.

Live and backtest share this function. Everything time-dependent comes in
as an argument (run time, pages as of then, GSC rows ending then, feeds up
to then), so a replayed morning can't see the future.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta


@dataclass
class Inputs:
    run_at: datetime                      # UTC
    pages: list[dict]                     # MFO pages published by then (site.pages_as_of)
    people_cache: dict
    history: list[dict]                   # editor's picks/skips before run_at, oldest first
    gsc_rows: list[dict] = field(default_factory=list)
    competitor_items: list[dict] = field(default_factory=list)
    people_spikes: list[dict] = field(default_factory=list)
    openseo_client: object = None
    openseo_ledger: object = None
    exclude: set = field(default_factory=set)   # entities never to pick again (hard)
    recent_sent: list[dict] = field(default_factory=list)
    db_path: object = None       # trend_radar.db override (tests)
    serp: bool = False           # live only: read page one for the top candidates
    lessons: str = ""            # learn.lessons(): how past Desk picks turned out
    fresh_since: str | None = None   # afternoon run: only stories with a report after this (UTC ISO)
    news_lookup: object = None   # override for tests: (name, day, run_at) -> [items]  # Desk picks of the last 3 days: {day, entity, headline, action}

    @property
    def today(self) -> date:
        return (self.run_at + timedelta(hours=10)).date()


NEWS_LOOKUPS = 12
TURF = {"wikipedia", "people_watch", "calendar", "gsc_rising", "evergreen", "netflix"}
TURF_MAX = 12


def run(inp: Inputs, desk) -> dict:
    from desk import briefs, candidates, enrich
    from desk.judge import MAX_KEEP

    items = candidates.gather(inp.run_at, pages=inp.pages, people_cache=inp.people_cache,
                              competitor_items=inp.competitor_items, people_spikes=inp.people_spikes,
                              **({"db_path": inp.db_path} if inp.db_path else {}))
    resolver = candidates.Resolver(inp.pages, inp.people_cache)
    stories = candidates.cluster(items, resolver)
    by_id = {s["id"]: s for s in stories}
    log = {"items": len(items), "stories": len(stories), "errors": []}

    pre = desk.prefilter([candidates.brief_line(s) for s in stories])
    kept = []
    for k in pre.keep:
        s = by_id.get(k.id)
        if s and s["entity"] not in inp.exclude:
            s.update(queries=k.queries, why=k.why, judge_kind=k.kind, strength=k.strength)
            kept.append(s)
    # Haiku's strength and the signal together: a strong single headline must not
    # push out a person spiking on Wikipedia or a story on MFO's own turf.
    # MFO's own turf goes to the judge even if Haiku dropped it: a person
    # spiking on Wikipedia, a calendar hook, a GSC rising search, the Netflix chart.
    kept_ids = {s["id"] for s in kept}
    turf = [s for s in stories if s["id"] not in kept_ids and s["entity"] not in inp.exclude
            and TURF & set(s["sources"]) and (s["kind"] in ("person", "mfo_subject") or {"calendar", "evergreen"} & set(s["sources"]))]
    for s in sorted(turf, key=lambda s: -s["signal"])[:TURF_MAX]:
        name = s["entity"]
        s.update(queries=[name, f"{name} age", f"{name} workout"] if s["kind"] == "person" else [name],
                 why="on MFO's turf (auto-kept)", judge_kind=s["kind"], strength=3)
        kept.append(s)
    kept.sort(key=lambda s: -(12 * (s.get("strength") or 0) + min(s["signal"], 60)))
    kept = kept[:MAX_KEEP + TURF_MAX]
    log["kept"] = len(kept)
    log["kept_entities"] = [f"{s['entity']} ({s.get('strength')})" for s in kept]

    # A spike or a date with no news item: find out what happened (free, date-bounded).
    from desk.competitors import news_for

    looked = 0
    for s in kept:
        if looked >= NEWS_LOOKUPS:
            break
        if s["kind"] in ("person", "mfo_subject", "named") and not ({"news", "competitor", "news_search"} & set(s["sources"])):
            name = (s.get("person") or {}).get("name") or s["entity"]
            found = inp.news_lookup(name, inp.today, inp.run_at) if inp.news_lookup else news_for(name, inp.today, inp.run_at)
            looked += 1
            if found:
                s["items"] += found
                s["sources"] = sorted({i.get("source") for i in s["items"]})
    log["news_lookups"] = looked

    if inp.fresh_since:
        # Afternoon run (trial from 4 Dec 2026): only stories with a report since
        # the morning run; the morning already judged everything older.
        def newest(st):
            return max((i.get("published") or i.get("seen_at") or "" for i in st["items"]), default="")
        before = len(kept)
        kept = [st for st in kept if newest(st)[:16] > inp.fresh_since[:16]]
        log["fresh_since"] = inp.fresh_since
        log["dropped_not_fresh"] = before - len(kept)

    keywords = enrich.keywords_for(kept)
    dem = enrich.fetch_demand(keywords, inp.openseo_client, inp.openseo_ledger)
    log["errors"] += dem["errors"]
    log["keywords"] = len(keywords)
    cands = [enrich.enrich(s, pages=inp.pages, metrics=dem["metrics"], gsc_rows=inp.gsc_rows, today=inp.today)
             for s in kept]

    if inp.serp and inp.openseo_client is not None:
        from desk import serp

        open_ = [c for c in cands if c["best_potential_clicks"] and any(q["mfo"] in ("none", "gap", "mentioned") for q in c["searches"])]
        open_.sort(key=lambda c: -c["best_potential_clicks"])
        top = {c["id"]: max((q for q in c["searches"] if q["potential_clicks"]), key=lambda q: q["potential_clicks"])["query"]
               for c in open_[:serp.MAX_PER_DAY]}
        found = serp.check(list(top.values()), inp.openseo_client, inp.openseo_ledger, inp.today)
        for c in cands:
            if c["id"] in top and top[c["id"]] in found:
                c["serp"] = {"query": top[c["id"]], **{k: found[top[c["id"]]][k] for k in ("line", "weak")}}
        log["serp_checked"] = len(found)

    verdict = desk.judge(cands, inp.history, inp.today.strftime("%A %-d %B %Y"), inp.recent_sent, inp.lessons) if cands else None
    cand_by_id = {c["id"]: c for c in cands}
    picks = []
    if verdict and not verdict.nothing_today:
        chosen = [p for p in sorted(verdict.picks, key=lambda p: p.rank)[:5] if p.id in by_id]
        _top_up(chosen, by_id, cand_by_id, inp, log)
        for p in chosen:
            picks.append(briefs.build(p.model_dump(), by_id[p.id], cand_by_id.get(p.id), inp.pages, inp.today))
    return {"run_at": inp.run_at.strftime("%Y-%m-%dT%H:%M:%SZ"), "day": inp.today.isoformat(),
            "nothing_today": bool(verdict and verdict.nothing_today) or (verdict is not None and not picks),
            "note": verdict.note if verdict else "No candidates today.",
            "picks": picks, "rejected": [r.model_dump() for r in (verdict.rejected if verdict else [])],
            "candidates": cands, "log": log, "cost_usd": desk.cost(),
            "usage": {m: u.as_dict() for m, u in desk.usage.items()}}


TOP_UP_KEYWORDS = 12


def _top_up(chosen, by_id, cand_by_id, inp, log) -> None:
    """The brief shows the searches the judge chose to target, so make sure
    those carry numbers and are checked against the page being updated
    (on 3 Dec the Arnold Classic pick was checked against /hadi-choopan/)."""
    from desk import enrich

    for p in chosen:
        s = by_id[p.id]
        targets = [q for q in p.target_queries if q]
        s["queries"] = list(dict.fromkeys(targets + list(s.get("queries") or [])))[:3]
    keywords = enrich.keywords_for([by_id[p.id] for p in chosen])
    dem = enrich.fetch_demand(keywords, inp.openseo_client, inp.openseo_ledger, max_new=TOP_UP_KEYWORDS,
                              **({"db_path": inp.db_path} if inp.db_path else {}))
    log["errors"] += dem["errors"]
    log["top_up_keywords"] = len(keywords)
    for p in chosen:
        old = cand_by_id.get(p.id) or {}
        fresh = enrich.enrich(by_id[p.id], pages=inp.pages, metrics=dem["metrics"], gsc_rows=inp.gsc_rows,
                              today=inp.today, page_slug=p.update_slug)
        if old.get("serp"):
            fresh["serp"] = old["serp"]
        cand_by_id[p.id] = fresh
