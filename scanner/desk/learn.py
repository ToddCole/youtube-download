"""Learn from what happened to each pick.

- log_picks(): every pick the Desk sends goes to desk_state/picks.jsonl.
- outcomes(): for each logged pick,
    published  a new MFO page on the entity appeared after the pick (site cache)
    updated    the page the pick named was modified after the pick
    vote       👍/👎 from the phone or the board (pick_feedback, scan id 8YYYYMMDD)
    clicks     GSC clicks on that page at 7 and 28 days (OpenSEO, free)
- history(): what the judge sees as "the editor's recent picks and skips":
  the seeded run-log decisions (desk_state/history.json), new run-log
  decisions (Haiku reads entries added since the last pass, weekly), and
  the Desk's own picks with their outcome.
- lessons(): hit rate by kind and action, for the judge prompt.
"""

from __future__ import annotations

import json
import re
import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path

SCANNER_DIR = Path(__file__).resolve().parent.parent
STATE = SCANNER_DIR / "desk_state"
PICKS = STATE / "picks.jsonl"
HISTORY = STATE / "history.json"
LEARN_STATE = STATE / "learn_state.json"
TREND_DB = SCANNER_DIR / "trend_radar.db"
RUN_LOG = Path.home() / "Projects/tools/mfo-cluster-publisher/docs/run-log.md"   # read-only
SITE = "https://mensfitnessonline.com.au"


