import unittest

import fusion_eval as fusion


class FusionTests(unittest.TestCase):
    def test_rrf_sums_reciprocal_ranks_and_absent_items_add_nothing(self):
        # b: 1/62 + 1/61 beats a: 1/61 and c: 1/62.
        self.assertEqual(fusion.rrf(({"a": 1, "b": 2}, {"b": 1, "c": 2})), ["b", "a", "c"])

    def test_rrf_ties_keep_first_ranking_order(self):
        self.assertEqual(fusion.rrf(({"a": 1}, {"b": 1})), ["a", "b"])

    def test_option_a_sends_ten(self):
        ranks = {i: i for i in range(1, 21)}
        self.assertEqual(fusion.option_a(ranks, ranks, ranks), list(range(1, 11)))

    def test_option_b_keeps_both_heads_then_fills_in_minilm_order(self):
        bge = {i: i for i in range(1, 11)}
        keyword = {11: 1, 1: 2, 12: 3, 13: 4, 14: 5}
        minilm = {c: r for r, c in enumerate([20, 1, 19, 18, 17, 2], 1)}
        self.assertEqual(fusion.option_b(bge, keyword, minilm), [1, 2, 3, 4, 11, 12, 13, 20, 19, 18])

    def test_scope_is_appended_once(self):
        self.assertEqual(fusion.with_scope([5, 56], [56, 197]), [5, 56, 197])

    def test_rankings_use_full_bm25_rank_and_only_saved_bge_ranks(self):
        pool = list(range(20))
        bge, keyword, minilm = fusion.rankings_for(pool, [99, 15, 3], [float(i) for i in pool])
        self.assertEqual(set(bge), set(range(10)))
        self.assertEqual(keyword, {15: 2, 3: 3})
        self.assertEqual(minilm[19], 1)

    def test_question_without_keyword_matches_uses_all_twenty_bge_ranks(self):
        pool = list(range(20))
        bge, keyword, _ = fusion.rankings_for(pool, [], [0.0] * 20)
        self.assertEqual((bge[19], keyword), (20, {}))

    def test_worse_reports_each_loss(self):
        good = {"metrics": {"hit": 1, "recall": 1}, "facts": [0, 1]}
        bad = {"metrics": {"hit": 1, "recall": .5}, "facts": [0]}
        self.assertEqual(fusion.worse(bad, good), ["recall", "facts"])
        self.assertEqual(fusion.worse(good, bad), [])


if __name__ == "__main__":
    unittest.main()
