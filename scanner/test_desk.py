"""Opportunity Desk (no network, no paid calls). Fixtures replay real cases
from 20-27 Nov 2026."""

from __future__ import annotations

import json
import sys
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from desk import briefs, calendar, candidates, competitors, coverage, enrich, judge, learn, output, people, pipeline  # noqa: E402

SITE = "https://mensfitnessonline.com.au"
SULEK = {"url": f"{SITE}/sam-sulek-diet-workout/", "slug": "sam-sulek-diet-workout", "date": "2026-10-01T00:00",
         "title": "Sam Sulek diet and workout", "headings": ["His workout", "His diet"],
         "text": "Sam Sulek is an American bodybuilder and YouTuber from Ohio, born on 7 February 2002. He trains six days."}
WINNER = {"url": f"{SITE}/physical-asia-winner/", "slug": "physical-asia-winner", "date": "2026-10-20T00:00",
          "title": "Physical: Asia winner. Season 2?", "headings": ["Who won", "Season 2: what we know"],
          "text": "Team Korea won Physical: Asia. Netflix confirmed season 2 for 2027."}
WM2 = {"url": f"{SITE}/war-machine-2/", "slug": "war-machine-2", "date": "2026-11-21T16:00",
       "title": "War Machine 2: release date, cast and what we know", "headings": ["Release date", "Cast"],
       "text": "No release date has been announced."}
C2K = {"url": f"{SITE}/coast-to-kosci/", "slug": "coast-to-kosci", "date": "2026-11-16T12:00",
       "title": "Coast to Kosci 2026: course, runners and how to follow", "headings": [],
       "text": "Start: 5:30am AEDT, Friday 20 November, Boydtown Beach.\nCut-off 3:30am on Sunday 22 November.\nSources: race site, 16 November 2026."}
RITCHSON = {"name": "Alan Ritchson", "wiki_title": "Alan Ritchson", "qid": "Q1", "birth_date": "1982-11-28",
            "description": "American actor", "mfo_urls": [f"{SITE}/alan-ritchson-workout/"]}
PEOPLE = {"people": {"Alan Ritchson": RITCHSON}, "checked": {}}


class CoverageTests(unittest.TestCase):
    def test_27_nov_rising_searches_already_answered(self):
        for q, page in (("sam sulek age", SULEK), ("war machine 2 release date", WM2)):
            cov = coverage.coverage(q, [page])
            self.assertTrue(coverage.is_answered(cov), (q, cov))

    def test_season_section_is_not_enough(self):
        cov = coverage.coverage("physical asia season 2", [WINNER])
        self.assertEqual(cov["status"], "mentioned")
        self.assertFalse(coverage.is_answered(cov))

    def test_no_page(self):
        self.assertEqual(coverage.coverage("ezra frech", [SULEK])["status"], "none")

    def test_entity_words_keep_name_numbers(self):
        self.assertEqual(coverage.entity_words("physical 100 season 3"), ["physical", "100"])


