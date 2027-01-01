"""Reranker ordering, settings and evaluation rules. Fake model: no download, index or API."""

import os
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import generate_answer as generation
import rerank_eval
import retrieve_rerank as rerank
from rag_errors import RAGError

LAW33, LAW9 = "Federal Decree-Law No. 33 of 2021", "Federal Decree-Law No. 9 of 2022"


def chunk(i, text="passage", law=LAW33, article=None):
    return {"text": f"{text} n{i}", "source_document": law, "filename": "law.pdf",
            "article": article or f"Article {i}", "distance": i / 100, "chunk_id": i}


class FakeModel:
    def __init__(self, scores):
        self.scores, self.pairs = scores, None

    def predict(self, pairs, show_progress_bar=None):
        self.pairs = pairs
        return self.scores[:len(pairs)]


class RerankCase(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ))
        for key in ("RAG_RERANKER", "RAG_RERANK_TOP_N"):
            os.environ.pop(key, None)
        self.saved = self.enterContext(patch("dotenv.dotenv_values", return_value={}))
        self.enterContext(patch.dict(rerank._models, clear=True))
        self.chunks = [chunk(i) for i in range(40)]
        self.hybrid = Mock(side_effect=lambda query, top_k: self.chunks[:top_k])
        self.enterContext(patch.object(rerank.retrieve_hybrid, "retrieve_chunks", self.hybrid))
        self.enterContext(patch.object(generation, "retrieve_chunks", self.hybrid))

    def use(self, scores):
        rerank._models["bge"] = model = FakeModel(scores)
        return model


class OrderingTests(RerankCase):
    def test_best_scores_first_and_top_n(self):
        self.use(list(range(20)))
        for n in (1, 5, 8, 10, 20):
            result = rerank.retrieve_chunks("q", 20, rerank.Settings("bge", n))
            self.assertEqual(result, self.chunks[:20][::-1][:n])

    def test_ties_keep_hybrid_order(self):
        self.use([0.0] * 5 + [1.0] * 3 + [0.0] * 12)
        result = rerank.retrieve_chunks("q", 20, rerank.Settings("bge", 10))
        self.assertEqual(result, self.chunks[5:8] + self.chunks[:5] + self.chunks[8:10])

    def test_unusable_scores_and_model_failures_are_reported(self):
        for scores in ([float("nan")] * 20, [1.0] * 3):
            self.use(scores)
            with self.assertRaises(RAGError) as error:
                rerank.retrieve_chunks("q", 20, rerank.Settings("bge", 5))
            self.assertEqual(error.exception.code, "reranker_unavailable")


