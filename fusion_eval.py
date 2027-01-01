"""Offline test of minilm as one ranking signal, from saved scores. No models, no APIs.

Four options, fixed before any result was seen:
    A. RRF (k=60) over the BGE, BM25 and minilm rankings; best 10.
    B. Top 4 BGE plus top 4 BM25, without duplicates, filled up to 10 in minilm order.
    C. A plus the scope articles, appended if not already included.
    D. B plus the scope articles, appended if not already included.

The saved file holds BGE ranks only for the 10 best BGE passages. Like any list
in RRF, a passage outside it gets no BGE contribution. rescuable() checks whether
any BGE ranks for the other passages could turn a failed question into a pass.
"""

import argparse
import hashlib
import json
from pathlib import Path

import rerank_eval as base
import retrieve_hybrid
from artifact_io import require_new_output, write_new_json
from retrieve_rerank import ranked_positions

RRF_K = 60
SIZE = 10
HEAD = 4
SCOPE = ((base.GENERAL, "Article 3"), ("Federal Decree-Law No. 9 of 2022", "Article 3"))
OPTIONS = ("A", "B", "C", "D")
SAVED_BGE = retrieve_hybrid.SEMANTIC_HEAD
# Inputs must be the ones the saved scores were computed from.
SAME_FILES = ("retrieve_hybrid.py", "data/eval_set.json", "data/chunks.json", "tests/fixtures/phase42_challenge.json")


def rrf(rankings):
    """Chunk IDs by summed 1/(k + rank). Ties keep the order of the first ranking seen."""
    scores = {}
    for ranking in rankings:
        for item, rank in ranking.items():
            scores[item] = scores.get(item, 0) + 1 / (RRF_K + rank)
    return sorted(scores, key=lambda item: -scores[item])


def rankings_for(pool, bm25, minilm_scores):
    """Ranks by chunk ID within the 20 candidates, from 1."""
    # With no keyword match the whole pool is in BGE order, so every rank is known.
    bge = {c: r for r, c in enumerate(pool[:SAVED_BGE] if bm25 else pool, 1)}
    keyword = {c: r for r, c in enumerate(bm25, 1) if c in set(pool)}
    minilm = {pool[i]: r for r, i in enumerate(ranked_positions(minilm_scores), 1)}
    return bge, keyword, minilm


def option_a(bge, keyword, minilm):
    return rrf((bge, keyword, minilm))[:SIZE]


def option_b(bge, keyword, minilm):
    first = [c for ranks in (bge, keyword) for c in sorted(ranks, key=ranks.get)[:HEAD]]
    return list(dict.fromkeys(first + sorted(minilm, key=minilm.get)))[:max(SIZE, len(set(first)))]


def with_scope(chosen, scope):
    return chosen + [c for c in scope if c not in chosen]


def keyword_ids(question, pool, chunks):
    """Full BM25 order. Ties keep semantic order where it is saved, as in production."""
    position = {c: i for i, c in enumerate(pool)}
    ordered = sorted(chunks, key=lambda c: position.get(c["chunk_id"], len(pool)))
    return [ordered[i]["chunk_id"] for i in retrieve_hybrid.keyword_order(question, ordered)]


def compact_characters(question, chunks):
    """Prompt size when each passage carries only its evidence ID and text."""
    from evidence_citations import build_evidence
    from generate_answer import build_messages
    evidence = [{"evidence_id": e["evidence_id"], "text": e["text"]} for e in build_evidence(chunks)]
    return sum(len(m["content"]) for m in build_messages(question, evidence))


def worse(arm, baseline):
    """What an option lost on one question, or an empty list."""
    lost = []
    if arm["metrics"]:
        lost += [name for name in ("hit", "recall") if arm["metrics"][name] < baseline["metrics"][name]]
    return lost + (["facts"] if set(baseline["facts"]) - set(arm["facts"]) else [])


def rescuable(case, ranks, pool, scope, by_id, baseline):
    """Could any BGE ranks for the unsaved passages make option A (or C) pass this question?

    Most favourable case: every needed unsaved passage gets the best free rank, 11,
    and the others get nothing.
    """
    from eval_answers import key
    needed = {key(a) for a in case["expected_articles"]} | {
        key(f) for f in case.get("must_include", []) if f.get("quote")}
    bge = dict(ranks[0])
    bge.update({c: SAVED_BGE + 1 for c in pool[SAVED_BGE:] if key(by_id[c]) in needed})
    chosen = with_scope(option_a(bge, *ranks[1:]), scope)
    return not worse(base.score_arm(case, [by_id[c] for c in chosen]), baseline)


