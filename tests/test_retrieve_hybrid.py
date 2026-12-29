"""Keyword-supplemented retrieval: ordering guarantees, no model or index."""

from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import retrieve_hybrid as hybrid
from backend import schemas
from rag_errors import RAGError


def chunk(i, text="unrelated filler words"):
    return {"text": f"{text} n{i}", "source_document": "Law", "filename": "law.pdf",
            "article": f"Article {i}", "distance": i / 100}


class HybridTests(unittest.TestCase):
    def setUp(self):
        self.chunks = [chunk(i) for i in range(40)]
        self.dense = self.enterContext(patch.object(
            hybrid.retrieve_bge, "retrieve_chunks",
            side_effect=lambda query, top_k: self.chunks[:top_k]))

    def test_small_top_k_is_exactly_the_semantic_retriever(self):
        self.chunks[30] = chunk(30, "minimum wage")
        self.assertEqual(hybrid.retrieve_chunks("minimum wage", top_k=10), self.chunks[:10])
        self.dense.assert_called_once_with("minimum wage", top_k=10)

    def test_keyword_match_follows_untouched_semantic_results(self):
        self.chunks[30] = chunk(30, "minimum wage")
        result = hybrid.retrieve_chunks("What is the minimum wage?")
        self.assertEqual(result[:10], self.chunks[:10])
        self.assertEqual(result[10], self.chunks[30])
        self.assertEqual(len(result), hybrid.DEFAULT_TOP_K)

    def test_keyword_match_already_in_semantic_results_is_not_repeated(self):
        self.chunks[3] = chunk(3, "minimum wage")
        result = hybrid.retrieve_chunks("minimum wage")
        self.assertEqual(result, self.chunks[:20])

    def test_keyword_passages_are_capped_then_semantic_order_resumes(self):
        for i in range(12, 40):
            self.chunks[i] = chunk(i, "minimum wage")
        result = hybrid.retrieve_chunks("minimum wage", top_k=22)
        self.assertEqual(result[10:20], self.chunks[12:22])
        self.assertEqual(result[20:], self.chunks[10:12])

    def test_every_depth_is_a_prefix_of_one_order_without_duplicates(self):
        for i in (15, 22, 39):
            self.chunks[i] = chunk(i, "minimum wage")
        full = hybrid.retrieve_chunks("minimum wage", top_k=252)
        self.assertEqual(sorted(c["article"] for c in full), sorted(c["article"] for c in self.chunks))
        for k in (1, 9, 10, 11, 20, 35):
            self.assertEqual(hybrid.retrieve_chunks("minimum wage", top_k=k), full[:k])

    def test_no_shared_terms_or_non_latin_query_is_semantic_only(self):
        for query in ("zebra", "what is the", "ما مدة الإشعار؟"):
            self.assertEqual(hybrid.retrieve_chunks(query), self.chunks[:20])

    def test_fewer_passages_than_requested(self):
        self.chunks = self.chunks[:4]
        self.assertEqual(hybrid.retrieve_chunks("filler"), self.chunks)

    def test_retrieval_errors_pass_through(self):
        self.dense.side_effect = RAGError("collection_empty", "retrieval")
        with self.assertRaises(RAGError) as error:
            hybrid.retrieve_chunks("test")
        self.assertEqual(error.exception.code, "collection_empty")

    def test_api_default_matches_retriever(self):
        self.assertEqual(schemas.DEFAULT_TOP_K, hybrid.DEFAULT_TOP_K)


class InputTests(unittest.TestCase):
    def test_invalid_input_rejected_before_index_access(self):
        with patch.object(hybrid.retrieve_bge, "get_collection") as collection:
            for query, top_k in (("", 20), (None, 20), ("x", 0), ("x", True), ("x", 1.5), ("x", "20")):
                with self.subTest(query=query, top_k=top_k), self.assertRaises(ValueError):
                    hybrid.retrieve_chunks(query, top_k=top_k)
            collection.assert_not_called()


if __name__ == "__main__":
    unittest.main()
