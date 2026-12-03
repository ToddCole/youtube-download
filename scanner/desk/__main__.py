"""Daily Desk run:  python3 -m desk [--dry-run] [--afternoon]

--afternoon (trial, 4-11 Dec 2026, 16:05 cycle): only stories with a report
since the morning run, written to opportunities-afternoon.*; the morning's
picks count as already sent, so it doesn't repeat them.

Runs at the 07:05 cycle (run_cycle.py) when MFO_DESK=1 is set in ../.env (apps/youtube-download/.env), before
the digest, so the digest opens with the picks. --dry-run builds everything
and prints the briefs, but writes no report and logs no picks (the Claude
calls still run and still count against the cap).
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timedelta, timezone


def main() -> int:
    import settings

    settings.load()
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--afternoon", action="store_true")
    args = ap.parse_args()

    from desk import competitors, enrich, judge, learn, output, people, pipeline, site
    from seo_opportunity import CreditLedger, OpenSEOClient, OpenSEOError

    run_at = datetime.now(timezone.utc).replace(microsecond=0)
    today = (run_at + timedelta(hours=10)).date()
    errors = []

    cache = site.refresh()
    pages = site.pages_as_of(cache)
    pc = people.refresh(pages)
    try:
        client = OpenSEOClient()
    except OpenSEOError as exc:
        client, _ = None, errors.append(str(exc))
    desk = judge.Desk()
    if learn.due_weekly():
        try:
            n = learn.update_history_from_run_log(desk)
            print(f"run log: {n} new decisions")
        except Exception as exc:  # noqa: BLE001
            errors.append(f"run-log pass: {exc.__class__.__name__}: {exc}"[:200])
    rows = learn.outcomes(pages, client)
    recent = [{"day": r["day"], "entity": r["entity"], "headline": r.get("headline"), "action": r.get("action")}
              for r in rows if r["day"] >= (today - timedelta(days=3)).isoformat()]
    inp = pipeline.Inputs(run_at=run_at, pages=pages, people_cache=pc, history=learn.history(today, rows),
                          gsc_rows=enrich.gsc_rows_for(client, today - timedelta(days=3)),
                          competitor_items=competitors.fetch(today, cutoff=run_at),
                          people_spikes=people.watch(pc, today - timedelta(days=1)),
                          openseo_client=client, openseo_ledger=CreditLedger(), recent_sent=recent, serp=True,
                          lessons=learn.lessons(rows),
                          fresh_since=morning_run_at(output, run_at) if args.afternoon else None)
    result = pipeline.run(inp, desk)
    if args.afternoon:
        result["slot"] = "afternoon"
    result["log"]["errors"] += errors
    if args.dry_run:
        print(output.markdown(result))
    else:
        md, js = output.write(result)
        learn.log_picks(result)
        print(f"wrote {md.name} and {js.name}")
    print(json.dumps({"picks": len(result["picks"]), "nothing_today": result["nothing_today"],
                      "cost_usd": result["cost_usd"], "log": result["log"]}))
    return 0


def morning_run_at(output, run_at: datetime) -> str:
    """When this morning's run started (UTC ISO); 9 hours ago if it didn't run."""
    morning = output.load_latest() or {}
    today = (run_at + timedelta(hours=10)).date().isoformat()
    if morning.get("day") == today and morning.get("run_at"):
        return morning["run_at"]
    return (run_at - timedelta(hours=9)).strftime("%Y-%m-%dT%H:%M:%SZ")


if __name__ == "__main__":
    sys.exit(main())