class SettingTests(RerankCase):
    def test_off_by_default_is_exactly_hybrid(self):
        for value in (None, "", "off", "OFF"):
            if value is not None:
                os.environ["RAG_RERANKER"] = value
            with patch.object(rerank, "get_reranker") as model:
                self.assertEqual(generation.select_chunks("q", 13), self.chunks[:13])
                model.assert_not_called()

    def test_on_sends_smaller_of_top_k_and_top_n_from_all_twenty(self):
        os.environ.update(RAG_RERANKER="bge", RAG_RERANK_TOP_N="8")
        model = self.use(list(range(20)))
        # (API top_k, passages sent)
        for top_k, sent in ((20, 8), (50, 8), (8, 8), (3, 3), (1, 1)):
            with self.subTest(top_k=top_k):
                self.assertEqual(generation.select_chunks("q", top_k), self.chunks[:20][::-1][:sent])
                self.hybrid.assert_called_with("q", top_k=20)
                self.assertEqual(model.pairs, [("q", c["text"]) for c in self.chunks[:20]])

    def test_default_top_n_env_file_and_environment_priority(self):
        self.saved.return_value = {"RAG_RERANKER": "minilm", "DEEPSEEK_API_KEY": "not-loaded"}
        self.assertEqual(rerank.load_settings(), ("minilm", rerank.DEFAULT_TOP_N))
        self.assertNotEqual(os.environ.get("DEEPSEEK_API_KEY"), "not-loaded")
        os.environ["RAG_RERANKER"] = "off"
        self.assertIsNone(rerank.load_settings())

    def test_invalid_settings_rejected(self):
        for name, top_n in (("other", "5"), ("bge", "0"), ("bge", "21"), ("bge", "x"), ("bge", "-1"), ("bge", "²")):
            os.environ.update(RAG_RERANKER=name, RAG_RERANK_TOP_N=top_n)
            with self.subTest(name=name, top_n=top_n), self.assertRaises(RAGError) as error:
                rerank.load_settings()
            self.assertEqual(error.exception.code, "reranker_configuration")

    def test_missing_weights_clear_error_without_download_or_api_call(self):
        os.environ["RAG_RERANKER"] = "bge"
        with patch("sentence_transformers.CrossEncoder", side_effect=OSError("private path")) as factory, \
             patch.object(generation, "get_api_client") as api, self.assertLogs("compliance_rag"):
            result = generation.generate_answer("q")
        self.assertTrue(factory.call_args.kwargs["local_files_only"])
        self.assertEqual(factory.call_args.kwargs["revision"], rerank.MODELS["bge"][1])
        self.assertEqual(result["error"]["code"], "reranker_unavailable")
        self.assertIn("download_reranker.py", result["error"]["message"])
        self.assertNotIn("private path", str(result))
        api.assert_not_called()


class EvaluationTests(unittest.TestCase):
    def test_split_quote_needs_consecutive_passages(self):
        parts = [dict(chunk(i, article="Article 1"), text=f"Heading\n{t}")
                 for i, t in enumerate(("notice of thirty", "thirty days in writing", "thirty days in writing"))]
        case = {"must_include": [{"quote": "notice of thirty days", "source_document": LAW33, "article": "Article 1"},
                                 {"quote": None, "source_document": LAW33, "article": "Article 1"}]}
        self.assertEqual(rerank_eval.covered_facts(case, parts[:2][::-1]), [0])
        self.assertEqual(rerank_eval.covered_facts(case, parts[:1]), [])
        self.assertEqual(rerank_eval.covered_facts(case, [parts[0], parts[2]]), [])

    def test_wrong_law_counts_and_mixed_questions(self):
        chunks = [chunk(1, law=LAW9), chunk(2), chunk(3, law=LAW9)]
        case = {"question": "q", "expected_articles": [chunk(2)], "must_not_cite": [chunk(3, law=LAW9)]}
        result = rerank_eval.score_arm(case, chunks)
        self.assertEqual((result["wrong_law_ranks"], result["wrong_law_above_correct"], result["trap_passages"]),
                         ([1, 3], 1, 1))
        case["expected_articles"].append(chunk(1, law=LAW9))
        self.assertEqual(rerank_eval.score_arm(case, chunks)["wrong_law_ranks"], [])

    def test_offline_rule_requires_every_check(self):
        good = {"scorable": 2, "hits": 2, "recall": 1, "facts_lost": {}, "mean_prompt_characters": 50}
        names = [f"{r}{n}" for r in rerank_eval.RERANKERS for n in rerank_eval.TOP_NS]
        timing = {"bge": {"median_ms": 9}, "minilm": {"median_ms": 1}}

        def verdict(**change):
            summary = {n: dict(good) for n in names} | {"hybrid20": dict(good, mean_prompt_characters=100)}
            for name in names:
                summary[name].update(change)
            return rerank_eval.offline_verdict(dict.fromkeys(rerank_eval.SUITES, summary), timing)
        self.assertEqual(verdict()["best_passing"], "minilm5")
        for change in ({"hits": 1}, {"recall": 0.99}, {"facts_lost": {"Q1": [0]}}, {"mean_prompt_characters": 80}):
            self.assertIsNone(verdict(**change)["best_passing"])


if __name__ == "__main__":
    unittest.main()