class Dec3Tests(unittest.TestCase):
    """3 Dec 2026: four of five picks had no demand numbers, an Arnold Classic
    search was checked against /hadi-choopan/, and /wing-chun/ "answered" a
    35-minute workout it never mentions."""
    WING = {"url": f"{SITE}/wing-chun/", "slug": "wing-chun", "date": "2026-11-01T00:00",
            "title": "Wing Chun: Robert Downey Jr's kung fu, and does it work?", "headings": ["A 20-minute session"],
            "text": "Robert Downey Jr has trained Wing Chun since 2003, training three to five days a week."}
    ARNOLD = {"url": f"{SITE}/arnold-classic-2027/", "slug": "arnold-classic-2027", "date": "2026-11-30T00:00",
              "title": "Arnold Classic 2027: dates, line-up, prize and how to watch",
              "headings": ["Who is competing at the 2027 Arnold Classic?"], "text": "Nick Walker will be there."}
    CHOOPAN = {"url": f"{SITE}/hadi-choopan/", "slug": "hadi-choopan", "date": "2026-10-01T00:00",
               "title": "Hadi Choopan", "headings": [], "text": "Hadi Choopan, 39, won the 2024 Arnold."}

    def test_specific_detail_must_be_on_the_page(self):
        self.assertEqual(coverage.check("robert downey jr 35 minute workout", self.WING)["status"], "gap")
        self.assertEqual(coverage.check("robert downey jr workout routine", self.WING)["status"], "answered")

    def test_keyword_budget_reaches_every_story(self):
        stories = [{"entity": f"person {i}", "queries": [f"person {i} age", f"person {i} workout", f"person {i} diet"]}
                   for i in range(20)]
        first_round = enrich.keywords_for(stories)[:20]
        self.assertEqual(first_round, [f"person {i} age" for i in range(20)])

    def test_query_finds_its_own_page(self):
        story = {"id": "S1", "entity": "hadi choopan", "kind": "person", "queries": ["2027 arnold classic lineup"],
                 "items": [], "sources": ["news"]}
        c = enrich.enrich(story, pages=[self.ARNOLD, self.CHOOPAN], metrics={}, gsc_rows=[], today=date(2026, 12, 3))
        by = {q["query"]: q for q in c["searches"]}
        self.assertEqual(by["hadi choopan"]["mfo_page"], "/hadi-choopan/")
        self.assertEqual(by["2027 arnold classic lineup"]["mfo_page"], "/arnold-classic-2027/")

    def test_email_demand_leads_with_target_not_name(self):
        pick = {"entity": "ryan gosling", "person": {"name": "Ryan Gosling"},
                "target_queries": ["ryan gosling starfighter fitness", "ryan gosling workout", "ryan gosling"],
                "searches": [{"query": "ryan gosling", "au": 90500, "us": 1000000, "mfo": "primary"},
                             {"query": "ryan gosling starfighter fitness", "au": None, "us": None, "mfo": "gap"},
                             {"query": "ryan gosling workout", "au": 30, "us": 390, "mfo": "primary"}]}
        self.assertEqual(output.headline_demand(pick),
                         "ryan gosling workout: AU 30, US 390 · name search 'ryan gosling': AU 90.5k, US 1000k")
        self.assertTrue(output.demand_lines(pick)[-1].startswith('- "ryan gosling":'))
        no_data = {"entity": "israel adesanya", "target_queries": ["adesanya kopylov"],
                   "searches": [{"query": "israel adesanya", "au": 12100, "us": 110000, "mfo": "none"},
                                {"query": "adesanya kopylov", "au": None, "us": None, "mfo": "none"}]}
        self.assertTrue(output.headline_demand(no_data).startswith("adesanya kopylov: no search data yet · name search"))

    def test_brief_shows_report_window_in_aest(self):
        self.assertEqual(output.coverage_window({"first_seen": "2026-12-02T15:06", "latest": "2026-12-03T20:52"}),
                         "Reports from 3 Dec 01:06 AEST to 4 Dec 06:52 AEST")
        self.assertEqual(output.coverage_window({"first_seen": "2026-12-03T00:11", "latest": "2026-12-03T00:11"}),
                         "Reported: 3 Dec 10:11 AEST")
        self.assertEqual(output.coverage_window({}), "")

    def test_email_title_and_turned_down_names(self):
        pick = {"action": "UPDATE", "update_slug": "/x/", "gap": "a long gap line " * 6, "headline": "Short headline",
                "why_now": "Now.", "deadline": "today", "confidence": "low", "searches": [], "would_change": "-",
                "angle": "-", "reason": "-"}
        r = {"day": "2026-12-03", "note": "", "picks": [pick], "rejected": [{"id": "S2", "reason": "off brief"}],
             "candidates": [{"id": "S2", "entity": "michael caine"}]}
        self.assertEqual(output.digest_messages(r)[1]["title"], "1. Short headline")
        md = output.markdown(r)
        self.assertIn("- Michael Caine: off brief", md)
        self.assertNotIn("Their own channels", md)


