# Evaluation details

[Back to the README](../README.md)

The answer keys were drafted by an LLM and have not been reviewed by a legal expert.

## Embedding model benchmark

The same 252 chunks and **15 answerable questions** were used to compare retrieval ranking. Five additional questions were marked out of scope and excluded from retrieval-hit metrics.

| Model | Hit@1 | Hit@5 | Hit@10 | MRR@10 |
| --- | ---: | ---: | ---: | ---: |
| `all-MiniLM-L6-v2` | 80.0% | 86.7% | 86.7% | 0.833 |
| `all-mpnet-base-v2` | 86.7% | 93.3% | 100.0% | 0.907 |
| **`BAAI/bge-base-en-v1.5`** | **93.3%** | **100.0%** | **100.0%** | **0.967** |

**Why BGE?** The baseline embedding model struggled with some rephrasings of resignation and probation questions. BGE retrieved the expected articles at rank #1 for both of those cases in this evaluation, without changing the original chunk set or adding hybrid search.

The BGE retriever uses normalized embeddings, a cosine-distance ChromaDB collection, and the query instruction:

```text
Represent this sentence for searching relevant passages:
```

These are results from a **small project-specific benchmark**, not evidence of general or production-level reliability. Raw embedding distances are not comparable across differently configured indexes.

## Keyword-supplemented retrieval

The app uses `retrieve_hybrid.py`: the 10 best BGE passages, then up to 10 BM25 keyword matches not already listed, then the remaining passages in BGE order. `top_k` (default **20**) takes the first N of that order, so `top_k=10` returns exactly the earlier BGE-only results. Keyword passages never displace semantic ones, and no law-regime filter is applied. The index does not need rebuilding.

Expected-article retrieval through the production code (hit = any expected article; recall = mean share found):

| Question set | BGE only, 10 passages | With keyword passages, 20 |
| --- | ---: | ---: |
| 74-question set (72 scorable) | 68/72, recall 93.1% | **72/72, recall 100%** |
| Phase 4.2 challenge set (16 scorable) | 13/16, recall 78.1% | **16/16, recall 100%** |

BGE alone at 20 passages reached 71/72 and 14/16. The recovered 74-question misses are Q027, Q041, Q068 and Q072. **These are development questions with unreviewed answer keys, not held-out validation**, and the method was chosen by comparing options on them. The model now receives about twice as much evidence text; the effect on generated answers has not been measured with live DeepSeek calls. Phase 4.x reports below describe the earlier BGE-only retriever, which `retrieve_bge.py` still provides unchanged.

## End-to-end evaluation

The results below are historical, from the original law/article string matcher. Evidence-ID validation now replaces that matcher; these files have not been overwritten or rescored. Run a new evaluation with a new `--output` path before comparing Phase 2 results.

Using BGE with top-10 retrieval:

| Check | Result |
| --- | ---: |
| Retrieval Hit@10 on answerable questions | **15/15 (100%)** |
| Expected article citation present | **15/15 (100%)** |
| Out-of-scope fallback responses | **5/5 with the revised prefix-based fallback check** |

The initial strict-exact-match fallback metric recorded **4/5**, because one otherwise appropriate fallback included an additional explanatory paragraph. The revised check accepts the standard fallback sentence at the beginning of an uncited answer. This is a **format/pattern check**, not a comprehensive test that the response contains no unsupported claims.

**Important limitations:** Answer correctness and citation faithfulness still require manual review against the source text. The evaluation set is small, and this prototype does not establish up-to-date legal coverage or production-ready abstention behavior.

## Evaluation commands

Use the controlled 74-question evaluator described below. It opens only a byte-verified, write-locked snapshot copy. The Phase 6 backend launcher also uses snapshot isolation, but direct calls to older generation/retrieval helpers are not an isolation workflow. The historical `evaluate.py` helper refuses retrieval outside a guarded snapshot worker. Its old saved 20-question scores are historical metadata/citation-presence measurements, not answer correctness.

All evaluation outputs use exclusive creation. Choose a new output filename for each run. The embedding comparison script still builds its own fresh isolated database; it is not part of Phase 4 and must not be run as an offline answer-quality check.

## Phase 4: controlled answer-quality evaluation

The existing `data/eval_set.json` contains **74 questions** (72 answerable, including two partial cases; two fully out of scope). Keys remain LLM-drafted and unreviewed. Q041 and Q068 are explicitly flagged for human scope review; their expected facts are unchanged.

