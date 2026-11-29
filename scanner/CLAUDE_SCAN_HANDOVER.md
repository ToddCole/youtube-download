# Handover: MFO Editorial Desk scanner

Last updated 30 Nov 2026. Branch: `feature/opportunity-desk` (from `feature/mfo-trend-radar-claude`).

## New 27 Nov: the Opportunity Desk (`desk/`)

The board matched items to MFO topics and sent whatever matched. On 27 Nov it sent 23 items and 1 was worth writing.
The Desk judges instead. Every morning it gives up to five picks, each a brief ready to paste into the writing session, or "nothing worth writing today".

**Status: ON from 30 Nov 2026** (`MFO_DESK=1` set; first automatic run 1 Dec 07:05). Check the 1 Dec email leads with Desk picks.

30 Nov changes:
- Evergreen refreshes (MFO pages at #5-20 on Google, stored by `seo_free` before the Desk runs) are now Desk candidates (`candidates.evergreen_items`, on the turf list).
- On Desk days the email is: Desk picks, page drops, one "Pages close to page one" list (evergreen + rising, minus pages the Desk picked), fit food, Everywhere in Australia. Top-by-demand and trending topic matches are left out (`digest.build_messages`).
- If `MFO_DESK=1` but there are no picks dated today, the email opens with a warning (the switch sat in the wrong `.env` on 29-30 Nov and nothing flagged it).
- Set `MFO_DESK=1` in `apps/youtube-download/.env` (one level above scanner/, not scanner/.env) and the 07:05 cycle runs `python3 -m desk` before the digest.
- Cap: `MFO_DESK_DAILY_CAP_USD` (default US$1). It has its own variable because `MFO_CLAUDE_DAILY_CAP_USD` is still 8 in `.env` for the old paid scan.
- Spend goes to the shared ledger `claude_spend.json`.
- Run by hand: `python3 -m desk --dry-run` (prints the briefs, writes nothing).

How a run works (`desk/pipeline.py`):
1. **Gather** the 24–36 hours before the run:
   - trending snapshots (Google Trends AU, Wikipedia AU, Netflix, Reddit, YouTube, most-covered news);
   - every stored headline from the beats, RSS and research feeds (`raw_signals`);
   - GSC rising searches;
   - the **calendar** (`calendar.py`): birthdays of people MFO covers (Wikidata), dates stated on MFO's own pages (race days, releases, ballots) and `desk_calendar.json`, flagged 0–3 days ahead;
   - the **people watcher** (`people.py`): Wikipedia views for the ~70 people with MFO pages, where a spike is 3x the 14-day median and at least 3,000 views;
   - **competitor first-movers** (`competitors.py`): 12 outlets found with OpenSEO SERP competitors, read via date-bounded Google News search (free and replayable). The list is in `desk_competitors.json`.
2. **Cluster** into one story per entity (`candidates.py`): people MFO covers, then MFO page subjects, Wikipedia titles, names in headlines and health topics. The six GLP-1 wire copies become one story.
3. **Haiku sort** in batches of 150 (`judge.py`): keeps possible MFO stories, with the searches a reader would type. Stories on MFO's own turf (Wikipedia people, calendar, GSC, Netflix) go through even if Haiku drops them.
4. **Find the news** for a spike with no headline (Google News, date-bounded).
5. **Enrich** (`enrich.py`):
   - AU and US volume and KD (OpenSEO, 40 keywords a day, 7-day cache, shared credit cap);
   - MFO coverage per search (`coverage.py`): primary, answered, mentioned, gap or none. An event ("season 2") counts only in the slug, or on a page built for that entity alone;
   - GSC position;
   - live runs only: a page-one SERP summary for the top 5 (`serp.py`, about 30 credits).
6. **Sonnet judge** with the house rules (`desk/house_rules.md`, no story names), the editor's last 30 days of picks and skips, what the Desk sent in the last 3 days, and how its past picks turned out.
7. **Briefs** (`briefs.py`, `output.py`). Each brief has the action, gap, why now, demand, the person (age, nickname), facts to confirm, sources, their own Instagram/YouTube/TikTok/X from Wikidata, image options, internal links, deadline and confidence.
   - Written to `reports/opportunities-latest.md` (paste this), `reports/opportunities-latest.json` (the board's "🗞 Opportunity Desk" panel with Copy brief and 👍/👎), and the digest, first, with the full briefs in the email.
   - When the Desk ran, the digest drops the "fits a topic" trending items. "Everywhere in Australia" stays as one small message, and its board panel starts collapsed.

Learning (`learn.py`):
- Every pick goes to `desk_state/picks.jsonl`.
- Outcomes come from the site cache (new or updated page on the entity), votes (scan id `8YYYYMMDD`) and GSC clicks at 7 and 28 days.
- Once a week, Haiku reads new run-log entries (read-only) into `desk_state/history.json`, seeded with 241 decisions from 27 Oct to 27 Nov.

Also fixed: the MFO index refresh only ran before paid scans, so it was stale from 14 Nov. It now refreshes at the daily slot.

Instagram and TikTok virality: no free source that keeps to their terms works for other people's accounts.
- Instagram's Graph API "Business Discovery" can read public follower and post counts of business or creator accounts. It needs an MFO Instagram professional account and a Meta app token. Not built; worth it if Todd wants it.
- TikTok's Research API is for academics only.
- Scraping is out.
- Wikidata gives the accounts themselves, and the briefs use that.

### Backtest

Replay of 14 mornings (14–27 Nov), each seeing only what existed at 07:05 that day. Results are scored against the run log and against what the old digest actually sent (`sent_items`).

| | Desk | Old board |
|---|---|---|
| Timely stories Todd ran that it flagged in time (47) | 18 (38%) | 12 (26%) |
| Picks matching a story Todd ran | 31 of 60 (52%) | 16 of 94 (17%) |
| Picks that are known noise or skips | 3 (5%) | 21 (22%) |
| Plus a blind grade of unlabelled picks: worth doing | 45 of 60 (75%) | 41 of 94 (44%) |
| Bad (noise plus graded "no") | 3 (5%) | 41 (44%) |
| Cost per day | US$0.114 (live run US$0.117) | free |

- **Named wins it caught:**
  - Ezra Frech (27 Nov, NEW PAGE);
  - Physical: Asia season 2 as a NEW PAGE on 20 Nov (high confidence);
  - Coast to Kosci and UTK ahead of race day;
  - the Ritchson birthday from 25 Nov;
  - ESSA GP guidance as an UPDATE to the GLP-1 page on 26 Nov ("new GP tools"; the labels missed it, checked by hand);
  - Pattinson as Bond on 17 Nov (MFO ran it on the 23rd);
  - Jon Henricks, Josh Hokit and Navajo Stirling.
- **Named win missed:** War Machine 2. It came through an actor's PR email and was in no feed.
- **27 Nov noise:** none of it was picked. That covers Tom Tate's land deal, footy transfers, gym Shorts, the GLP-1 wire copies and the already-answered rising searches.
- **Of the 29 misses:**
  - 16 never reached the judge: no feed carried them (casting and trailer news, Tuivasa's reported UFC return, small health studies).
  - 13 were seen and passed over for stronger stories that day.
  - Next gains: entertainment and trade press feeds (Deadline, Variety) for casting and trailer news, and an AU sport feed for fighters.
- **Known leaks** (kept small): OpenSEO volumes are today's, and page text is today's. The blind grader saw only the house profile and the run-log notes, not which tool made which pick.

Files: `desk/backtest.py`, labels `desk/backtest_labels.json` (47 timely stories and 36 noise items, from the run log). Results: `desk_state/backtest_result.json`.
Rerun: `python3 -m desk.backtest --start 2026-11-14 --end 2026-11-27 [--force]`

## Before 27 Nov

**Status: paid Claude scans OFF since 14 Nov 2026** (`MFO_CLAUDE_SCAN=0`
in `.env`; set it to `1` to resume). The value trial ended after two days:
$3.50 spent for one possible update and no new stories, while every clear
win came from free Google data. The desk now runs on free sources only:

- **Every cycle:** `trending.py` checks Google Trends AU (RSS), Wikipedia
  AU page-view spikes, the Netflix AU Top 10, Reddit (r/popular AU + fitness
  and footy subs, by upvotes/hour), YouTube (AU most-popular charts; MFO-topic
  searches at 07:00 and 16:00 only, ~1,700 of 10,000 daily units) and the
  most-covered news from the collected feeds. Board tabs: *For MFO* (items
  matching an MFO page/topic) and *Everywhere in Australia* (unfiltered, with
  subjects on 2+ platforms first). Board and digest pool the last 24h; the
  digest adds one "🌏 Big in Australia today" message.
- Reddit needs `REDDIT_CLIENT_ID` / `REDDIT_CLIENT_SECRET` (free "script"
  app at reddit.com/prefs/apps); YouTube needs `YOUTUBE_API_KEY` (YouTube Data
  API v3). Without them those sources are skipped, not failed.
- **07:05 cycle:** `seo_opportunity.py --free` (rising searches + Google
  refreshes) and `digest.py --free`. Free days use stand-in scan ids
  `9YYYYMMDD` (`evergreen.free_scan()`), so votes still work.
- The "Scan now" button on the desk still runs a **paid** scan.

The trial history below is kept for reference.

## Changed 26 Nov: demand layer (`demand.py`)

The free scan carried no search volume (scoring ran only on paid picks), so
on 20 Nov "Physical: Asia season 2" (12,100/mo AU for "physical asia") was
treated as a small update and the winner page fell from #2 to #11-15.
`seo_opportunity.py --free` now also runs `demand.compute()`:
- AU + US volume and KD (OpenSEO, 7-day cache, max 40 keywords/day, daily
  credit cap) for MFO-fit trending items, news on entities MFO ranks for
  (GSC), and rising searches; ranked by potential clicks.
- News on a ranking entity whose event ("season 2", "release date") isn't in
  the page's slug -> "NEW PAGE within 24h".
- GSC drops: position down 4+ places, last 3 days vs prior 7.
The digest now opens with "🎯 Top by search demand" and "⚠️ Dropping in
Google". Tests: `test_demand.py` replays 20 Nov.

## Where it stands

239 tests pass (27 Nov): from `scanner/`, run `python3 -m pytest -q`.

Pipeline: learn -> collect -> Claude scan -> SEO -> digest (phone via ntfy
and email). launchd runs `com.mfo.editorial-cycle` every 3 hours at :05.
The paid Claude scan runs **once a day at 07:05** (`CLAUDE_HOURS`). Daily cap:
`MFO_CLAUDE_DAILY_CAP_USD` in `.env`.

What each scan produces:
- **News picks**: discovery, expansion, web research and the editorial pass.
- **Fit food**: a pass on the editor's brief (`fit_food_brief.md`, settings in
  `fit_food.json`) with its own 15 food, supplement and nutrition-research
  sources. Once a day. The web-only comparison search is off (`compare`).
- **Evergreen**: at least 2 refreshes of MFO pages ranking 5–20 in Google
  (free GSC data), plus new angles on quiet days. Translated pages are skipped.
- **Rising in Google**: up to 3 pages with new search impressions this week.

The Today board at localhost:8090 shows all four.

## Changed 13 Nov (check these during the trial)

- **Repeat filter** (`trend_radar/sent_log.py`): everything the digest sends
  is logged. For 7 days the same story is left out of the digest, and both
  scans see the list so a story only returns with a real new development.
- **Web fetch**: research can open up to 6 pages per pass
  (`MFO_WEB_FETCH_MAX`, `max_fetches` in `fit_food.json`). It works on news
  sites. TGA and Nature block it, so regulator notices and papers still show
  "not opened". A pick is only marked opened if a fetch succeeded.
- **MFO index**: the site retired 236 posts on 12 Nov (now 482). The index
  refresh refuses a drop of more than 10%; the new count was accepted by hand.
  If it trips again after a deliberate cleanup, re-run the refresh with
  `MFO_INDEX_MIN_KEEP_RATIO = 0` (see `scanner.py`).

Expected cost: about US$1.30–1.60 a day.

## Review on 20 Nov

Compare `sent_items` and `claude_scans` in `trend_radar.db` with what MFO
published (`mfo_index.json`) and the 👍/👎 votes (`pick_feedback`). Count
the days with at least one publishable story, then make the keep-or-kill call.

## On the other Mac

- `git pull`
- `python3 -m pip install -U yt-dlp` (2026.10.26 fixed the YouTube 403s)
- `scanner/open_stories.json` is gitignored and rebuilt before each Claude scan.
- `.env` needs the email settings (`MFO_EMAIL_TO`, `SMTP_PASSWORD`) for the
  email digest.

## Rules

- This repo is public. Keep keys and incident details out of it.
- Check the API key only with:
  `[ -n "$ANTHROPIC_API_KEY" ] && echo "SET (length: ${#ANTHROPIC_API_KEY})" || echo "NOT SET"`
  Never dump the environment.
- Prompts stay free of specific people and stories (a test enforces this).
  Standing topics belong in `scanner/beats.json`.
- Start the Desk with a full PATH, or ffmpeg won't be found.
- Push only when asked.