class CalendarTests(unittest.TestCase):
    def test_race_flagged_ahead_and_sources_line_ignored(self):
        hooks = calendar.hooks([C2K], {"people": {}}, date(2026, 11, 18))
        self.assertEqual([(h["kind"], h["start"]) for h in hooks], [("race", "2026-11-20")])
        self.assertEqual(hooks[0]["when"], "in 2 days")

    def test_birthday_one_to_three_days_ahead(self):
        self.assertEqual(calendar.hooks([], PEOPLE, date(2026, 11, 24)), [])
        h = calendar.hooks([], PEOPLE, date(2026, 11, 26))
        self.assertEqual(h[0]["snippet"], "Alan Ritchson turns 44 on 28 November")


class PeopleTests(unittest.TestCase):
    def test_name_candidates_from_slug_and_title(self):
        c = people.name_candidates({"slug": "alan-ritchson-workout", "title": "Alan Ritchson workout and diet"})
        self.assertIn("Alan Ritchson", c)
        self.assertEqual(people.name_candidates({"slug": "how-strong-is-a-gorilla", "title": "How strong is a gorilla?"}), [])

    def test_spike_against_median(self):
        day = date(2026, 11, 25)
        views = {(day - timedelta(days=n)).strftime("%Y%m%d"): 3000 for n in range(1, 15)}
        views[day.strftime("%Y%m%d")] = 260000
        self.assertEqual(people.spike(views, day)["ratio"], 86.7)
        views[day.strftime("%Y%m%d")] = 5000
        self.assertIsNone(people.spike(views, day))

    def test_age_on(self):
        self.assertEqual(people.age_on("1982-11-28", date(2026, 11, 27)), 43)
        self.assertEqual(people.age_on("1982-11-28", date(2026, 11, 28)), 44)


class CompetitorTests(unittest.TestCase):
    RSS = ("<rss><channel><item><title>Tai Tuivasa set for UFC return - Sherdog</title><link>https://x/1</link>"
           "<pubDate>Mon, 23 Nov 2026 09:00:00 GMT</pubDate></item>"
           "<item><title>Old story - Fox Sports</title><link>https://x/2</link><pubDate>Sat, 06 Sep 2025 09:00:00 GMT</pubDate></item>"
           "</channel></rss>")

    def test_query_is_date_bounded(self):
        q = competitors.query({"site": "sherdog.com", "terms": "all"}, [], date(2026, 11, 24))
        self.assertEqual(q, "site:sherdog.com after:2026-11-22 before:2026-11-25")

    def test_old_and_future_items_dropped(self):
        cfg = {"body_terms": [], "outlets": [{"name": "Sherdog", "site": "sherdog.com", "terms": "all"}]}
        got = competitors.fetch(date(2026, 11, 24), cfg, get=lambda url: self.RSS,
                                cutoff=datetime(2026, 11, 23, 20, 5, tzinfo=timezone.utc))
        self.assertEqual([i["term"] for i in got], ["Tai Tuivasa set for UFC return"])
        none = competitors.fetch(date(2026, 11, 24), cfg, get=lambda url: self.RSS,
                                 cutoff=datetime(2026, 11, 23, 8, 0, tzinfo=timezone.utc))
        self.assertEqual(none, [])

    def test_keeps_newest_25_not_googles_first_25(self):
        old = "".join(f"<item><title>Old {n} - Sherdog</title><link>https://x/o{n}</link>"
                      f"<pubDate>Sun, 22 Nov 2026 0{n % 10}:00:00 GMT</pubDate></item>" for n in range(30))
        new = ("<item><title>Fresh one - Sherdog</title><link>https://x/n</link>"
               "<pubDate>Mon, 23 Nov 2026 19:00:00 GMT</pubDate></item>")
        cfg = {"body_terms": [], "outlets": [{"name": "Sherdog", "site": "sherdog.com", "terms": "all"}]}
        got = competitors.fetch(date(2026, 11, 24), cfg, get=lambda url: f"<rss><channel>{old}{new}</channel></rss>",
                                cutoff=datetime(2026, 11, 23, 20, 5, tzinfo=timezone.utc))
        self.assertEqual(len(got), 25)
        self.assertEqual(got[0]["term"], "Fresh one")

    def test_news_for_keeps_outlet(self):
        got = competitors.news_for("Tai Tuivasa", date(2026, 11, 24), get=lambda url: self.RSS)
        self.assertEqual(got[0]["outlet"], "Sherdog")
        self.assertEqual(got[0]["source"], "news_search")


