"""Trending now (Google Trends / Wikipedia / Netflix) and the free daily
digest. No network: every source is fed from fixtures."""

from __future__ import annotations

import json
import os
import sqlite3
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import digest  # noqa: E402
import evergreen  # noqa: E402
import run_cycle  # noqa: E402
import trending  # noqa: E402

PAGES = [
    {"url": "https://mensfitnessonline.com.au/abdul-el-sayed-workout/", "slug": "abdul-el-sayed-workout",
     "title": "Abdul El-Sayed's workout: the senator who benches 315 lb"},
    {"url": "https://mensfitnessonline.com.au/battle-ropes/", "slug": "battle-ropes",
     "title": "Battle ropes: a full-body workout"},
    {"url": "https://mensfitnessonline.com.au/physical-100-usa/", "slug": "physical-100-usa",
     "title": "Physical 100: USA: release date and cast"},
]

TRENDS_XML = b"""<?xml version="1.0" encoding="UTF-8"?>
<rss xmlns:ht="https://trends.google.com/trending/rss" version="2.0"><channel>
<item><title>magic vs bucks</title><ht:approx_traffic>200+</ht:approx_traffic>
  <ht:news_item><ht:news_item_title>Bucks vs Magic preview</ht:news_item_title>
  <ht:news_item_url>https://nba.example/1</ht:news_item_url><ht:news_item_source>Brew Hoop</ht:news_item_source></ht:news_item></item>
<item><title>abdul el sayed</title><ht:approx_traffic>2000+</ht:approx_traffic>
  <ht:news_item><ht:news_item_title>Senator's bench press goes viral</ht:news_item_title>
  <ht:news_item_url>https://news.example/abdul</ht:news_item_url><ht:news_item_source>News</ht:news_item_source></ht:news_item></item>
<item><title>sam smith</title><ht:approx_traffic>500+</ht:approx_traffic>
  <ht:news_item><ht:news_item_title>Sam Smith's 12-week workout transformation</ht:news_item_title>
  <ht:news_item_url>https://news.example/sam</ht:news_item_url><ht:news_item_source>News</ht:news_item_source></ht:news_item></item>
</channel></rss>"""


class MatchingTest(unittest.TestCase):
    def test_multi_word_term_matches_its_page(self):
        self.assertEqual(trending.mfo_page_for("abdul el sayed", PAGES)["url"], PAGES[0]["url"])
        self.assertEqual(trending.mfo_page_for("Physical 100", PAGES)["url"], PAGES[2]["url"])

    def test_single_word_never_matches_a_page(self):
        self.assertIsNone(trending.mfo_page_for("The Body", PAGES))
        self.assertIsNone(trending.mfo_page_for("workout", PAGES))

    def test_topics_from_context(self):
        self.assertIn("Combat sport", trending.topics_for("Usman Nurmagomedov", "Russian mixed martial arts fighter"))
        self.assertEqual(trending.topics_for("magic vs bucks", "Bucks vs Magic preview"), [])

    def test_only_australian_sportspeople_count_as_athletes(self):
        self.assertEqual(trending.topics_for("Michael Carrick", "English footballer and manager"), [])
        self.assertIn("Athletes", trending.topics_for("Someone", "Australian rugby league footballer"))
        self.assertEqual(trending.topics_for("Pat Cummins", "Australian cricketer (born 1993)"), [])

    def test_match_fixtures_are_skipped(self):
        self.assertIsNone(trending.classify("england vs japan", ["Nations Championship rugby union"], PAGES))
        self.assertIsNone(trending.classify("broncos v storm", ["NRL"], PAGES))
        self.assertIsNone(trending.classify("rugby results", ["rugby union"], PAGES))

    def test_car_recall_is_not_a_supplement_story(self):
        self.assertEqual(trending.topics_for("BMW recalls 720K vehicles over fire risk"), [])
        self.assertIn("Diet, weight loss and supplements",
                      trending.topics_for("Male enhancement supplement recalled over undeclared ED ingredient"))
        self.assertIn("Athletes", trending.topics_for("Someone", "Kenyan Olympian"))


