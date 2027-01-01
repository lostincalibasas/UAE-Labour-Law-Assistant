"""Offline comparison of hybrid retrieval with and without local reranking. No APIs.

Settings, the pass rule and the choice between passing options are fixed here,
before scoring. Labels are read only after every ranking has been computed.
"""

import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import statistics
import subprocess
import sys
import tempfile
import time

from artifact_io import require_new_output, write_new_json
from index_integrity import digest, index_fingerprint, logical_differences
from index_isolation import install_chroma_guard, locked_snapshot, tree_hashes
from index_paths import PROTECTED_INDEX, disjoint, resolve_index_path

BASE = Path(__file__).resolve().parent
CHALLENGE = BASE / "tests/fixtures/phase42_challenge.json"
GENERAL = "Federal Decree-Law No. 33 of 2021"
SUITES = ("existing74", "challenge40")
RERANKERS = ("bge", "minilm")
TOP_NS = (5, 8, 10)
BASELINE = "hybrid20"
REFERENCE = "hybrid10"  # Same passages as BGE alone; shows what a plain cut does.
WATCH = ("Q004", "M01", "M02", "M03")
TOKENS_PER_CHARACTER = 0.3  # DeepSeek's published rule of thumb for English.
MINIMUM_TOKEN_SAVING = 0.25


def regime(document):
    return "general" if document == GENERAL else "domestic"


def covered_facts(case, chunks):
    """IDs of must_include facts whose whole quote is in the supplied passages.

    A quote split over consecutive chunks counts only if all of them are supplied.
    """
    from eval_answers import _merge, key, norm
    covered = []
    for number, fact in enumerate(case.get("must_include", [])):
        if not fact.get("quote"):
            continue
        quote, merged, previous = norm(fact["quote"]), "", None
        for chunk in sorted((c for c in chunks if key(c) == key(fact)), key=lambda c: c["chunk_id"]):
            body = norm(chunk["text"].split("\n", 1)[-1])
            merged = _merge(merged, body) if previous == chunk["chunk_id"] - 1 else body
            previous = chunk["chunk_id"]
            if quote in merged or quote in norm(chunk["text"]):
                covered.append(number)
                break
    return covered


def score_arm(case, chunks):
    from eval_answers import key, retrieval_metrics
    from evidence_citations import build_evidence
    from generate_answer import build_messages
    expected = {key(a) for a in case["expected_articles"]}
    traps = {key(a) for a in case.get("must_not_cite", [])}
    ranks = [i for i, c in enumerate(chunks, 1) if key(c) in expected]
    laws = {regime(document) for document, _ in expected}
    wrong = [i for i, c in enumerate(chunks, 1)
             if len(laws) == 1 and regime(c["source_document"]) not in laws]
    characters = sum(len(m["content"]) for m in build_messages(case["question"], build_evidence(chunks)))
    return {
        "metrics": retrieval_metrics(chunks, case["expected_articles"], len(chunks)) if expected else None,
        "expected_ranks": ranks,
        "missing_articles": sorted(f"{d} {a}" for d, a in expected - {key(c) for c in chunks}),
        "facts": covered_facts(case, chunks),
        "wrong_law_ranks": wrong,
        "wrong_law_above_correct": sum(not ranks or i < ranks[0] for i in wrong),
        "trap_passages": sum(key(c) in traps for c in chunks),
        "prompt_characters": characters,
        "passages": [[c["source_document"], c["article"], c["chunk_id"]] for c in chunks],
    }


def percentile95(values):
    return sorted(values)[math.ceil(0.95 * len(values)) - 1]


def summarize(rows):
    """Each row: id, quoted_facts and arms. Compares every arm with BASELINE."""
    report = {}
    for name in rows[0]["arms"]:
        arms = [(r["id"], r["arms"][name], r["arms"][BASELINE]) for r in rows]
        scored = [a for a in arms if a[1]["metrics"]]
        single = [a for a in scored if a[1]["single_regime"]]
        report[name] = {
            "scorable": len(scored),
            "hits": int(sum(a["metrics"]["hit"] for _, a, _ in scored)),
            "recall": statistics.mean(a["metrics"]["recall"] for _, a, _ in scored),
            "worse_hit_or_recall": [i for i, a, b in scored if a["metrics"]["hit"] < b["metrics"]["hit"]
                                    or a["metrics"]["recall"] < b["metrics"]["recall"]],
            "worse_first_rank": [i for i, a, b in scored if a["metrics"]["rr"] < b["metrics"]["rr"]],
            "quoted_facts": sum(r["quoted_facts"] for r in rows),
            "facts_covered": sum(len(a["facts"]) for _, a, _ in arms),
            "facts_lost": {i: lost for i, a, b in arms if (lost := sorted(set(b["facts"]) - set(a["facts"])))},
            "wrong_law_questions": len(single),
            "wrong_law_per_question": statistics.mean(len(a["wrong_law_ranks"]) for _, a, _ in single),
            "questions_wrong_law_above_correct": [i for i, a, _ in single if a["wrong_law_above_correct"]],
            "worse_wrong_law_above_correct": [i for i, a, b in single if a["wrong_law_above_correct"]
                                              > b["wrong_law_above_correct"]],
            "trap_passages": sum(a["trap_passages"] for _, a, _ in arms),
            "mean_prompt_characters": statistics.mean(a["prompt_characters"] for _, a, _ in arms),
            "mean_prompt_tokens_estimate": TOKENS_PER_CHARACTER * statistics.mean(
                a["prompt_characters"] for _, a, _ in arms),
        }
    return report