class ClusterTests(unittest.TestCase):
    def test_wire_copies_merge_and_people_resolve(self):
        items = [{"source": "news", "term": t} for t in (
            "As GLP-1 use grows, many rethink Thanksgiving dinner", "Doctors Advise GLP-1 Users to Manage Meals",
            "Breast density changes with GLP-1 weight loss")]
        items += [{"source": "calendar", "term": "Alan Ritchson", "person": RITCHSON},
                  {"source": "news", "term": "Alan Ritchson says War Machine 2 shoot starts"}]
        stories = candidates.cluster(items, candidates.Resolver([], PEOPLE))
        by = {s["entity"]: s for s in stories}
        self.assertEqual(len(by["glp-1 drugs"]["items"]), 3)
        self.assertEqual(by["alan ritchson"]["sources"], ["calendar", "news"])


class FakeDesk:
    """Stands in for judge.Desk: no network, no spend."""

    def __init__(self, keep_ids=None):
        from trend_radar.claude_client import UsageTotals

        self.keep_ids = keep_ids
        self.usage = {judge.PREFILTER_MODEL: UsageTotals(model=judge.PREFILTER_MODEL)}
        self.seen = None

    def cost(self):
        return 0.0

    def prefilter(self, lines):
        return judge.Prefilter(keep=[judge.Keep(id=l["id"], kind="person", queries=[l["entity"] + " workout"], why="body story", strength=4)
                                     for l in lines if l["kind"] == "person"])

    def judge(self, cands, history, today, recent_sent=None, lessons=""):
        self.seen = cands
        c = cands[0]
        return judge.Verdict(nothing_today=False, note="One pick.", rejected=[], picks=[judge.Pick(
            id=c["id"], rank=1, action="UPDATE", update_slug="/alan-ritchson-workout/", gap="no birthday line",
            headline="Alan Ritchson turns 44", why_now="Birthday tomorrow.", angle="Training at 44.",
            target_queries=["alan ritchson age"], facts_to_confirm=["birth date"], deadline="today",
            confidence="medium", would_change="none", reason="dated hook",
            scores=judge.Scores(fit=5, demand=4, timeliness=5, winnability=4, effort=5))])


class PipelineTests(unittest.TestCase):
    def test_run_end_to_end_offline(self):
        import os

        os.environ["MFO_DESK_OFFLINE"] = "1"
        page = {"url": f"{SITE}/alan-ritchson-workout/", "slug": "alan-ritchson-workout", "date": "2026-11-23T10:00",
                "title": "Alan Ritchson workout and diet", "headings": [], "text": "He turns 44 on Saturday."}
        fake = FakeDesk()
        inp = pipeline.Inputs(run_at=datetime(2026, 11, 26, 20, 5, tzinfo=timezone.utc), pages=[page],
                              people_cache=PEOPLE, history=[], news_lookup=lambda *a: [])
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            inp.db_path = Path(tmp) / "none.db"
            out = pipeline.run(inp, fake)
        self.assertEqual(out["day"], "2026-11-27")
        self.assertEqual(len(out["picks"]), 1)
        pick = out["picks"][0]
        self.assertEqual(pick["entity"], "alan ritchson")
        self.assertEqual([(q["query"], q["mfo"]) for q in fake.seen[0]["searches"]],
                         [("alan ritchson", "primary"), ("alan ritchson workout", "primary")])
        md = output.markdown(out)
        self.assertIn("UPDATE /alan-ritchson-workout/: no birthday line", md)
        self.assertIn("The person: Alan Ritchson, age 43", md)