def evaluate(saved):
    for name in SAME_FILES:
        if hashlib.sha256((base.BASE / name).read_bytes()).hexdigest() != saved["files_sha256"][name]:
            raise RuntimeError(f"{name} changed since the scores were saved")
    from eval_answers import key
    chunks = json.loads((base.BASE / "data/chunks.json").read_text(encoding="utf-8"))
    by_id = {c["chunk_id"]: c for c in chunks}
    scope = [c["chunk_id"] for article in SCOPE for c in chunks if (c["source_document"], c["article"]) == article]
    if {(by_id[c]["source_document"], by_id[c]["article"]) for c in scope} != set(SCOPE):
        raise RuntimeError("Scope articles not found")
    cases, summaries, rows, rescue = base.load_cases(), {}, {}, {"A": {}, "C": {}}
    for suite in base.SUITES:
        rows[suite] = []
        for case, old in zip(cases[suite], saved["rows"][suite], strict=True):
            if case["id"] != old["id"]:
                raise RuntimeError("Saved questions do not match")
            pool = [p[2] for p in old["arms"][base.BASELINE]["passages"]]
            bm25 = keyword_ids(case["question"], pool, chunks)
            extra = [c for c in bm25 if c not in pool[:SAVED_BGE]][:retrieve_hybrid.KEYWORD_EXTRA]
            if bm25 and extra != pool[SAVED_BGE:]:
                raise RuntimeError(f"BM25 does not reproduce the saved candidates for {case['id']}")
            ranks = rankings_for(pool, bm25, old["scores"]["minilm"])
            a, b = option_a(*ranks), option_b(*ranks)
            chosen = {base.BASELINE: pool, "A": a, "B": b, "C": with_scope(a, scope), "D": with_scope(b, scope)}
            arms = {}
            for name, ids in chosen.items():
                passages = [by_id[c] for c in ids]
                arms[name] = base.score_arm(case, passages) | {
                    "single_regime": old["arms"][base.BASELINE]["single_regime"],
                    "compact_characters": compact_characters(case["question"], passages)}
            if arms[base.BASELINE] != old["arms"][base.BASELINE] | {
                    "compact_characters": arms[base.BASELINE]["compact_characters"]}:
                raise RuntimeError(f"Baseline not reproduced for {case['id']}")
            for name in rescue:
                if worse(arms[name], arms[base.BASELINE]):
                    rescue[name][case["id"]] = rescuable(
                        case, ranks, pool, scope if name == "C" else [], by_id, arms[base.BASELINE])
            rows[suite].append({"id": case["id"], "arms": arms,
                                "quoted_facts": sum(bool(f.get("quote")) for f in case.get("must_include", []))})
        summaries[suite] = base.summarize(rows[suite])
        for name, summary in summaries[suite].items():
            sizes = [r["arms"][name]["compact_characters"] for r in rows[suite]]
            summary["mean_compact_tokens_estimate"] = base.TOKENS_PER_CHARACTER * sum(sizes) / len(sizes)
            summary["mean_passages"] = sum(len(r["arms"][name]["passages"]) for r in rows[suite]) / len(rows[suite])
            summary["worse"] = {r["id"]: lost for r in rows[suite]
                                if (lost := worse(r["arms"][name], r["arms"][base.BASELINE]))}
    verdict = {}
    for name in OPTIONS:
        parts = [summaries[s][name] for s in base.SUITES]
        whole = [summaries[s][base.BASELINE] for s in base.SUITES]
        checks = {"all_hits": all(p["hits"] == p["scorable"] for p in parts),
                  "full_recall": all(p["recall"] == 1 for p in parts),
                  "no_facts_lost": not any(p["facts_lost"] for p in parts),
                  "clearly_fewer_tokens": all(
                      1 - p["mean_prompt_characters"] / w["mean_prompt_characters"] >= base.MINIMUM_TOKEN_SAVING
                      for p, w in zip(parts, whole))}
        verdict[name] = {"checks": checks, "offline_pass": all(checks.values())}
    return {"api_requests": 0, "models_run": 0, "scope_chunks": scope, "summaries": summaries, "verdict": verdict,
            "failed_questions_any_bge_ranks_could_rescue": rescue, "rows": rows}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scores", type=Path, default=base.BASE / "runs/rerank-offline-01.json")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    output = require_new_output(args.output)
    raw = args.scores.read_bytes()
    result = evaluate(json.loads(raw))
    result["scores_sha256"] = hashlib.sha256(raw).hexdigest()
    write_new_json(output, result)
    print(json.dumps(result["verdict"], indent=1))


if __name__ == "__main__":
    main()