```powershell
# Verify quotes without opening any index or making API calls.
python -B eval_answers.py verify-set

# Offline retrieval and deep diagnostics for Q027/Q041/Q068/Q072.
python -B eval_answers.py retrieval --ids all --diagnostics --output runs/retrieval-74q-NEW.json

# Plan a ten-question pilot. This command opens no index and makes no API calls.
python -B eval_answers.py answers --ids Q001 Q010 Q027 Q041 Q044 Q049 Q068 Q072 Q073 Q074 --generation-budget 10 --judge-budget 10 --dry-run --output runs/pilot-plan-NEW.json

# Recompute metrics from saved Phase 4 results with no retrieval/API calls.
python -B eval_answers.py report --input runs/retrieval-74q-NEW.json --output runs/report-NEW.json

# Review schema-valid automated judgments; human verdicts go to a separate file.
python -B eval_answers.py audit --input runs/answers-NEW.json --output runs/audit-NEW.json
```

`--ids` and `--output` are required for retrieval/answers; explicit `--ids all` selects the full set. API budgets default to zero and are independent. `--no-judge` requires a zero judge budget. **Only after separate approval**, removing `--dry-run` from a budgeted pilot command enables live generation and judging. The judge uses `JUDGE_API_KEY`, `JUDGE_MODEL`, and optional `JUDGE_BASE_URL`; choose an independent judge where practical. Both SDK clients disable retries. Budget counters increment immediately before request attempts, including failed requests; configuration failures do not consume a request. No automatic retry/resume is implemented.

The runner reuses Phase 3.5 Windows snapshot locks, complete byte verification, fresh worker processes, and the shared Chroma path guard. It holds source locks through evaluation, checks all collections' logical contents before/after and after reopen, and compares source hashes. Cache-only BGE query encoding is allowed; document embeddings are never rebuilt. Temporary workspaces are retained, including exclusive per-question checkpoints, source baseline, config, machine report and Markdown report. Failed workers retain completed checkpoints but do not produce a successful run. Close other index users before starting; lock conflicts fail closed.

Each question is retrieved exactly once. Captured evidence (IDs, exact text, document/article/filename) is reused for retrieval scoring, generation, citation validation and judging, with mutation checks. `--answer-k` defaults to 20, matching production. `--k` sets retrieval scoring cutoffs. With `--diagnostics`, the four misses use one deeper query (up to 252 passages), while generation still sees only `--answer-k`; diagnostic ranks are observational and may depend on query depth. Production retrieval and embeddings are unchanged.

Results record dataset/chunk/code hashes, logical and physical snapshot fingerprints, cached embedding revision when available, library versions, generation/judge prompts and configuration, evidence hashes, timings, and API attempt counts. Provider default generation temperature is explicitly recorded, not assumed deterministic. Results contain corpus excerpts for audit; console diagnostics do not print questions, passages or credentials.

The strict judge requires all fact and forbidden IDs exactly once, enumerated claim spans, valid evidence mappings, semantic support/contradiction verdicts, and wrong-law checks. Unknown IDs, malformed/truncated JSON, duplicate JSON keys, omissions, invalid types, or provider failures are **evaluation failures**, never passes. A known citation ID is only identity verification; automated semantic judgments remain separate in `judge`, with the production response's `claim_support` unchanged. Schema validation cannot prove that a judge found every uncited claim or reasoned correctly.

Reports provide explicit numerators and denominators, article-level retrieval metrics, correctness, fact coverage, claim faithfulness, citation semantic precision and coverage, wrong-law rates, abstention outcomes, and operational/evaluation failures. Missing judgments produce **N/A**, not a passing result or 0% accuracy. Retrieval misses are signals; a judge's evidence-sufficiency assessment supports attribution to retrieval/evidence versus generation. Exact fallback, citation rejection, unnecessary abstention and operational failure are separate outcomes. Review candidate IDs point to full captured evidence and claims in the saved run. Manual audits preserve automated judgments and save separate human verdicts; legacy judgments remain inspectable but are not used in Phase 4 metrics.

