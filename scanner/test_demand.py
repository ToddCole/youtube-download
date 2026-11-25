"""Demand layer (no network). The fixtures replay 20 Nov 2026: the Physical:
Asia season 2 news and MFO's own GSC rows for the winner page."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import demand  # noqa: E402

WINNER = "https://mensfitnessonline.com.au/physical-asia-winner/"
GSC = [
    {"keys": ["physical asia season 2", WINNER], "impressions": 158, "position": 6.8},
    {"keys": ["physical asia winner", WINNER], "impressions": 132, "position": 7.1},
    {"keys": ["sam sulek height", "https://mensfitnessonline.com.au/sam-sulek-diet-workout/"],
     "impressions": 1950, "position": 7.4},
    {"keys": ["protein", "https://mensfitnessonline.com.au/x/"], "impressions": 999, "position": 30},
]
TRENDING = {"news": [{"source": "news", "term": "Netflix Confirms ‘Physical: Asia’ Season Two for 2027",
                      "traffic": "9 outlets in 48h", "url": "https://news.example/pa", "mfo": True}],
            "google": [{"source": "google", "term": "clancy snell", "traffic": "500+", "mfo": True}],
            "all": {}}
METRICS = {("physical asia", "AU"): {"search_volume": 12100, "keyword_difficulty": 13},
           ("physical asia", "US"): {"search_volume": 40500, "keyword_difficulty": 20},
           ("physical asia season 2", "AU"): {"search_volume": 260, "keyword_difficulty": 10},
           ("clancy snell", "AU"): {"search_volume": 590, "keyword_difficulty": 0}}


class DemandTests(unittest.TestCase):
    def test_norm_and_head(self):
        self.assertEqual(demand.norm("Physical: Asia Season Two"), "physical asia season 2")
        self.assertEqual(demand.head("sam sulek height"), "sam sulek")
        self.assertEqual(demand.head("physical asia season 2"), "physical asia")
        self.assertEqual(demand.head("nick walker stage weight 2026"), "nick walker")

    def test_event_phrase_prefers_season_over_year(self):
        self.assertEqual(demand.event_phrase("Netflix Confirms ‘Physical: Asia’ Season Two for 2027"), "season 2")
        self.assertIsNone(demand.event_phrase("chris hemsworth"))

    def test_news_joins_the_entity_we_rank_for(self):
        index = demand.entity_index(GSC)
        self.assertIn("physical asia", index)
        self.assertNotIn("protein", index)  # one-word heads match too much
        self.assertEqual(demand.match_entity(TRENDING["news"][0]["term"], index), "physical asia")

    def test_slug_decides_new_page(self):
        self.assertFalse(demand.page_answers(WINNER, "season 2"))
        self.assertTrue(demand.page_answers("https://mensfitnessonline.com.au/physical-asia-season-2/", "season 2"))
        self.assertTrue(demand.page_answers(WINNER, None))

    def test_20_nov_replay_puts_physical_asia_first_as_new_page(self):
        import trending as trending_mod
        orig = trending_mod.all_items
        trending_mod.all_items = lambda r: (r.get("news") or []) + (r.get("google") or [])
        try:
            items = demand.candidates(TRENDING, [], demand.entity_index(GSC), {})
        finally:
            trending_mod.all_items = orig
        self.assertIn("physical asia season 2", demand.keywords_to_fetch(items))
        ranked = demand.score(items, METRICS)
        top = ranked[0]
        self.assertEqual(top["entity"], "physical asia")
        self.assertTrue(top["ranking"])
        self.assertEqual(top["our_page"], WINNER)
        self.assertEqual(top["au"], 12100)
        self.assertTrue(top["action"].startswith("NEW PAGE"), top["action"])
        snell = next(i for i in ranked if i["term"] == "clancy snell")
        self.assertTrue(snell["action"].startswith("Write now"))
        self.assertGreater(top["potential"], snell["potential"])

    def test_potential_clicks(self):
        self.assertEqual(demand.potential_clicks(12100, 40500, 13), round((12100 + 0.25 * 40500) * 0.10))
        self.assertLess(demand.potential_clicks(1000, 0, 45), demand.potential_clicks(1000, 0, 10))

    def test_drops_catch_the_21_nov_fall(self):
        prior = [{"keys": ["physical asia season 2", WINNER], "impressions": 150, "position": 6.6}]
        recent = [{"keys": ["physical asia season 2", WINNER], "impressions": 7, "position": 13.4}]
        rows = demand.drops(recent, prior)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["position_now"], 13.4)
        steady = [{"keys": ["physical asia season 2", WINNER], "impressions": 90, "position": 7.5}]
        self.assertEqual(demand.drops(steady, prior), [])


if __name__ == "__main__":
    unittest.main()