class AfternoonDeskTests(unittest.TestCase):
    """Afternoon Desk trial, 4-11 Dec 2026."""

    def test_afternoon_drops_stories_with_nothing_new(self):
        import os
        import tempfile

        os.environ["MFO_DESK_OFFLINE"] = "1"
        page = {"url": f"{SITE}/alan-ritchson-workout/", "slug": "alan-ritchson-workout", "date": "2026-11-23T10:00",
                "title": "Alan Ritchson workout and diet", "headings": [], "text": "He turns 44 on Saturday."}
        inp = pipeline.Inputs(run_at=datetime(2026, 11, 27, 6, 5, tzinfo=timezone.utc), pages=[page],
                              people_cache=PEOPLE, history=[], news_lookup=lambda *a: [],
                              fresh_since="2026-11-26T21:05:00Z")
        with tempfile.TemporaryDirectory() as tmp:
            inp.db_path = Path(tmp) / "none.db"
            out = pipeline.run(inp, FakeDesk())
        self.assertEqual(out["picks"], [])
        self.assertGreater(out["log"]["kept"], 0)
        self.assertEqual(out["log"]["dropped_not_fresh"], out["log"]["kept"])

    def test_afternoon_written_apart_with_ranks_from_11(self):
        import tempfile
        from unittest import mock

        pick = {"action": "NEW PAGE", "update_slug": None, "gap": "", "headline": "H", "why_now": "x", "deadline": "today",
                "confidence": "low", "searches": [], "would_change": "-", "angle": "-", "reason": "-", "rank": 1,
                "entity": "kopylov", "sources": []}
        r = {"day": "2026-12-04", "slot": "afternoon", "note": "", "picks": [pick], "rejected": [], "candidates": []}
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            with mock.patch.multiple(output, REPORTS=t, MD=t / "m.md", JSON=t / "m.json",
                                     AFTERNOON_MD=t / "a.md", AFTERNOON_JSON=t / "a.json"):
                md, js = output.write(r)
                self.assertEqual(js.name, "a.json")
                self.assertFalse((t / "m.json").exists())
                saved = output.load_latest(afternoon=True)
        self.assertEqual(saved["picks"][0]["rank"], 11)
        self.assertEqual(output.digest_messages(saved)[0]["title"], "🗞 Afternoon Desk: 1 pick since this morning")

        import digest
        with mock.patch.object(digest, "vote_actions", side_effect=lambda sid, rank, name=None: [(sid, rank)]):
            msgs = digest.afternoon_messages(saved, datetime(2026, 12, 4, 16, 20))
            self.assertEqual(msgs[1]["actions"], [(820261204, 11)])
            self.assertEqual(digest.afternoon_messages({**saved, "slot": None}, datetime(2026, 12, 4, 16, 20)), [])

    def test_trial_switches_itself_off(self):
        import os
        from unittest import mock

        import run_cycle

        with mock.patch.dict(os.environ, {"MFO_DESK": "1"}):
            self.assertTrue(run_cycle.afternoon_desk_due(datetime(2026, 12, 11, 16, 5)))
            self.assertFalse(run_cycle.afternoon_desk_due(datetime(2026, 12, 12, 16, 5)))
            self.assertFalse(run_cycle.afternoon_desk_due(datetime(2026, 12, 5, 7, 5)))
        with mock.patch.dict(os.environ, {"MFO_DESK": ""}):
            self.assertFalse(run_cycle.afternoon_desk_due(datetime(2026, 12, 5, 16, 5)))


class OutputTests(unittest.TestCase):
    def test_nothing_today(self):
        r = {"day": "2026-11-27", "note": "Quiet day.", "nothing_today": True, "picks": []}
        self.assertIn("Nothing worth writing today.", output.markdown(r))
        self.assertEqual(output.digest_messages(r)[0]["title"], "🗞 Opportunity Desk: nothing worth writing today")

    def test_scan_id(self):
        self.assertEqual(output.scan_id("2026-11-27"), 820261127)


