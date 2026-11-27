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
    recent_sent: list[dict] = field(default_factory=list)  # Desk picks of the last 3 days: {day, entity, headline, action}

    @property
    def today(self) -> date:
        return (self.run_at + timedelta(hours=10)).date()


def run(inp: Inputs, desk) -> dict:
    from desk import briefs, candidates, enrich
    from desk.judge import MAX_KEEP

    items = candidates.gather(inp.run_at, pages=inp.pages, people_cache=inp.people_cache,
                              competitor_items=inp.competitor_items, people_spikes=inp.people_spikes)
    resolver = candidates.Resolver(inp.pages, inp.people_cache)
    stories = candidates.cluster(items, resolver)
    by_id = {s["id"]: s for s in stories}
    log = {"items": len(items), "stories": len(stories), "errors": []}

    pre = desk.prefilter([candidates.brief_line(s) for s in stories])
    kept = []
    for k in pre.keep:
        s = by_id.get(k.id)
        if s and s["entity"] not in inp.exclude:
            s.update(queries=k.queries, why=k.why, judge_kind=k.kind)
            kept.append(s)
    kept.sort(key=lambda s: -s["signal"])
    kept = kept[:MAX_KEEP]
    log["kept"] = len(kept)

    keywords = enrich.keywords_for(kept)
    dem = enrich.fetch_demand(keywords, inp.openseo_client, inp.openseo_ledger)
    log["errors"] += dem["errors"]
    log["keywords"] = len(keywords)
    cands = [enrich.enrich(s, pages=inp.pages, metrics=dem["metrics"], gsc_rows=inp.gsc_rows, today=inp.today)
             for s in kept]

    verdict = desk.judge(cands, inp.history, inp.today.strftime("%A %-d %B %Y"), inp.recent_sent) if cands else None
    cand_by_id = {c["id"]: c for c in cands}
    picks = []
    if verdict and not verdict.nothing_today:
        for p in sorted(verdict.picks, key=lambda p: p.rank)[:5]:
            if p.id in by_id:
                picks.append(briefs.build(p.model_dump(), by_id[p.id], cand_by_id.get(p.id), inp.pages, inp.today))
    return {"run_at": inp.run_at.strftime("%Y-%m-%dT%H:%M:%SZ"), "day": inp.today.isoformat(),
            "nothing_today": bool(verdict and verdict.nothing_today) or (verdict is not None and not picks),
            "note": verdict.note if verdict else "No candidates today.",
            "picks": picks, "rejected": [r.model_dump() for r in (verdict.rejected if verdict else [])],
            "candidates": cands, "log": log, "cost_usd": desk.cost(),
            "usage": {m: u.as_dict() for m, u in desk.usage.items()}}