Compatibility: production `generate_answer(query, top_k=20)` keeps its signature for existing callers; keyword-only `evidence` and `before_request` enable controlled evaluation. New expanded CLI output is a versioned object with `config`, `fingerprints`, `rows`, `requests`, and `isolation`, replacing the historical list/dictionary layouts. Old outputs are never migrated or overwritten. `--limit` is replaced by explicit IDs in the controlled CLI; audit accepts both old lists and Phase 4 runs.

```powershell
python -B -m unittest discover -s tests -v
python -B check_chunks.py
python -B eval_answers.py verify-set
```

The dataset generator still refuses replacement of `data/eval_set.json`; candidate datasets require a new `--output` and are not automatically activated.

## Phase 4.1: evaluation reliability and offline retrieval experiments

Phase 4.1 changes evaluation tools only. Production BGE retrieval, generation, citation handling and the Streamlit application are unchanged. No new paid evaluation was run.

The three historical rejected judgments (Q044, Q049, Q073) contain only `judge_schema_invalid`; neither the saved run nor its temporary checkpoints retained the raw response or field-level error. Their exact violations are therefore **unknown**, and their outcomes remain unchanged. Future judge failures report safe field paths and error codes, response size/hash where available, and validator version 2. Duplicate keys, malformed JSON, non-finite numbers, incomplete IDs, altered claim quotes, citation mapping errors and inconsistent abstention grading remain failures, never silently repaired passes. Provider bodies, arbitrary extra keys and exception text are not copied into diagnostics.

The judge prompt now provides concrete JSON syntax, per-question required IDs, exact quote/citation instructions and an explicit safe-abstention rule. Correct safe abstention and required-fact coverage are separate measures; historical judgments are not recomputed. These prompt changes have regression coverage but have not been validated by another live API run.

```powershell
# New worksheet: original automated judgments and blank human-review fields.
python -B eval_review.py --input runs/phase4-live-pilot-01.json --output runs/manual-review-NEW.json --markdown reports/manual-review-NEW.md

# All 74 questions; cached BGE only, no generation/judge APIs or embedding rebuild.
python -B retrieval_experiments.py --output runs/retrieval-experiments-NEW.json

# Scoped follow-up using previously captured isolated candidates; no index opened.
python -B retrieval_experiments.py --replay-input runs/retrieval-experiments-NEW.json --output runs/scoped-replay-NEW.json
```

The experiment runner holds original-index write-denying locks, creates a complete verified copy and installs the existing Chroma path guard in a fresh worker. Query embeddings are computed once per question and reused for Top-10/20/50 searches, document filters and deeper diagnostics. No stored embeddings are recomputed. Existing results are refused as output destinations.

Experiments use explicit question wording for general/private-sector versus domestic-worker routing. The source mapping is based on the stored corpus: Law 33/2021 is general; Law 9/2022, Decision 106/2022 and Resolution 92/2022 concern domestic workers. Unspecified queries remain unfiltered. A fixed BM25/RRF reranker operates on existing candidates only; expected articles, question IDs, required facts and categories do not select retrieval behavior.

The initial trial was fixed before scoring. The scoped replay was an **adaptive development-set follow-up** after Q004 regressed under global reranking: it preserves baseline retrieval for queries without an explicit regime. Its latency is reconstructed from measured branch timings, not a new end-to-end timing run. Neither method has been promoted to production.

The lower-risk candidate is explicit metadata filtering: Hit@10 rose from 68/72 to 70/72 without Hit, recall or reciprocal-rank regressions at K=1/3/5/10. Scoped filtering plus reranking reached 72/72 and full expected-article recall at K=10, but worsened earlier ranks for Q049/Q053/Q054. Review the regression details and validate on held-out wording before considering promotion. Retrieval success does not establish legal correctness or answer quality.

See [Phase 4.1 report](../reports/phase41-report-01.md) and [manual-review worksheet](../reports/phase41-manual-review-01.md). Worksheet JSON contains exact captured evidence and separate pending human verdicts. Q041/Q068 expected facts remain unchanged and are flagged for scope review.

## Phase 4.2: conservative law-regime selection (experimental)

`regime_selector.py` accepts only a question string and source-document names from the isolated index. It has no access to evaluation IDs, expected articles, required facts, or answer keys. The reviewed catalog maps Law 33/2021 to the general regime and Law 9/2022, Decision 106/2022 and Resolution 92/2022 to the domestic regime. Unrecognized source metadata disables filtering until the catalog is reviewed.