class LearnTests(unittest.TestCase):
    def test_outcome_published_and_not_done(self):
        pick = {"day": "2026-11-25", "entity": "ezra frech", "rank": 1, "scan_id": 820261125, "slug": None}
        page = {"url": f"{SITE}/ezra-frech/", "slug": "ezra-frech", "title": "Ezra Frech", "date": "2026-11-27T09:00"}
        self.assertEqual(learn.outcome(pick, [page], {})["status"], "published")
        old = {**pick, "day": "2026-11-01"}
        self.assertEqual(learn.outcome(old, [], {(820261125, 1): "down"})["status"], "not done")

    def test_lessons_line(self):
        rows = [{"kind": "person", "action": "NEW PAGE", "entity": "a", "outcome": {"status": "published"}},
                {"kind": "person", "action": "NEW PAGE", "entity": "b", "outcome": {"status": "not done", "vote": "down"}}]
        text = learn.lessons(rows)
        self.assertIn("person / NEW PAGE: 1 of 2 picks got done", text)
        self.assertIn("Voted 👎 (not for MFO): b", text)


class NoTargetsInPromptsTests(unittest.TestCase):
    """The backtest checks the Desk finds these. They must not be in what it's told."""

    def test_prompts_name_no_backtest_story(self):
        labels = json.loads((Path(judge.__file__).parent / "backtest_labels.json").read_text(encoding="utf-8"))
        text = (judge.PREFILTER_SYSTEM + judge.JUDGE_SYSTEM_HEAD + judge.house_rules()).lower()
        for p in labels["positives"]:
            for alias in p["aliases"]:
                if len(alias) >= 5 and alias not in ("wrestling", "creatine", "backyard", "spirits", "special forces"):
                    self.assertNotIn(alias.lower(), text, f"{alias!r} ({p['entity']}) is in a Desk prompt")


class BacktestScoreTests(unittest.TestCase):
    def test_scoring(self):
        from desk import backtest

        labels = {"positives": [{"entity": "Ezra Frech", "aliases": ["frech"], "from": "2026-11-25", "to": "2026-11-27",
                                 "decided": "2026-11-27", "action": "NEW PAGE"}],
                  "negatives": [{"entity": "Tom Tate", "aliases": ["tom tate"]}]}
        days = {"2026-11-26": [{"entity": "ezra frech", "headline": "Ezra Frech", "action": "NEW PAGE"}],
                "2026-11-27": [{"entity": "tom tate", "headline": "Tom Tate land deal"},
                               {"entity": "x", "headline": "Something else"}]}
        r = backtest.score(days, labels)
        self.assertEqual((r["caught"], r["good"], r["noise"], r["unlabelled"]), (1, 1, 1, 1))
        self.assertEqual(r["recall"], 1.0)


class EvergreenFeedTests(unittest.TestCase):
    def test_stored_refreshes_become_candidates(self):
        import sqlite3
        import tempfile

        import evergreen

        run_at = datetime(2026, 11, 29, 21, 5, tzinfo=timezone.utc)  # 07:05 AEST 30 Nov
        idea = {"kind": "refresh", "key": "k", "url": "https://mensfitnessonline.com.au/elisa-fuliano/",
                "title": "Elisa Fuliano", "queries": [{"query": "elisa fuliano", "position": 9.6, "impressions": 1300}]}
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "t.db"
            conn = sqlite3.connect(db)
            evergreen.ensure_tables(conn)
            conn.execute("INSERT INTO evergreen_ideas (scan_id, rank, kind, idea_key, created_at, idea_json) VALUES (?,?,?,?,?,?)",
                         (evergreen.free_scan(date(2026, 11, 30))["_scan_id"], 101, "refresh", "k", "x", json.dumps(idea)))
            conn.commit()
            conn.close()
            items = candidates.evergreen_items(run_at, db)
        self.assertEqual(len(items), 1)
        self.assertEqual((items[0]["source"], items[0]["term"]), ("evergreen", "elisa fuliano"))
        self.assertIn("#9.6", items[0]["traffic"])