def offline_verdict(summaries, timing):
    """Offline half of the pass rule. Live answers and accepted time stay open."""
    verdicts = {}
    for reranker in RERANKERS:
        for n in TOP_NS:
            name = f"{reranker}{n}"
            saving = {s: 1 - summaries[s][name]["mean_prompt_characters"]
                      / summaries[s][BASELINE]["mean_prompt_characters"] for s in SUITES}
            checks = {
                "all_hits": all(summaries[s][name]["hits"] == summaries[s][name]["scorable"] for s in SUITES),
                "full_recall": all(summaries[s][name]["recall"] == 1 for s in SUITES),
                "no_facts_lost": all(not summaries[s][name]["facts_lost"] for s in SUITES),
                "clearly_fewer_tokens": all(v >= MINIMUM_TOKEN_SAVING for v in saving.values()),
            }
            verdicts[name] = {"checks": checks, "token_saving": saving, "offline_pass": all(checks.values())}
    passing = [n for n, v in verdicts.items() if v["offline_pass"]]
    size = {n: sum(summaries[s][n]["mean_prompt_characters"] for s in SUITES) for n in passing}
    best = min(passing, default=None, key=lambda n: (size[n], timing[n.rstrip("0123456789")]["median_ms"]))
    return {"options": verdicts, "best_passing": best,
            "selection_rule": "Fewest input characters, then lowest median added time."}


def load_cases():
    from eval_answers import load_eval_set
    return {"existing74": load_eval_set(),
            "challenge40": json.loads(CHALLENGE.read_text(encoding="utf-8"))["questions"]}


