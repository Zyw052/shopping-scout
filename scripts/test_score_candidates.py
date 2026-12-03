#!/usr/bin/env python3
"""Unit tests for score_candidates.py (stdlib unittest)."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import score_candidates as sc


def base_candidate(**over):
    c = {
        "title": "Test Product",
        "sku": "SKU1",
        "platform": "JD",
        "price": 100.0,
        "list_price": 200.0,
        "avg_7d_price": 120.0,
        "lowest_price": 95.0,
        "shop_type": "self",
        "rating_pct": 98.0,
        "review_count": 5000,
        "spec_verified": True,
        "negative_tags": [],
        "url": "https://example.com/p/1",
    }
    c.update(over)
    return c


class TestScoringOrder(unittest.TestCase):
    def test_better_candidate_ranks_higher(self):
        good = base_candidate()
        bad = base_candidate(
            sku="SKU2", price=150.0, shop_type="pop",
            rating_pct=88.0, review_count=20, spec_verified=False,
            negative_tags=["shedding", "odor"],
        )
        ranked = sc.rank_candidates([bad, good])
        self.assertEqual(ranked[0]["sku"], "SKU1")
        self.assertGreater(ranked[0]["score"], ranked[1]["score"])
        self.assertEqual([r["rank"] for r in ranked], [1, 2])

    def test_score_bounds(self):
        r = sc.score_candidate(base_candidate())
        self.assertGreaterEqual(r["score"], 0.0)
        self.assertLessEqual(r["score"], 100.0)


class TestPriceHike(unittest.TestCase):
    def test_price_hike_threshold_inclusive(self):
        # price == avg * 1.10 -> trap
        r = sc.score_candidate(base_candidate(price=110.0, avg_7d_price=100.0))
        self.assertIn("PRICE_HIKE_TRAP", r["flags"])
        self.assertLess(r["breakdown"]["price_hike_penalty"], 0)

    def test_no_trap_below_threshold(self):
        r = sc.score_candidate(base_candidate(price=109.9, avg_7d_price=100.0))
        self.assertNotIn("PRICE_HIKE_TRAP", r["flags"])

    def test_hike_lowers_score(self):
        normal = sc.score_candidate(base_candidate(price=100.0, avg_7d_price=100.0))
        hiked = sc.score_candidate(base_candidate(price=120.0, avg_7d_price=100.0))
        self.assertGreater(normal["score"], hiked["score"])


class TestDefectPenalty(unittest.TestCase):
    def test_defect_lowers_score_and_flags(self):
        clean = sc.score_candidate(base_candidate())
        dirty = sc.score_candidate(base_candidate(negative_tags=["shedding", "light_leak"]))
        self.assertIn("DEFECT_WARNING", dirty["flags"])
        self.assertLess(dirty["score"], clean["score"])
        self.assertLess(dirty["breakdown"]["defect_penalty"], 0)


class TestHistoryNa(unittest.TestCase):
    def test_missing_history_is_na_not_fabricated(self):
        c = base_candidate(avg_7d_price=None, lowest_price=None)
        r = sc.score_candidate(c)
        self.assertIn("HISTORY_NA", r["flags"])
        self.assertIsNone(r["avg_7d_price"])
        self.assertIsNone(r["lowest_price"])
        self.assertNotIn("PRICE_HIKE_TRAP", r["flags"])

    def test_zero_history_is_na(self):
        r = sc.score_candidate(base_candidate(avg_7d_price=0))
        self.assertIn("HISTORY_NA", r["flags"])


class TestLowSample(unittest.TestCase):
    def test_low_sample_warning(self):
        r = sc.score_candidate(base_candidate(review_count=10))
        self.assertIn("LOW_SAMPLE", r["flags"])

    def test_adequate_sample_no_warning(self):
        r = sc.score_candidate(base_candidate(review_count=500))
        self.assertNotIn("LOW_SAMPLE", r["flags"])

    def test_spec_unverified_flag(self):
        r = sc.score_candidate(base_candidate(spec_verified=False))
        self.assertIn("SPEC_UNVERIFIED", r["flags"])


class TestMarkdown(unittest.TestCase):
    def test_markdown_table_renders(self):
        results = sc.rank_candidates([
            base_candidate(),
            base_candidate(sku="SKU2", title="Bad | Pipe", price=90.0,
                           negative_tags=["odor"]),
        ])
        md = sc.to_markdown(results)
        self.assertIn("| Rank | Score |", md)
        self.assertIn("| 1 |", md)
        self.assertEqual(md.count("\n") + 1, 4)  # header + separator + 2 rows
        self.assertIn("\\|", md)  # pipe escaped, table stays valid
        self.assertIn("DEFECT_WARNING", md)


if __name__ == "__main__":
    unittest.main()
