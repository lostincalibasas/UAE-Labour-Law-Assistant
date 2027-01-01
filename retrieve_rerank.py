"""Optional local cross-encoder reranking of the hybrid candidates. Off by default.

Settings come from the process environment, else the project's .env file:

    RAG_RERANKER       off (default), bge or minilm
    RAG_RERANK_TOP_N   most passages to send, 1-20 (default 10)

All CANDIDATES hybrid passages are always scored, whatever top_k is. The number
returned is min(top_k, RAG_RERANK_TOP_N): top_k can lower it, never raise it.
Weights are never downloaded here; run download_reranker.py once beforehand.
"""

import math
import os
from pathlib import Path
from typing import NamedTuple

import retrieve_hybrid
from rag_errors import RAGError

CANDIDATES = 20
DEFAULT_TOP_N = 10
MAX_LENGTH = 512
# name: (Hugging Face repository, pinned revision)
MODELS = {
    "bge": ("BAAI/bge-reranker-base", "2cfc18c9415c912f9d8155881c133215df768a70"),
    "minilm": ("cross-encoder/ms-marco-MiniLM-L6-v2", "233902d25c440f23af6f7d6e94d2946bac0bee0a"),
}

_models = {}


class Settings(NamedTuple):
    name: str
    top_n: int


def load_settings():
    """Return Settings, or None when reranking is off."""
    try:
        # Read without changing os.environ, so credentials are not loaded here.
        from dotenv import dotenv_values
        saved = dotenv_values(Path(__file__).resolve().parent / ".env")
    except Exception:
        saved = {}  # Credential loading reports an unreadable .env itself.

    def value(key, default):
        return (os.environ.get(key, saved.get(key)) or default).strip()

    name = value("RAG_RERANKER", "off").lower()
    if name == "off":
        return None
    top_n = value("RAG_RERANK_TOP_N", str(DEFAULT_TOP_N))
    if (name not in MODELS or not (top_n.isascii() and top_n.isdigit())
            or not 1 <= int(top_n) <= CANDIDATES):
        raise RAGError("reranker_configuration", "configuration")
    return Settings(name, int(top_n))


def get_reranker(name):
    if name not in _models:
        try:
            import torch
            from sentence_transformers import CrossEncoder
        except ImportError:
            raise RAGError("dependency_unavailable", "retrieval") from None
        repository, revision = MODELS[name]
        try:
            # Raw scores: a sigmoid could round strong matches into false ties.
            _models[name] = CrossEncoder(
                repository, revision=revision, local_files_only=True, device="cpu",
                max_length=MAX_LENGTH, activation_fn=torch.nn.Identity())
        except Exception:
            raise RAGError("reranker_unavailable", "retrieval") from None
    return _models[name]


def score_passages(query, chunks, name):
    model = get_reranker(name)
    try:
        scores = [float(s) for s in model.predict(
            [(query, chunk["text"]) for chunk in chunks], show_progress_bar=False)]
        if len(scores) != len(chunks) or not all(map(math.isfinite, scores)):
            raise ValueError("Unusable scores")
    except Exception:
        raise RAGError("reranker_unavailable", "retrieval") from None
    return scores


def ranked_positions(scores):
    """Best score first; equal scores keep hybrid order."""
    return sorted(range(len(scores)), key=lambda i: (-scores[i], i))


def retrieve_chunks(query, top_k, settings):
    chunks = retrieve_hybrid.retrieve_chunks(query, top_k=CANDIDATES)
    order = ranked_positions(score_passages(query, chunks, settings.name))
    return [chunks[i] for i in order[:min(top_k, settings.top_n)]]