class SourcesTest(unittest.TestCase):
    def test_google_trends_keeps_only_mfo_matches(self):
        with mock.patch.object(trending, "http_get", return_value=TRENDS_XML):
            everything = trending.google_trends(PAGES)
        self.assertEqual(len(everything), 3)  # nothing dropped at the source
        items = trending._for_mfo(everything, "google")
        terms = {i["term"]: i for i in items}
        self.assertNotIn("magic vs bucks", terms)
        self.assertEqual(items[0]["term"], "abdul el sayed")  # MFO page first
        self.assertEqual(terms["abdul el sayed"]["mfo_page"]["url"], PAGES[0]["url"])
        self.assertEqual(terms["abdul el sayed"]["traffic"], "2000+")
        self.assertIn("Training and gyms", terms["sam smith"]["topics"])  # from the news headline

    def test_wiki_spikes(self):
        today = {"Main_Page": 90000, "Usman_Nurmagomedov": 4000, "Steady_Person": 5000, "Low": 100,
                 "2026_NRL_season": 9000}
        baseline = [{"Usman_Nurmagomedov": 400, "Steady_Person": 4800}] * 7
        spikes = {a: r for a, _, r in trending.wiki_spikes(today, baseline)}
        self.assertEqual(set(spikes), {"Usman_Nurmagomedov"})
        self.assertAlmostEqual(spikes["Usman_Nurmagomedov"], 10.0)

    def test_netflix_new_au_tv_latest_week(self):
        tsv = "\t".join(["country_name", "country_iso2", "week", "category", "weekly_rank", "show_title",
                         "season_title", "cumulative_weeks_in_top_10"]) + "\n"
        rows = [
            ("Australia", "AU", "2026-11-08", "TV (Non-English)", "1", "Physical: Asia", "Physical: Asia: Season 2", "1"),
            ("Australia", "AU", "2026-11-08", "TV (English)", "2", "Old Show", "Old Show: Season 1", "9"),
            ("Australia", "AU", "2026-11-01", "TV (English)", "1", "Last Week", "N/A", "1"),
            ("Australia", "AU", "2026-11-08", "Films (English)", "1", "A Film", "N/A", "1"),
            ("Argentina", "AR", "2026-11-08", "TV (English)", "1", "Elsewhere", "N/A", "1"),
        ]
        tsv += "\n".join("\t".join(r) for r in rows) + "\n"
        shows = trending.netflix_au_new(tsv)
        self.assertEqual([s["show"] for s in shows], ["Physical: Asia"])
        self.assertIn("Fitness TV", trending.classify(shows[0]["show"], [shows[0]["season"]], PAGES)["topics"])

    def test_one_dead_source_does_not_sink_the_others(self):
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(trending, "load_pages", return_value=PAGES), \
                mock.patch.dict(trending.FETCHERS, {
                    "google": lambda pages: [{"source": "google", "term": "x", "mfo": True, "mfo_page": None}],
                    "wikipedia": mock.Mock(side_effect=TimeoutError("slow")),
                    "netflix": lambda pages: [],
                    "reddit": mock.Mock(side_effect=trending.SourceSkipped("Reddit keys not set")),
                    "youtube": mock.Mock(side_effect=trending.SourceSkipped("YouTube key not set")),
                    "news": lambda pages: []}):
            result = trending.compute(db_path=Path(tmp) / "t.db")
        self.assertEqual(len(result["google"]), 1)
        self.assertEqual(result["wikipedia"], [])
        self.assertEqual(len(result["errors"]), 1)  # skipped keys aren't errors
        self.assertEqual(len(result["skipped"]), 2)