Clear private-sector/general-law or domestic-worker signals can select a source filter. Explicit law references include the number and year; an article number alone is insufficient. Mixed signals preserve both regimes through an unfiltered baseline search. Uncertain, negated, changed-employment, quoted, instruction-like, out-of-jurisdiction and unsupported-language contexts default to no filter. No-filter means ordinary BGE retrieval, not a legal answer abstention.

Only exact catalog source names are inserted into the Chroma filter. User text is never used as a database expression. The selector does not infer legal applicability from retrieval similarity or use an LLM. This remains a conservative English heuristic, not a legal classifier.

```powershell
# Offline-only comparison: original BGE Top-10, Phase 4.1 filtering, proposed selector.
python -B phase42_eval.py --output runs/phase42-comparison-NEW.json
```

The runner uses the Phase 3.5 complete locked snapshot and Chroma path guard, cached BGE, unchanged query prefix/normalization and Top-10 cosine search. It does not rerank, combine lexical search, rebuild document embeddings or call a generator/judge. One query embedding is reused across comparison arms. Identical filters reuse the same measured query in the experiment; production caching is not introduced. Uncertain cases therefore retain the exact baseline candidates.

The 74-question suite remains unchanged. A separate frozen 40-question challenge fixture covers paraphrases, explicit document references, mixed regimes, ambiguous employment, negation, lexical decoys, instructions, quoted context, special jurisdictions and Arabic text. Its policy expectations and article anchors are locally authored and **not independently validated**; they are not proof of generalization or legal correctness. Routing completes before scoring can access any labels.

Reports separate article-level Hit/recall/MRR, per-case ranking regressions, provisional routing-policy agreement, unsafe filters, expected-source exclusion and timing. The benchmark verifies index integrity and stores code/dataset/catalog fingerprints. Human answer-key review for Q041/Q068 remains pending; Phase 4.1 worksheets and all historical results are preserved.

See [Phase 4.2 report](../reports/phase42-report-01.md). Neither selector nor benchmark is imported by the production application; production promotion still requires approval.

## Phase 4.3: independent review and production readiness

Independent validation is **pending**. No human judgments have been supplied, and the selector is not approved for production. Synthetic regression-test fixtures are not independent human results.

The blinded delivery folder is `review/phase43/`: 32 shuffled questions, entirely blank review fields, full neutral source PDFs, and the complete unranked corpus export. It contains no selector predictions, historical keys, per-question expected labels or baseline rankings. The reviewer must independently supply legislation, supporting articles and necessity, corpus availability, confidence, explanations and filtering judgments, and add at least ten independently authored Hnnn questions.

Give the reviewer only that folder. Keep `runs/phase43-private-manifest-01.json`, selector source, historic evaluation artifacts and administrator reports private until the submission is locked. The manifest freezes the selector/retriever/corpus and prospective acceptance criteria. Human independence is attested, not authenticated by software.

```powershell
# After an actual independent reviewer supplies completed-review.json:
python -B independent_review.py import --input review/phase43/completed-review.json --manifest runs/phase43-private-manifest-01.json --output runs/phase43-human-import-NEW.json

# Only complete reviewed imports can reach the guarded snapshot runner:
python -B independent_eval.py --input runs/phase43-human-import-NEW.json --output runs/phase43-independent-results-NEW.json
```

Blank/incomplete reviews are rejected before index access. Prepared questions cannot be edited, dropped or silently relabeled as reviewer-authored. No automatic label repair is performed. The offline comparison uses the original BGE Top-10 and frozen experimental filter only, with no reranking, hybrid retrieval, generation or API calls. Human labels enter scoring after routing. Captured evidence and automatic metrics remain separate from human judgments.

Promotion criteria include sufficient independent cases and coverage, zero harmful exclusion of reviewer-marked necessary evidence, zero incorrect forced filters, no per-case Hit/recall/MRR regressions, noninferior aggregate Hit/recall, prospective latency limits, and unchanged protected artifacts. A valid article ID alone does not prove claim support. Passing automated gates yields awaiting_manual_signoff, never production approval or deployment.

Q041/Q068 remain separate answer-key concerns; do not show their labeled review worksheet to the primary reviewer before the blinded submission is locked. See the administrator-only [validation procedure and checklist](../reports/phase43-validation-procedure-01.md), [separate key review](../reports/phase43-key-review-01.md), and [readiness assessment](../reports/phase43-readiness-01.md).