class DigestDeskDayTests(unittest.TestCase):
    NOW = datetime(2026, 11, 30, 7, 9)

    def _build(self, desk):
        import digest

        trending = {"rows": []}
        evergreen_ideas = [{"kind": "refresh", "url": "https://mensfitnessonline.com.au/elisa-fuliano/", "title": "Elisa",
                            "queries": [{"query": "elisa fuliano", "position": 9.6, "impressions": 1300}], "rank": 101},
                           {"kind": "refresh", "url": "https://mensfitnessonline.com.au/tom-holland-height/", "title": "Holland",
                            "queries": [{"query": "tom holland height", "position": 8, "impressions": 900}], "rank": 102}]
        return digest.build_messages({"_free": True, "_scan_id": 920261130, "candidates": []}, {}, None, now=self.NOW,
                                     evergreen=evergreen_ideas, sent=[], trending=trending, demand=None, desk=desk)

    def test_desk_day_is_picks_plus_one_short_list(self):
        desk = {"day": "2026-11-30", "scan_id": 820261130, "nothing_today": False, "note": "Quiet day.",
                "picks": [{"rank": 1, "action": "UPDATE", "update_slug": "/tom-holland-height/", "entity": "tom holland",
                           "headline": "Tom Holland's workout", "why_now": "x", "confidence": "medium",
                           "deadline": "today", "sources": [], "searches": []}]}
        msgs = self._build(desk)
        titles = [m["title"] for m in msgs]
        self.assertFalse(any(t.startswith("🌲 Evergreen") for t in titles))
        near = [m for m in msgs if m["title"].startswith("🌲 Pages close")]
        self.assertEqual(len(near), 1)
        self.assertIn("/elisa-fuliano/", near[0]["message"])
        self.assertNotIn("/tom-holland-height/", near[0]["message"])  # the Desk already picked it

    def test_dropping_page_not_listed_again_as_near_page_one(self):
        import digest

        home = "https://mensfitnessonline.com.au/"
        evergreen_ideas = [{"kind": "refresh", "url": home, "title": "Home", "rank": 100,
                            "queries": [{"query": "mens fitness", "position": 11.7, "impressions": 173}]},
                           {"kind": "refresh", "url": home + "elisa-fuliano/", "title": "Elisa", "rank": 101,
                            "queries": [{"query": "elisa fuliano", "position": 9.6, "impressions": 1300}]}]
        demand = {"drops": [{"query": "mens fitness", "page": home, "position_before": 9.0, "position_now": 13.5,
                             "impr_per_day_before": 11.4, "impr_per_day_now": 8.7}]}
        desk = {"day": "2026-11-30", "note": "", "picks": [{"rank": 1, "action": "NEW PAGE", "update_slug": None,
                "entity": "x", "headline": "X", "why_now": "x", "confidence": "low", "deadline": "today",
                "sources": [], "searches": []}]}
        msgs = digest.build_messages({"_free": True, "_scan_id": 920261130, "candidates": []}, {}, None, now=self.NOW,
                                     evergreen=evergreen_ideas, sent=[], trending={"rows": []}, demand=demand, desk=desk)
        drop = next(m for m in msgs if m["title"].startswith("⚠️ Dropping"))
        self.assertIn("refresh the homepage", drop["message"])
        self.assertNotIn("write a dedicated page", drop["message"])
        near = next(m for m in msgs if m["title"].startswith("🌲 Pages close"))
        self.assertNotIn("mens fitness", near["message"])
        self.assertIn("/elisa-fuliano/", near["message"])

    def test_warning_when_switched_on_but_no_picks(self):
        import os
        from unittest import mock

        with mock.patch.dict(os.environ, {"MFO_DESK": "1"}):
            msgs = self._build({"day": "2026-11-29", "picks": []})
        self.assertTrue(msgs[0]["title"].startswith("⚠️ The Opportunity Desk didn't run"))
        with mock.patch.dict(os.environ, {"MFO_DESK": ""}):
            msgs = self._build(None)
        self.assertFalse(any("didn't run" in m["title"] for m in msgs))


if __name__ == "__main__":
    unittest.main()
