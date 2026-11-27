"""MFO Opportunity Desk (27 Nov 2026).

The old board matched items to MFO topics and sent whatever matched. The Desk
collects candidates from more places, merges them into stories, adds demand,
MFO coverage and freshness, then has one Claude editor pass judge them
against a written house profile. At most five picks a day, each a brief Todd
can paste straight into the writing session.

Modules:
  people      MFO's people pages -> Wikipedia/Wikidata (birth date, sport,
              nationality); daily page views for the people watcher
  calendar    dated hooks 0-3 days ahead: birthdays, TV dates, races
  competitors outlets that rank against MFO; their new posts
  coverage    does MFO already have a page, and does it answer the query?
  candidates  merge every source into one story per entity, then enrich
  judge       the Claude editor pass (Sonnet), spend-capped and logged
  output      digest messages, board JSON and reports/opportunities-latest.md
  learn       picks log, outcomes, weekly weights
  run         the daily entry point (python3 -m desk)
"""