def worker(root):
    root = Path(root).resolve()
    manifest = json.loads((root / "source-baseline.json").read_text(encoding="utf-8"))
    target = root / "working"
    if not disjoint(root) or not disjoint(root, manifest["source"]) or tree_hashes(target) != manifest["hashes"]:
        raise RuntimeError("Unverified snapshot")
    os.environ.update(RAG_TEST_INDEX_ROOT=str(root), RAG_INDEX_PATH=str(target), HF_HUB_OFFLINE="1",
                      TRANSFORMERS_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1", TOKENIZERS_PARALLELISM="false")
    if resolve_index_path() != target:
        raise RuntimeError("Index path mismatch")
    opened = install_chroma_guard(target)
    import retrieve_bge
    import retrieve_hybrid
    import retrieve_rerank
    suites = load_cases()
    questions = [(s, c["id"], c["question"]) for s in SUITES for c in suites[s]]
    collection = retrieve_bge.get_collection()
    before = index_fingerprint(retrieve_bge.client)
    batch = collection.get(include=["documents", "metadatas"])
    exported = json.loads((BASE / "data/chunks.json").read_text(encoding="utf-8"))

    def identity(document, article, text):
        return document, article, text
    ids = {identity(c["source_document"], c["article"], c["text"]): c["chunk_id"] for c in exported}
    stored = {identity(m["source_document"], m["article"], t) for t, m in zip(batch["documents"], batch["metadatas"])}
    if len(ids) != len(exported) or stored != set(ids):
        raise RuntimeError("Stored passages do not match data/chunks.json")
    try:
        retrieve_hybrid.retrieve_chunks("warm-up question", top_k=retrieve_rerank.CANDIDATES)
        candidates, retrieval_ms = {}, []
        for suite, number, question in questions:
            start = time.perf_counter()
            chunks = retrieve_hybrid.retrieve_chunks(question, top_k=retrieve_rerank.CANDIDATES)
            retrieval_ms.append((time.perf_counter() - start) * 1000)
            candidates[suite, number] = [
                dict(c, chunk_id=ids[identity(c["source_document"], c["article"], c["text"])]) for c in chunks]
        after = index_fingerprint(retrieve_bge.client)
    finally:
        retrieve_bge.client.close()
        retrieve_bge.client = retrieve_bge.client_path = None
    retrieve_bge.get_collection()
    try:
        reopened = index_fingerprint(retrieve_bge.client)
    finally:
        retrieve_bge.client.close()

    # One model at a time so they never compete for the CPU.
    scores, timing = {}, {"hybrid_retrieval": {
        "median_ms": statistics.median(retrieval_ms), "p95_ms": percentile95(retrieval_ms)}}
    for name in RERANKERS:
        start = time.perf_counter()
        retrieve_rerank.get_reranker(name)
        load_seconds = time.perf_counter() - start
        first = questions[0]
        retrieve_rerank.score_passages(first[2], candidates[first[:2]], name)  # Warm-up, not timed.
        elapsed = []
        for suite, number, question in questions:
            start = time.perf_counter()
            scores[name, suite, number] = retrieve_rerank.score_passages(question, candidates[suite, number], name)
            elapsed.append((time.perf_counter() - start) * 1000)
        timing[name] = {"questions": len(elapsed), "median_ms": statistics.median(elapsed),
                        "p95_ms": percentile95(elapsed), "max_ms": max(elapsed), "model_load_seconds": load_seconds}
        retrieve_rerank._models.clear()

    # Rankings are final from here on; only now are answer keys used.
    results, summaries = {}, {}
    for suite in SUITES:
        rows = []
        for case in suites[suite]:
            pool = candidates[suite, case["id"]]
            arms = {BASELINE: pool, REFERENCE: pool[:10]}
            for name in RERANKERS:
                order = retrieve_rerank.ranked_positions(scores[name, suite, case["id"]])
                arms.update({f"{name}{n}": [pool[i] for i in order[:n]] for n in TOP_NS})
            single = len({regime(a["source_document"]) for a in case["expected_articles"]}) == 1
            rows.append({"id": case["id"], "category": case["category"],
                         "quoted_facts": sum(bool(f.get("quote")) for f in case.get("must_include", [])),
                         "scores": {n: scores[n, suite, case["id"]] for n in RERANKERS},
                         "arms": {n: score_arm(case, c) | {"single_regime": single} for n, c in arms.items()}})
        results[suite], summaries[suite] = rows, summarize(rows)
    files = ("retrieve_rerank.py", "retrieve_hybrid.py", "retrieve_bge.py", "generate_answer.py", "rerank_eval.py",
             "data/eval_set.json", "data/chunks.json", "tests/fixtures/phase42_challenge.json")
    write_new_json(root / "worker-results.json", {
        "api_requests": 0,
        "config": {"candidates": retrieve_rerank.CANDIDATES, "top_ns": TOP_NS, "models": retrieve_rerank.MODELS,
                   "max_length": retrieve_rerank.MAX_LENGTH, "tokens_per_character": TOKENS_PER_CHARACTER,
                   "minimum_token_saving": MINIMUM_TOKEN_SAVING},
        "timing": timing, "summaries": summaries, "verdict": offline_verdict(summaries, timing), "rows": results,
        "files_sha256": {f: hashlib.sha256((BASE / f).read_bytes()).hexdigest() for f in files},
        "index_logical_sha256": digest(before),
        "isolation": {"opened_paths": sorted(set(opened)), "snapshot_byte_match": True,
                      "logical_differences": logical_differences(before, after),
                      "reopen_differences": logical_differences(before, reopened)}})


def run(source, output):
    output, source = require_new_output(output), Path(source).resolve()
    if any(not disjoint(p, original) for p in (output, Path(tempfile.gettempdir()))
           for original in (PROTECTED_INDEX, source)):
        raise ValueError("Experiment storage must be outside the index")
    root = Path(tempfile.mkdtemp(prefix="compliance-rag-rerank-"))
    print(f"Isolated offline workspace: {root}", flush=True)
    result = {"status": "blocked", "workspace": str(root), "api_requests": 0}
    with locked_snapshot(source) as snapshot:
        before = snapshot.hashes()
        write_new_json(root / "source-baseline.json", {"source": str(source), "hashes": before})
        snapshot.copy_to(root / "working")
        try:
            process = subprocess.run([sys.executable, "-B", str(Path(__file__).resolve()), "--worker", str(root)],
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            if process.returncode:
                result["worker_exit"] = process.returncode
            else:
                result.update(json.loads((root / "worker-results.json").read_text(encoding="utf-8")))
                clean = not (result["isolation"]["logical_differences"] or result["isolation"]["reopen_differences"])
                result["status"] = "completed" if clean else "integrity_failure"
        finally:
            result["original_hashes_unchanged"] = snapshot.hashes() == before
        if not result["original_hashes_unchanged"]:
            result["status"] = "integrity_failure"
    write_new_json(output, result)
    print(f"Status: {result['status']}; original unchanged: {result['original_hashes_unchanged']}", flush=True)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--source-index", type=Path, default=PROTECTED_INDEX,
                        help="Index to lock and copy; it is never opened with Chroma")
    parser.add_argument("--worker", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.worker:
        try:
            worker(args.worker)
        except Exception as exc:
            write_new_json(args.worker / "failure.json", {
                "type": type(exc).__name__, "code": getattr(exc, "code", "experiment_failed"),
                "line": exc.__traceback__.tb_next.tb_lineno if exc.__traceback__.tb_next else None})
            raise SystemExit(2)
        return
    if not args.output:
        parser.error("--output is required")
    try:
        result = run(args.source_index, args.output)
    except (ValueError, RuntimeError, FileExistsError) as exc:
        parser.error(str(exc))
    if result["status"] != "completed":
        raise SystemExit(2)


if __name__ == "__main__":
    main()
