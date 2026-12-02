"""The editor pass: Haiku sorts, Sonnet judges.

1. prefilter(): Haiku reads one short line per story (up to 120) and keeps
   the ones that could be an MFO story, with the 2-4 searches a reader
   would type. Costs about a tenth of a cent.
2. After enrichment (demand, coverage, freshness), judge(): Sonnet reads the
   house rules, the last 30 days of the editor's picks and skips, and the
   kept stories. It scores each on fit, demand, timeliness, winnability and
   effort, picks at most five, and says "nothing worth writing today"
   when that's the truth.

Every call goes through the shared spend ledger (claude_spend.json) with a
daily cap: MFO_DESK_DAILY_CAP_USD, default US$1.
The prompts hold rules, not the stories the backtest checks for (a test
enforces this): the judge has to find them.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

DESK_DIR = Path(__file__).resolve().parent
HOUSE_RULES = DESK_DIR / "house_rules.md"
PREFILTER_MODEL = "claude-haiku-5-5"
JUDGE_MODEL = "claude-sonnet-5-5"
DEFAULT_CAP_USD = 1.0
MAX_KEEP = 30
PREFILTER_BATCH = 150
MAX_PICKS = 5


def daily_cap() -> float:
    return float(os.environ.get("MFO_DESK_DAILY_CAP_USD") or DEFAULT_CAP_USD)


# --- Schemas -----------------------------------------------------------------------

class Keep(BaseModel):
    id: str
    kind: str = Field(description="person, tv_show, event, record, health_news, evergreen or other")
    queries: list[str] = Field(description="2-4 searches an Australian reader would type, lower case, most likely first")
    why: str = Field(description="under 15 words")
    strength: int = Field(description="1-5: how likely this becomes a page today (5 = clear body story or event with news now)")


class Prefilter(BaseModel):
    keep: list[Keep] = Field(description="stories that could be an MFO story; leave the rest out")


class Scores(BaseModel):
    fit: int = Field(ge=1, le=5)
    demand: int = Field(ge=1, le=5)
    timeliness: int = Field(ge=1, le=5)
    winnability: int = Field(ge=1, le=5)
    effort: int = Field(ge=1, le=5)


class Pick(BaseModel):
    id: str = Field(description="the story id, e.g. S4")
    rank: int
    action: Literal["NEW PAGE", "UPDATE", "LIVE COVERAGE"]
    update_slug: str | None = Field(description="for UPDATE / LIVE COVERAGE: the MFO page path, e.g. /some-slug/")
    gap: str | None = Field(description="for UPDATE: what the page doesn't yet say, one line")
    headline: str = Field(description="headline idea, under 70 characters, plain English")
    why_now: str = Field(description="the trigger, one or two short sentences")
    angle: str = Field(description="the body, fitness or training angle, one sentence")
    target_queries: list[str] = Field(description="the searches this page should win, from the data given")
    facts_to_confirm: list[str] = Field(description="2-5 facts the writer must check before publishing")
    deadline: Literal["today", "within 48 hours", "before the event", "evergreen, any day"]
    confidence: Literal["high", "medium", "low"]
    would_change: str = Field(description="what would change the call, one line")
    scores: Scores
    reason: str = Field(description="one line: why this beats the rest")


class Rejected(BaseModel):
    id: str
    reason: str = Field(description="under 12 words")


class Verdict(BaseModel):
    nothing_today: bool = Field(description="true when no story is worth writing today")
    note: str = Field(description="one or two plain sentences for the editor about today")
    picks: list[Pick] = Field(description=f"at most {MAX_PICKS}, best first; empty if nothing_today")
    rejected: list[Rejected] = Field(description="the strongest-looking stories you turned down, up to 8")


# --- Prompts -----------------------------------------------------------------------

PREFILTER_SYSTEM = """You sort a morning feed for an Australian men's fitness news site.
Keep a story only if it could become a page on that site: a person with a body, training or physical-performance angle and something new happening; a fitness or competition TV show; a sporting event or race (especially in Australia); a record or a physical feat; health or nutrition news that men who train would care about; a dated hook for someone or something the site already covers.
Drop: transfers, trades, contracts, drafts, fixtures and results with no body angle; gossip; crime; politics; business; meme clips, pranks and comedy shorts; gaming and music; general entertainment with no training angle.
Strong pegs: a win, a knockout, a record, a death, a retirement, a casting or a release, a viral physical feat, a new season. An Australian angle and a story seen on several sources raise strength; a single wire headline lowers it.
When unsure, keep it: a later step checks demand and coverage. Keep at most 25 per batch; most of a batch should be dropped.
For each kept story give the searches a reader would type (name + age, workout, diet, height, record, next fight, release date, season N, cast, results, ...)."""

JUDGE_SYSTEM_HEAD = """You are the editor of Men's Fitness Online (Australia), picking what to publish today.
You get the house rules, the editor's own recent picks and skips, and today's candidate stories. Each candidate already carries search demand (OpenSEO monthly volume, AU and US, keyword difficulty), MFO's current coverage of each search, and freshness.
Pick at most five. Fewer is fine. If nothing clears the bar, set nothing_today: silence beats noise.
Use only facts in the data. Never invent numbers, dates or URLs. If a key fact is unknown, say so in facts_to_confirm and lower your confidence.
Coverage statuses: primary = an MFO page is built for that search; answered = the page text already answers it; mentioned = only mentioned in passing; gap = the page is about the subject but doesn't answer this; none = no MFO page.
A search already answered (primary or answered) is not a pick unless something new happened that the page doesn't say yet.
Some candidates carry "serp": a summary of Google's page one in Australia for their best search. weak = few Australian results and many social, forum or old pages, so MFO can win it.
A signal from "evergreen" means an MFO page already sits at #5-20 on Google for that search: an UPDATE can lift it onto page one. It has no news peg, so on a busy day news wins; on a quiet day one evergreen refresh is a good pick. Name what to add.
Don't repeat a story already sent in the last 3 days unless something new happened since; say what is new.
One news event, one pick: when two candidates come from the same report (say, an athlete pulling out of an event and that event's line-up), make one pick and put the second page in the gap or facts_to_confirm.
An UPDATE's gap must match the coverage data for the page you name. If that page's searches show primary or answered, say what is new since the page was written, not that the page lacks it.
Send an UPDATE only to a page whose subject is the story. A page on another topic that mentions the person is not a home for their news: make it a NEW PAGE or turn it down.
The note must describe the picks you actually made. Don't credit a pick with a hook (an Australian angle, a deadline) that it doesn't have.
Write in plain English: short sentences, no jargon.

"""


def house_rules() -> str:
    return HOUSE_RULES.read_text(encoding="utf-8")


def history_block(history: list[dict]) -> str:
    """The editor's last 30 days, one line each: what was done or turned down, and why."""
    lines = []
    for h in history[-80:]:
        words = f' ("{h["todd_words"][:80]}")' if h.get("todd_words") else ""
        lines.append(f"- {h['date']} {h['action']}: {h['entity']} ({h.get('kind', '')}; {h.get('trigger', '')[:60]}){words}")
    return "\n".join(lines) or "(none yet)"


def sent_block(sent: list[dict]) -> str:
    return "\n".join(f"- {x['day']} {x.get('action')}: {x.get('headline')} ({x.get('entity')})" for x in sent) or "(nothing)"


# --- Calls -------------------------------------------------------------------------

class Desk:
    """Holds the client, ledger and usage for one run."""

    def __init__(self, client=None, ledger=None):
        from trend_radar.claude_client import SpendLedger, UsageTotals

        self.client = client
        self.ledger = ledger or SpendLedger(daily_cap_usd=daily_cap())
        self.usage = {PREFILTER_MODEL: UsageTotals(model=PREFILTER_MODEL), JUDGE_MODEL: UsageTotals(model=JUDGE_MODEL)}

    def _client(self):
        if self.client is None:
            from trend_radar.claude_client import build_client

            self.client = build_client()
        return self.client

    def cost(self) -> float:
        return round(sum(u.cost_usd for u in self.usage.values()), 4)

    def prefilter(self, lines: list[dict]) -> Prefilter:
        from trend_radar.claude_client import ClaudeOutputError, call_structured

        keep: list[Keep] = []
        for i in range(0, len(lines), PREFILTER_BATCH):
            batch = lines[i:i + PREFILTER_BATCH]
            try:
                keep += self._prefilter(batch, call_structured).keep
            except ClaudeOutputError:
                try:
                    keep += self._prefilter(batch, call_structured).keep  # one retry
                except ClaudeOutputError:
                    continue  # a bad batch shouldn't lose the day
        return Prefilter(keep=keep)

    def _prefilter(self, lines: list[dict], call_structured) -> Prefilter:
        return call_structured(self._client(), model=PREFILTER_MODEL, system=PREFILTER_SYSTEM,
                               user_content=json.dumps({"stories": lines}, ensure_ascii=False),
                               output_format=Prefilter, max_tokens=16000, usage=self.usage[PREFILTER_MODEL],
                               ledger=self.ledger)

    def judge(self, candidates: list[dict], history: list[dict], today: str,
              recent_sent: list[dict] | None = None, lessons: str = "") -> Verdict:
        from trend_radar.claude_client import call_structured

        system = JUDGE_SYSTEM_HEAD + house_rules()
        user = (f"Today is {today} (Australian time).\n\n## The editor's recent picks and skips\n"
                f"{history_block(history)}\n\n## Already sent to the editor by this desk (last 3 days)\n"
                f"{sent_block(recent_sent or [])}\n\n"
                + (f"## How this desk's past picks turned out\n{lessons}\n\n" if lessons else "")
                + f"## Candidates\n{json.dumps(candidates, ensure_ascii=False)}")
        return call_structured(self._client(), model=JUDGE_MODEL, system=system, user_content=user,
                               output_format=Verdict, max_tokens=24000, usage=self.usage[JUDGE_MODEL],
                               ledger=self.ledger, effort=os.environ.get("MFO_DESK_EFFORT", "medium"))
