"""Backtest: replay past mornings through the Desk and score it against what
the editor actually did (desk/backtest_labels.json), next to the old board
(what the digest really sent that morning, from sent_items).

    python3 -m desk.backtest --start 2026-11-14 --end 2026-11-27 [--force]
    python3 -m desk.backtest --score-only

Each replayed morning sees only what existed then:
- trending snapshots and GSC rising rows stored before 07:05 that day;
- MFO pages published before then (and only the people on them);
- GSC rows ending 3 days before (Search Console's lag);
- competitor posts dated before the run (Google News, after:/before:);
- the editor's picks and skips from the 30 days before.
Known leaks, kept small on purpose and reported: OpenSEO volumes are today's
monthly averages; page text is today's (a page edited later may look
fuller than it was).

Per-day results are cached in desk_state/backtest/; --force reruns them.
Spend goes to separate ledgers (desk_state/backtest_*.json) so the backtest
never eats the live day's caps.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

SCANNER_DIR = Path(__file__).resolve().parent.parent
STATE = SCANNER_DIR / "desk_state"
OUT_DIR = STATE / "backtest"
LABELS = Path(__file__).resolve().parent / "backtest_labels.json"
HISTORY = STATE / "history.json"
TREND_DB = SCANNER_DIR / "trend_radar.db"
CLAUDE_CAP = 4.0      # US$ for a whole backtest
CREDIT_CAP = 1500     # OpenSEO credits for a whole backtest


def run_at_for(day: date) -> datetime:
    """07:05 AEST (UTC+10) on `day`, as UTC."""
    return datetime(day.year, day.month, day.day, 7, 5, tzinfo=timezone.utc) - timedelta(hours=10)


def people_as_of(cache: dict, pages: list[dict]) -> dict:
    live = {p["url"] for p in pages}
    people = {}
    for t, p in (cache.get("people") or {}).items():
        urls = [u for u in p.get("mfo_urls") or [] if u in live]
        if urls:
            people[t] = {**p, "mfo_urls": urls}
    return {"people": people, "checked": {}}


def recent_sent(day: date, n: int = 3) -> list[dict]:
    out = []
    for k in range(n, 0, -1):
        d = day - timedelta(days=k)
        path = OUT_DIR / f"{d.isoformat()}.json"
        if path.exists():
            for p in json.loads(path.read_text(encoding="utf-8")).get("picks") or []:
                out.append({"day": d.isoformat(), "entity": p.get("entity"), "headline": p.get("headline"), "action": p.get("action")})
    return out


def replay(day: date, *, client, credit_ledger, claude_ledger, history: list[dict]) -> dict:
    from desk import competitors, enrich, judge, people, pipeline, site

    run_at = run_at_for(day)
    pages = site.pages_as_of(site.load(), (run_at + timedelta(hours=10)).strftime("%Y-%m-%dT%H:%M"))
    pc = people_as_of(people.load_cache(), pages)
    hist = [h for h in history if (day - timedelta(days=30)).isoformat() <= h["date"] < day.isoformat()]
    inp = pipeline.Inputs(run_at=run_at, pages=pages, people_cache=pc, history=hist,
                          gsc_rows=enrich.gsc_rows_for(client, day - timedelta(days=3)),
                          competitor_items=competitors.fetch(day, cutoff=run_at),
                          people_spikes=people.watch(pc, day - timedelta(days=1)),
                          openseo_client=client, openseo_ledger=credit_ledger, recent_sent=recent_sent(day))
    return pipeline.run(inp, judge.Desk(ledger=claude_ledger))


# --- Scoring -------------------------------------------------------------------------

def _text_of_pick(p: dict) -> str:
    parts = [p.get("entity"), p.get("headline"), p.get("update_slug"), " ".join(p.get("target_queries") or [])]
    return " ".join(x for x in parts if x).lower().replace("-", " ")


def _hits(text: str, aliases: list[str]) -> bool:
    import re

    t = text.lower().replace("’", "'")
    return any(re.search(rf"(?<![a-z]){re.escape(a.lower())}(?![a-z])", t) for a in aliases)


def old_board(day: date, db_path: Path = TREND_DB) -> list[dict]:
    """What the 07:05 digest really sent that morning."""
    run = run_at_for(day)
    lo, hi = (run - timedelta(minutes=30)).strftime("%Y-%m-%dT%H:%M:%SZ"), (run + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    conn = sqlite3.connect(db_path)
    rows = conn.execute("SELECT kind, headline, urls_json FROM sent_items WHERE sent_at >= ? AND sent_at <= ?", (lo, hi)).fetchall()
    conn.close()
    return [{"entity": h, "headline": h, "update_slug": " ".join(json.loads(u or "[]")), "kind": k} for k, h, u in rows]


def score(days: dict[str, list[dict]], labels: dict) -> dict:
    """days: {iso_day: [picks]}. Recall over positives whose window falls in the
    replayed range; precision over all picks."""
    span = sorted(days)
    pos = [p for p in labels["positives"] if p["to"] >= span[0] and p["from"] <= span[-1]]
    caught, missed = [], []
    for p in pos:
        hit = None
        for d in span:
            if p["from"] <= d <= p["to"]:
                for pick in days[d]:
                    if _hits(_text_of_pick(pick), p["aliases"]):
                        hit = {"day": d, "action": pick.get("action"), "headline": pick.get("headline")}
                        break
            if hit:
                break
        (caught if hit else missed).append({**p, "hit": hit})
    good = noise = other = 0
    graded = []
    for d in span:
        for pick in days[d]:
            text = _text_of_pick(pick)
            near = [p for p in labels["positives"] if _hits(text, p["aliases"]) and
                    (date.fromisoformat(p["from"]) - timedelta(days=2)).isoformat() <= d <= (date.fromisoformat(p["to"]) + timedelta(days=2)).isoformat()]
            bad = [n for n in labels["negatives"] if _hits(text, n["aliases"])]
            verdict = "good" if near else ("noise" if bad else "unlabelled")
            good += verdict == "good"
            noise += verdict == "noise"
            other += verdict == "unlabelled"
            graded.append({"day": d, "verdict": verdict, "headline": pick.get("headline"), "action": pick.get("action"),
                           "matched": (near or bad or [{}])[0].get("entity")})
    total = good + noise + other
    return {"days": len(span), "positives": len(pos), "caught": len(caught), "recall": round(len(caught) / max(len(pos), 1), 3),
            "picks": total, "good": good, "noise": noise, "unlabelled": other,
            "precision": round(good / max(total, 1), 3), "noise_rate": round(noise / max(total, 1), 3),
            "caught_list": caught, "missed_list": missed, "graded": graded}


def main() -> int:
    import settings

    settings.load()
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="2026-11-14")
    ap.add_argument("--end", default="2026-11-27")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--score-only", action="store_true")
    args = ap.parse_args()
    import os

    os.environ["MFO_DESK_OFFLINE"] = "1"
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    labels = json.loads(LABELS.read_text(encoding="utf-8"))
    start, end = date.fromisoformat(args.start), date.fromisoformat(args.end)
    days = [start + timedelta(days=n) for n in range((end - start).days + 1)]
    if not args.score_only:
        from seo_opportunity import CreditLedger, OpenSEOClient
        from trend_radar.claude_client import SpendLedger

        client = OpenSEOClient()
        credit_ledger = CreditLedger(STATE / "backtest_credits.json", daily_cap=CREDIT_CAP)
        claude_ledger = SpendLedger(STATE / "backtest_spend.json", daily_cap_usd=CLAUDE_CAP)
        history = json.loads(HISTORY.read_text(encoding="utf-8")) if HISTORY.exists() else []
        for d in days:
            path = OUT_DIR / f"{d.isoformat()}.json"
            if path.exists() and not args.force:
                continue
            try:
                out = replay(d, client=client, credit_ledger=credit_ledger, claude_ledger=claude_ledger, history=history)
            except Exception as exc:  # noqa: BLE001
                print(f"{d}: failed: {exc.__class__.__name__}: {exc}"[:300], file=sys.stderr)
                continue
            path.write_text(json.dumps(out, indent=1, default=str) + "\n", encoding="utf-8")
            print(f"{d}: {len(out['picks'])} picks, US${out['cost_usd']:.3f}, {out['log']}")
    desk_days, board_days, cost = {}, {}, []
    for d in days:
        path = OUT_DIR / f"{d.isoformat()}.json"
        if path.exists():
            out = json.loads(path.read_text(encoding="utf-8"))
            desk_days[d.isoformat()] = out["picks"]
            cost.append(out["cost_usd"])
            board_days[d.isoformat()] = old_board(d)
    if not desk_days:
        print("no replayed days")
        return 1
    result = {"desk": score(desk_days, labels), "old_board": score(board_days, labels),
              "cost_per_day_usd": round(sum(cost) / len(cost), 4), "cost_total_usd": round(sum(cost), 3)}
    (STATE / "backtest_result.json").write_text(json.dumps(result, indent=1) + "\n", encoding="utf-8")
    for name in ("desk", "old_board"):
        r = result[name]
        print(f"{name:9}: recall {r['caught']}/{r['positives']} ({r['recall']:.0%}), precision {r['good']}/{r['picks']} "
              f"({r['precision']:.0%}), noise {r['noise']} ({r['noise_rate']:.0%}), unlabelled {r['unlabelled']}")
    print(f"cost: US${result['cost_per_day_usd']:.3f} a day, US${result['cost_total_usd']:.2f} total")
    return 0


if __name__ == "__main__":
    sys.exit(main())