class StorageTest(unittest.TestCase):
    def test_load_recent_pools_the_last_day(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "t.db"
            conn = sqlite3.connect(db)
            trending.ensure_table(conn)
            now = datetime.now(timezone.utc)
            for hours, terms in ((30, ["too old"]), (6, ["early", "both"]), (1, ["late", "both"])):
                at = (now - timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")
                result = {"computed_at": at, "errors": [], "wikipedia": [], "netflix": [],
                          "google": [{"source": "google", "term": t, "mfo_page": None} for t in terms]}
                conn.execute("INSERT INTO trending (computed_at, result_json) VALUES (?, ?)", (at, json.dumps(result)))
            conn.commit()
            conn.close()
            merged = trending.load_recent(db_path=db)
        self.assertEqual(sorted(i["term"] for i in merged["google"]), ["both", "early", "late"])


class FreeDayTest(unittest.TestCase):
    def test_free_scan_id_is_distinct_and_vote_safe(self):
        scan = evergreen.free_scan(date(2026, 11, 14))
        self.assertEqual(scan["_scan_id"], 920261114)
        from learning import parse_vote_tags, vote_tag

        self.assertEqual(parse_vote_tags([vote_tag("up", scan["_scan_id"], 101)]), ("up", 920261114, 101))

    def test_free_digest_has_no_news_header_and_leads_with_trending(self):
        trend = {"google": [{"source": "google", "term": "abdul el sayed", "traffic": "2000+",
                             "detail": "Bench goes viral", "url": "https://news.example/abdul",
                             "mfo_page": {"url": PAGES[0]["url"], "title": "x"}, "topics": []}],
                 "wikipedia": [], "netflix": []}
        idea = {"kind": "refresh", "rank": 101, "key": "k", "url": PAGES[2]["url"], "title": "Physical 100 USA",
                "queries": [{"query": "physical 100 usa", "position": 5.6, "impressions": 2808}], "rivals": []}
        with mock.patch.dict(os.environ, {}, clear=True):
            msgs = digest.build_messages(evergreen.free_scan(), {}, None, evergreen=[idea], trending=trend)
        self.assertEqual(msgs[0]["title"], "🔥 Trending: abdul el sayed")
        self.assertIn("/abdul-el-sayed-workout/", msgs[0]["message"])
        self.assertTrue(msgs[1]["title"].startswith("🌲 Evergreen: refresh"))
        self.assertFalse(any("nothing new" in m["title"] for m in msgs))

    def test_free_digest_with_nothing_sends_nothing(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(digest.build_messages(evergreen.free_scan(), {}, None), [])

    def test_trending_already_sent_is_skipped(self):
        trend = {"google": [{"source": "google", "term": "abdul el sayed", "url": "u",
                             "mfo_page": {"url": PAGES[0]["url"]}, "topics": []}]}
        sent = [digest.sent_log.item("trending", "abdul el sayed", PAGES[0]["url"])]
        self.assertEqual(digest.trending_messages(trend, sent), [])

    def test_free_slot(self):
        at7 = datetime(2026, 11, 14, 7, 5)
        with mock.patch.object(run_cycle, "datetime") as dt:
            dt.now.return_value = at7
            with mock.patch.dict(os.environ, {"MFO_CLAUDE_SCAN": "0"}):
                self.assertTrue(run_cycle.free_slot(None))
            with mock.patch.dict(os.environ, {"MFO_CLAUDE_SCAN": "1"}):
                self.assertFalse(run_cycle.free_slot(None))
                self.assertTrue(run_cycle.free_slot(False))  # --no-claude at 07:00
                self.assertFalse(run_cycle.free_slot(True))
            dt.now.return_value = datetime(2026, 11, 14, 10, 5)
            with mock.patch.dict(os.environ, {"MFO_CLAUDE_SCAN": "0"}):
                self.assertFalse(run_cycle.free_slot(None))


class SocialAndNewsTest(unittest.TestCase):
    def test_reddit_ranked_by_upvotes_per_hour(self):
        now = 1_000_000.0
        listing = {"data": {"children": [
            {"data": {"title": "Old giant", "subreddit": "australia", "ups": 9000, "created_utc": now - 30 * 3600,
                      "num_comments": 10, "permalink": "/r/a/1"}},
            {"data": {"title": "Fast riser", "subreddit": "nrl", "ups": 2000, "created_utc": now - 2 * 3600,
                      "num_comments": 5, "permalink": "/r/b/2"}},
            {"data": {"title": "Pinned", "subreddit": "Fitness", "ups": 5000, "created_utc": now - 3600,
                      "stickied": True, "permalink": "/r/c/3"}},
            {"data": {"title": "Tiny", "subreddit": "Fitness", "ups": 3, "created_utc": now - 3600, "permalink": "/r/d/4"}},
        ]}}
        posts = sorted(trending.reddit_posts(listing, "x", now=now), key=lambda p: -p["score"])
        self.assertEqual([p["term"] for p in posts], ["Fast riser", "Old giant"])
        self.assertEqual(posts[0]["score"], 1000)

    def test_missing_keys_skip_not_fail(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(trending.SourceSkipped):
                trending.reddit(PAGES)
            with self.assertRaises(trending.SourceSkipped):
                trending.youtube(PAGES, hour=7)

    def test_youtube_views_per_hour(self):
        now = datetime(2026, 11, 15, 12, tzinfo=timezone.utc)
        data = {"items": [{"id": "abc", "snippet": {"title": "HYROX world record", "channelTitle": "HYROX",
                                                     "publishedAt": "2026-11-15T02:00:00Z"},
                           "statistics": {"viewCount": "50000"}}]}
        v = trending.youtube_videos(data, "AU chart: Sports", now=now)[0]
        self.assertEqual(v["score"], 5000)
        self.assertEqual(v["url"], "https://www.youtube.com/watch?v=abc")

    def test_youtube_drops_titles_in_other_scripts(self):
        data = {"items": [
            {"id": "a", "snippet": {"title": "ATEEZ(에이티즈) - 'UP' 공식 뮤직비디오 무대 영상", "publishedAt": "2026-11-15T02:00:00Z"},
             "statistics": {"viewCount": "1"}},
            {"id": "b", "snippet": {"title": "இதெல்லாம் கொஞ்சமாவது #weightloss", "publishedAt": "2026-11-15T02:00:00Z"},
             "statistics": {"viewCount": "1"}},
            {"id": "c", "snippet": {"title": "Dana White was NOT safe from Josh Hokit 💀", "publishedAt": "2026-11-15T02:00:00Z"},
             "statistics": {"viewCount": "1"}}]}
        self.assertEqual([v["url"][-1] for v in trending.youtube_videos(data, "x")], ["c"])

    def test_cross_platform_sees_mfo_items_below_the_top(self):
        everything = {"wikipedia": [{"source": "wikipedia", "term": f"Person {n}", "url": f"w{n}"} for n in range(15)],
                      "youtube": [{"source": "youtube", "term": "Dana White was NOT safe from Josh Hokit", "url": "y"}]}
        matched = {"wikipedia": [{"source": "wikipedia", "term": "Josh Hokit", "url": "wh"}]}
        cross = trending.cross_platform(everything, matched)
        self.assertEqual([g["term"] for g in cross], ["Josh Hokit"])

    def test_youtube_topic_searches_only_twice_a_day(self):
        calls = []

        def fake(path, **params):
            calls.append(path)
            return {"items": []}

        with mock.patch.object(trending, "_yt", side_effect=fake):
            trending.youtube(PAGES, hour=10)
            self.assertNotIn("search", calls)
            self.assertEqual(len(calls), len(trending.YOUTUBE_CHARTS))
            calls.clear()
            trending.youtube(PAGES, hour=7)
            self.assertEqual(calls.count("search"), len(trending.YOUTUBE_TOPICS))

    def test_most_covered_counts_distinct_outlets(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "t.db"
            conn = sqlite3.connect(db)
            conn.execute("""CREATE TABLE raw_signals (platform TEXT, source_name TEXT, author_or_account TEXT,
                            title TEXT, url TEXT, published_at TEXT, first_seen_at TEXT)""")
            now = datetime(2026, 11, 15, 12, tzinfo=timezone.utc)
            at = "2026-11-15T06:00:00Z"
            rows = [
                ("google-news", "Beat", "ABC", "Broncos scrap pre-season boot camp after backlash - ABC"),
                ("google-news", "Beat", "Fox Sports", "Broncos scrap boot camp after player backlash - Fox Sports"),
                ("rss", "The Guardian", None, "Broncos scrap pre-season boot camp after backlash"),
                ("rss", "Men's Journal", None, "Broncos scrap pre-season boot camp after backlash again"),
                ("rss", "Men's Journal", None, "Broncos scrap pre-season boot camp after backlash today"),
                ("rss", "Men's Journal", None, "Ten best running shoes for winter training"),
            ]
            conn.executemany("INSERT INTO raw_signals VALUES (?,?,?,?,?,?,?)",
                             [(p, s, a, t, f"https://x/{n}", at, at) for n, (p, s, a, t) in enumerate(rows)])
            conn.commit()
            conn.close()
            items = trending.most_covered(PAGES, db_path=db, now=now)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["score"], 4)  # ABC, Fox Sports, The Guardian, Men's Journal (once)

    def test_cross_platform_groups_the_same_subject(self):
        everything = {
            "google": [{"source": "google", "term": "abdul el sayed", "url": "g"}],
            "wikipedia": [{"source": "wikipedia", "term": "Abdul El-Sayed", "detail": "American politician", "url": "w"}],
            "reddit": [{"source": "reddit", "term": "Senator Abdul El-Sayed benches 315 at 41", "url": "r",
                        "mfo_page": {"url": PAGES[0]["url"]}, "mfo": True},
                       {"source": "reddit", "term": "Australia wins the toss", "url": "r2"}],
            "youtube": [{"source": "youtube", "term": "Australia vs England highlights", "url": "y"}],
        }
        cross = trending.cross_platform(everything)
        self.assertEqual(len(cross), 1)  # "australia" alone is too common to link two items
        self.assertEqual(cross[0]["sources"], ["google", "reddit", "wikipedia"])
        self.assertEqual(cross[0]["mfo_page"]["url"], PAGES[0]["url"])

    def test_big_in_australia_is_one_message(self):
        names = ["Abdul El-Sayed", "Nick Walker", "Physical Asia", "Mahli Beardman", "Bronson Xerri",
                 "Josh Hokit", "Taane Milne", "Usman Nurmagomedov"]
        trend = {"cross": [{"term": n, "sources": ["google", "reddit"], "mfo": False, "mfo_page": None} for n in names]}
        msgs = digest.big_in_australia_message(trend, [])
        self.assertEqual(len(msgs), 1)
        self.assertEqual(msgs[0]["title"], "🌏 Big in Australia today (5)")
        self.assertIn("Abdul El-Sayed: Google Trends AU, Reddit", msgs[0]["message"])
        sent = [digest.sent_log.item("big", "Abdul El-Sayed")]
        self.assertEqual(len(digest.big_in_australia_message(trend, sent)[0]["_items"]), 5)  # next one fills in


if __name__ == "__main__":
    unittest.main()
