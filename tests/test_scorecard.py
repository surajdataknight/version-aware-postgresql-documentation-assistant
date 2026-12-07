import unittest
from math import log2

from pgmanual.benchmark import CASES, CLIENT, WAL, EARLIER, INTERVAL, MANIFEST, fact_matches, ranking
from pgmanual.scorecard import case_for, load_reviews, review_template, score_row, summarize


class BenchmarkTests(unittest.TestCase):
    def test_ranking_uses_fixed_ideal_and_preserves_missed_and_invalid_ranks(self):
        case = CASES[1]
        manifest = (CLIENT + "#b18", MANIFEST)
        interval = (WAL + "#b37", INTERVAL)
        background = (CLIENT + "#b40", "The manifest is a list")
        passages = [None, background, interval, interval, manifest]
        # Three direct-answer blocks (including an unretrieved alternate) and one background block.
        ideal = 3 + 3 / log2(3) + 3 / log2(4) + 1 / log2(5)
        observed = 1 / log2(3) + 3 / log2(4)
        score = ranking(case, passages, 4)
        self.assertAlmostEqual(score["ndcg"], observed / ideal)
        self.assertEqual((score["facts_found"], score["facts_required"]), (1, 2))
        self.assertEqual(ranking(case, [], 5)["ndcg"], 0)
        self.assertEqual(ranking(case, [(interval[0], "clipped")], 1)["judged_hits"], 0)
        self.assertEqual(fact_matches(case, [(WAL + "#b36", EARLIER)]), [True, False])
        with self.assertRaises(ValueError):
            ranking(case, passages, 0)

    def setUp(self):
        self.case = CASES[1]
        self.loc = "pgdoc://" + "1" * 64 + "/" + CLIENT + "#b18"
        self.hit = {"citation": self.loc, "release": "17.4", "role": "client",
                    "text": MANIFEST, "span": [0, len(MANIFEST)]}
        self.claim = {"citation": self.loc, "release": "17.4", "role": "client", "quote": MANIFEST}
        self.row = {"mode": "keyword", "release": "17.4", "question": self.case.question,
                    "status": "evaluated", "answer_status": "answered", "search_ms": 1, "answer_ms": 2,
                    "candidates": [self.hit], "context": {"E1": self.hit}, "claims": [self.claim]}

    def score(self, reviews=None):
        def reopen(locator):
            self.assertEqual(locator, self.loc)
            return "17.4", {"text": MANIFEST}
        return score_row(self.row, self.case, 5, reviews or {}, reopen)

    def judgments(self):
        template, = review_template([self.row, self.row])
        template.update(reviewer="fixture", statements=[
            {"claim": "reference manifest required", "correct": True, "supported": True, "facts": ["manifest"]}])
        return load_reviews([template])

    def test_supported_but_incomplete_and_false_completion(self):
        result = self.score(self.judgments())
        self.assertEqual(result["faithfulness"]["value"], 1)
        self.assertEqual(result["completeness"]["value"], 0.5)
        self.assertFalse(result["complete_correct"])
        self.assertTrue(result["false_completion"])

    def test_stale_and_missing_reviews_are_pending(self):
        reviews = self.judgments()
        self.row["claims"][0] = dict(self.claim, quote="reference backup")
        result = self.score(reviews)
        self.assertIsNone(result["complete_correct"])
        self.assertIsNone(result["faithfulness"]["value"])
        summary = summarize([result])
        self.assertEqual(summary["pending_complete_correct"], 1)
        self.assertEqual(summary["complete_correct"]["denominator"], 0)
        self.assertEqual(summary["missing_reviews"], 1)

    def test_wrong_role_and_invalid_context_cannot_support_claim(self):
        reviews = self.judgments()
        self.row["context"]["E1"] = dict(self.hit, role="server")
        result = self.score(reviews)
        self.assertEqual(result["violations"], {"candidates": 0, "context": 1, "claims": 1})
        self.assertFalse(result["complete_correct"])
        self.assertEqual(result["faithfulness"]["value"], 0)

    def test_empty_answer_and_unavailable_run_have_distinct_denominators(self):
        self.row.update(answer_status="insufficient evidence", claims=[])
        result = self.score()
        self.assertTrue(result["unnecessary_abstention"])
        self.assertIsNone(result["faithfulness"]["value"])
        self.row["answer_status"] = "generator unavailable"
        unavailable = self.score()
        summary = summarize([result, unavailable])
        self.assertEqual(summary["complete_correct"]["denominator"], 1)
        self.assertEqual(summary["answer_status_counts"]["generator unavailable"], 1)

    def test_answering_an_unanswerable_case_is_false_completion(self):
        self.case = CASES[2]
        result = self.score()
        self.assertFalse(result["correct_abstention"])
        self.assertTrue(result["false_completion"])
        self.assertNotIn("complete_correct", result)
        self.assertIsNone(result["all_facts_packed"])

    def test_rejects_bad_review_and_scope(self):
        template, = review_template([self.row])
        template.update(reviewer="fixture", statements=[{"claim": "x", "supported": True, "correct": True,
                                                         "facts": ["unknown"]}])
        with self.assertRaises(ValueError):
            load_reviews([template])
        with self.assertRaises(ValueError):
            case_for(self.row | {"role": "server"})
