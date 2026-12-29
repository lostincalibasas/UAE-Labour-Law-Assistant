"""Production retriever: BGE semantic search supplemented by BM25 keyword matches.

Passages follow one fixed order, and top_k takes the first N of it:

    1. the SEMANTIC_HEAD best semantic (BGE) passages;
    2. up to KEYWORD_EXTRA best keyword (BM25) passages not already listed;
    3. the remaining passages in semantic order.

So top_k <= SEMANTIC_HEAD is exactly retrieve_bge, and the keyword passages only
ever follow the semantic ones: they never displace or reorder them. No law or
regime filter is applied. The index, embeddings and query encoding are unchanged.
"""

from collections import Counter
import math
import re

import retrieve_bge

SEMANTIC_HEAD = 10
KEYWORD_EXTRA = 10
DEFAULT_TOP_K = SEMANTIC_HEAD + KEYWORD_EXTRA
BM25_K1 = 1.2
BM25_B = 0.75
# retrieve_bge clamps this to the collection size. BM25 needs every passage; one
# deep query supplies them all with distances. Suits a small corpus (252 passages).
ALL_PASSAGES = 1_000_000
STOP_WORDS = frozenset(
    "a an the is are was were be been to of for and or in on at by with from as it its "
    "my me i we you your can does do how what when which who under per much many".split())


def terms(text):
    return [t for t in re.findall(r"[a-z0-9]+", text.casefold()) if t not in STOP_WORDS]


def keyword_order(query, chunks):
    """Positions of chunks sharing a query term, best BM25 score first."""
    counts = [Counter(terms(chunk["text"])) for chunk in chunks]
    lengths = [sum(count.values()) for count in counts]
    average = max(sum(lengths) / max(len(chunks), 1), 1)
    wanted = sorted(set(terms(query)))
    frequency = {t: sum(t in count for count in counts) for t in wanted}
    idf = {t: math.log(1 + (len(chunks) - n + 0.5) / (n + 0.5)) for t, n in frequency.items()}
    scores = [
        sum(idf[t] * count[t] * (BM25_K1 + 1)
            / (count[t] + BM25_K1 * (1 - BM25_B + BM25_B * length / average))
            for t in wanted if count[t])
        for count, length in zip(counts, lengths)
    ]
    # Equal scores keep semantic order.
    return sorted((i for i, score in enumerate(scores) if score > 0),
                  key=lambda i: (-scores[i], i))


def retrieve_chunks(query, top_k=DEFAULT_TOP_K):
    """Return the first top_k passages of the fixed order described above."""
    # Invalid values go to retrieve_bge too, which owns input validation.
    if not isinstance(top_k, int) or isinstance(top_k, bool) or top_k <= SEMANTIC_HEAD:
        return retrieve_bge.retrieve_chunks(query, top_k=top_k)
    chunks = retrieve_bge.retrieve_chunks(query, top_k=ALL_PASSAGES)
    extra = [i for i in keyword_order(query, chunks) if i >= SEMANTIC_HEAD][:KEYWORD_EXTRA]
    chosen = set(extra)
    rest = [i for i in range(SEMANTIC_HEAD, len(chunks)) if i not in chosen]
    return chunks[:SEMANTIC_HEAD] + [chunks[i] for i in (extra + rest)[:top_k - SEMANTIC_HEAD]]