def log_picks(result: dict, path: Path = PICKS) -> int:
    STATE.mkdir(exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        for p in result.get("picks") or []:
            fh.write(json.dumps({"day": result["day"], "rank": p.get("rank"), "entity": p.get("entity"),
                                 "kind": p.get("kind"), "action": p.get("action"), "slug": p.get("update_slug"),
                                 "headline": p.get("headline"), "queries": p.get("target_queries"),
                                 "confidence": p.get("confidence"), "scan_id": result.get("scan_id")},
                                ensure_ascii=False) + "\n")
    return len(result.get("picks") or [])


def load_picks(path: Path = PICKS) -> list[dict]:
    try:
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    except OSError:
        return []


def outcome(pick: dict, pages: list[dict], votes: dict) -> dict:
    """What happened to one pick, from the site cache and the votes."""
    from desk import coverage

    day = pick["day"]
    out = {"vote": votes.get((pick.get("scan_id"), pick.get("rank")))}
    for p in coverage.pages_for(pick["entity"], pages, limit=5):
        if (p.get("date") or "")[:10] >= day:
            out.update(status="published", url=p["url"], on=p["date"][:10])
            return out
    if pick.get("slug"):
        page = next((p for p in pages if p["url"] == SITE + pick["slug"]), None)
        if page and (page.get("modified") or "")[:10] >= day:
            out.update(status="updated", url=page["url"], on=page["modified"][:10])
            return out
    age = (date.today() - date.fromisoformat(day)).days
    out["status"] = "not yet" if age <= 3 else "not done"
    return out


def votes(db_path: Path = TREND_DB) -> dict:
    try:
        conn = sqlite3.connect(db_path)
        rows = conn.execute("SELECT scan_id, rank, vote FROM pick_feedback WHERE scan_id >= 800000000 AND scan_id < 900000000 "
                            "ORDER BY at").fetchall()
        conn.close()
    except sqlite3.Error:
        return {}
    return {(s, r): v for s, r, v in rows}


def clicks(client, url: str, start: date, days: int) -> int | None:
    from seo_opportunity import gsc_rows

    end = start + timedelta(days=days)
    if end > date.today() - timedelta(days=3):
        return None
    try:
        rows = gsc_rows(client, startDate=start.isoformat(), endDate=end.isoformat(), dimensions=["page"],
                        filters=[{"dimension": "page", "operator": "equals", "expression": url}])
    except Exception:  # noqa: BLE001
        return None
    return int(sum(r.get("clicks") or 0 for r in rows))


def outcomes(pages: list[dict], client=None) -> list[dict]:
    v = votes()
    out = []
    for pick in load_picks():
        o = outcome(pick, pages, v)
        if client is not None and o.get("url"):
            start = date.fromisoformat(o["on"])
            o["clicks_7d"] = clicks(client, o["url"], start, 7)
            o["clicks_28d"] = clicks(client, o["url"], start, 28)
        out.append({**pick, "outcome": o})
    return out


def lessons(rows: list[dict]) -> str:
    """Plain lines for the judge: how often each kind of pick got done."""
    if not rows:
        return ""
    by: dict[str, list[int]] = {}
    for r in rows:
        if r["outcome"]["status"] == "not yet":
            continue
        k = f"{r.get('kind')} / {r.get('action')}"
        done = r["outcome"]["status"] in ("published", "updated")
        by.setdefault(k, [0, 0])
        by[k][0] += done
        by[k][1] += 1
    lines = [f"- {k}: {d} of {n} picks got done" for k, (d, n) in sorted(by.items(), key=lambda t: -t[1][1])]
    downs = [r["entity"] for r in rows if r["outcome"].get("vote") == "down"]
    if downs:
        lines.append("- Voted 👎 (not for MFO): " + ", ".join(downs[-10:]))
    return "\n".join(lines)


def history(today: date, rows: list[dict] | None = None, path: Path = HISTORY) -> list[dict]:
    """Last 30 days of decisions, oldest first: the seed plus the Desk's own picks with outcomes."""
    try:
        seed = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        seed = []
    since = (today - timedelta(days=30)).isoformat()
    out = [h for h in seed if since <= h.get("date", "") < today.isoformat()]
    for r in rows or []:
        if since <= r["day"] < today.isoformat() and r["outcome"]["status"] != "not yet":
            o = r["outcome"]
            out.append({"date": r["day"], "entity": r["entity"], "kind": r.get("kind"),
                        "action": {"published": "desk pick, published", "updated": "desk pick, updated"}.get(
                            o["status"], "desk pick, not done") + (f", voted {o['vote']}" if o.get("vote") else ""),
                        "trigger": r.get("headline") or ""})
    out.sort(key=lambda h: h["date"])
    return out


# --- Weekly: new run-log decisions through Haiku -------------------------------------

def _new_log_entries(since: str, text: str) -> str:
    """Run-log rows and sections dated after `since` (YYYY-MM-DD)."""
    keep, on = [], False
    for line in text.splitlines():
        m = re.match(r"^(?:## |\| )(20\d\d-\d\d-\d\d)", line)
        if m:
            on = m.group(1) > since
        if on:
            keep.append(line[:600])
    return "\n".join(keep)[-60000:]


def update_history_from_run_log(desk, run_log: Path = RUN_LOG, path: Path = HISTORY) -> int:
    """Append decisions logged since the last pass. Read-only on the run log."""
    from pydantic import BaseModel

    from trend_radar.claude_client import call_structured

    class Decision(BaseModel):
        date: str
        entity: str
        kind: str
        action: str
        trigger: str
        todd_words: str | None = None

    class Decisions(BaseModel):
        decisions: list[Decision]

    try:
        state = json.loads(LEARN_STATE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        state = {}
    try:
        seed = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        seed = []
    since = state.get("run_log_until") or max((h.get("date", "") for h in seed), default="2026-11-27")
    try:
        text = _new_log_entries(since, run_log.read_text(encoding="utf-8"))
    except OSError:
        return 0
    if not text.strip():
        return 0
    system = ("You read an editor's publishing log for a men's fitness site and list each story-level decision: "
              "new_page, update, live_coverage, skip or rejected_by_editor. One per story, not per technical fix "
              "(images, links, alt text). kind: person, tv_show, event, record, health_news, evergreen, tool or other. "
              "trigger: what made it timely, under 12 words. todd_words: the editor's own short quote if the log has one.")
    from desk.judge import PREFILTER_MODEL

    res = call_structured(desk._client(), model=PREFILTER_MODEL, system=system, user_content=text,
                          output_format=Decisions, max_tokens=8000, usage=desk.usage[PREFILTER_MODEL], ledger=desk.ledger)
    new = [d.model_dump() for d in res.decisions if d.date > since]
    path.write_text(json.dumps(seed + new, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    state["run_log_until"] = max([since] + [d["date"] for d in new])
    state["run_log_checked"] = datetime.now().isoformat(timespec="seconds")
    LEARN_STATE.write_text(json.dumps(state, indent=1) + "\n", encoding="utf-8")
    return len(new)


def due_weekly(now: datetime | None = None) -> bool:
    try:
        last = json.loads(LEARN_STATE.read_text(encoding="utf-8")).get("run_log_checked")
    except (OSError, ValueError):
        last = None
    now = now or datetime.now()
    return not last or (now - datetime.fromisoformat(last)).days >= 7
