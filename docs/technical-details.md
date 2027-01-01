# Technical details

[Back to the README](../README.md)

## Corpus

The prototype processes three PDF files representing four logical sources:

| Source | Notes |
| --- | --- |
| Federal Decree-Law No. 33 of 2021 | General employment relations |
| Cabinet Resolution No. 92 of 2022 | Included within the supplied Federal Decree-Law No. 33 PDF and treated as a separate logical source |
| Federal Decree-Law No. 9 of 2022 | Domestic workers |
| Cabinet Decision No. 106 of 2022 | Executive regulations concerning domestic workers |

The current extraction/chunking workflow produces **252 chunks**. Chunking uses article boundaries where possible, with recursive splitting for longer sections. Each chunk retains a source document and article reference.

> **Document caveats:** Copies of the three PDFs are in `review/phase43/corpus/`, where they were added for the planned independent review. Check their provenance and legal currency before relying on them. Some supplied English texts carry translation caveats. Additionally, the source PDF for Federal Decree-Law No. 9 of 2022 repeats an “Article 17” label after Article 26; the chunking workflow normalizes that later occurrence to Article 27 for indexing. This is an indexing correction, not a claim that the PDF itself prints “Article 27.”

## Evidence-bound citation responses

Each retrieved passage receives a query-local ID (`E1`, `E2`, ...). DeepSeek receives JSON evidence with its ID, source document, article (or null), filename, and passage text. It is instructed to cite IDs immediately after factual legal claims. The resolver accepts only IDs from that query and derives citation metadata and excerpts directly from retrieval.

`generate_answer(query, top_k=20)` still returns `answer` and a deduplicated `sources` list of document/article labels. It also returns:

```json
{
  "status": "ok",
  "error": null,
  "answer": "A claim using the supplied evidence [E1].",
  "sources": ["Federal Decree-Law No. 33 of 2021 — Article 9"],
  "citations": [{
    "evidence_id": "E1",
    "source_document": "Federal Decree-Law No. 33 of 2021",
    "article": "Article 9",
    "filename": "Federal Decree-Law No. 33 of 2021.pdf",
    "excerpt": "The exact retrieved passage appears here."
  }],
  "citation_validation": {
    "status": "valid",
    "invalid_ids": [],
    "invalid_markers": []
  },
  "claim_support": "not_evaluated"
}
```

The example illustrates the response shape, not a legal answer. IDs are not stable across questions. Multiple passages from one article retain separate IDs/excerpts while the compatibility `sources` list deduplicates their labels.

Accepted syntax includes `[E1]`, `(E1)`, `[E1, E2]`, `[E1; E2]`, adjacent citations, lowercase IDs, and whitespace. Bare IDs, ranges, malformed markers, and unknown IDs are rejected. Law/article names alone are never verified citations.

An answer with any invalid reference or no evidence citations is replaced with the standard fallback and empty `sources`/`citations`. Empty usable evidence skips generation. A model response beginning with the fallback is normalized to that exact sentence. Validation statuses are `valid`, `no_evidence`, `insufficient_evidence`, `missing_citations`, or `invalid_citations`.

**Reference validation is not semantic verification.** A valid ID proves that a referenced passage was supplied, not that it supports the claim or that every claim has a citation. Streamlit displays the exact excerpts and explains this limitation. The separate answer judge/manual review remains responsible for assessing factual support; a hallucinated claim with a real ID is not automatically detected by the citation resolver.

## Operational resilience

Model loading, ChromaDB access, `.env` loading, and API client creation happen at request time. Importing the app does not require credentials, a reachable API, or an available model/index. BGE and the database client are initialized lazily for reuse, preserving the previous resource lifecycle; no answer cache is added.

Every generation response now includes a top-level `status` and `error`:

| Status | Meaning | UI behavior |
| --- | --- | --- |
| `ok` | Complete answer with known evidence references; semantic support remains unverified | Answer and referenced excerpts |
| `insufficient_evidence` | No usable evidence, model abstention, or missing/invalid citations | Standard evidence fallback |
| `operational_error` | Configuration, index, embedding, API, or response-format failure | Actionable error message; no legal answer |

Operational failures return `answer: ""`, empty `sources`/`citations`, `citation_validation.status: "not_evaluated"`, and an `error` object with `code`, `message`, and `retryable`. `retryable` is advisory; no automatic retry occurs. Existing `answer`/`sources` callers still receive those keys, but should check `status` to distinguish outages from legal abstention. Evaluations record operational errors separately and do not give them fallback credit or send them to the semantic answer judge.

Set `DEEPSEEK_API_KEY` in the project `.env` file or environment. Blank keys, common placeholders, whitespace, and non-printable/non-ASCII values are rejected locally; authentication and permissions are checked by DeepSeek. The API endpoint and model are `https://api.deepseek.com` and `deepseek-flash`, with thinking mode switched off in every request. Each request uses a **30-second SDK timeout** and **zero SDK retries**. This is an HTTP operation timeout, not an overall deadline covering model loading and retrieval. API clients are closed after each request.

Only a single assistant response with `finish_reason: "stop"` and nonempty text can reach evidence validation. Empty/malformed responses, tool calls, refusals, unknown finish reasons, and answers cut off by the token limit are withheld as operational failures. A truncated answer containing valid evidence IDs is still rejected.

Retrieval checks for an existing `chroma.sqlite3` before opening storage, uses `get_collection`, and validates migrations instead of applying them. Missing/empty collections are operational failures; empty collections never issue an `n_results=0` query. No index is created, rebuilt, or repaired automatically. **Migration validation is not read-only storage:** opening/querying/closing a persistent Chroma client can change its physical files. Use the isolation command below for verification. A schema mismatch requires a compatible environment or deliberate maintenance outside the request path. BGE model, query prefix, normalization, ranking, and top-K behavior remain unchanged.

The `compliance_rag` Python logger emits JSON warning events with only `event`, `stage`, `code`, and `retryable`. Application logs omit exception text, credentials, prompts, passages, provider bodies, and personal data. No log files or additional services are configured.

Live API compatibility, latency, and answer quality are not established by mocked regression tests. Establish isolation with the command below before adding any live API smoke checks. Streamlit now calls the isolated Phase 6 backend over HTTP; it never opens an index. Direct generation/retrieval scripts still default to the original index and must not be used as read-only verification commands.

## Safe index isolation and integrity verification (Windows)

Close Streamlit and other processes using the index, then run:

```powershell
.\venv\Scripts\python.exe -B verify_index.py
# Optional new report destination; existing files are refused:
.\venv\Scripts\python.exe -B verify_index.py --output runs/index-integrity-01.json
```

This command makes **zero API calls** and never opens ChromaDB on the source index. It computes one query embedding with the already cached BGE model; it does not rebuild stored embeddings. Model downloads are disabled in its worker processes.

1. Acquire Windows read handles denying write/delete sharing on SQLite first, then every index file. Active writer handles cause immediate refusal. Inventory checks reject links, reparse points, and file additions/removals. No unchecked-copy fallback is used. Close index users and retry if the command cannot establish a quiescent snapshot.
2. Record the current SHA-256 baseline and copy the **complete** directory (including any SQLite sidecars and all segment files) to separate `reference` and `working` directories under a fresh system-temporary workspace. Verify both copies byte-for-byte before starting Chroma. Files are copied, never hardlinked.
3. Keep the source locked throughout verification. Launch fresh worker processes so no client initialized against the original can be reused. Each worker allows Chroma's shared storage initializer to open only its designated copy, catching even a hardcoded original path or a previously imported client alias.
4. Compare collection names/counts, sorted stored chunk IDs, exact document text, canonical metadata, and embedding dimensions/values. Embedding hashes use exact returned numeric values encoded as little-endian float64, without rounding. Per-record fingerprints identify differing IDs. Run BGE retrieval through the evaluation wrapper on the working copy, then close/reopen and compare again.
5. Verify source hashes against the baseline while locks are still held. Preserve all reports and copies for inspection. The command neither repairs nor deletes anything, including its temporary workspace after failure.

The printed workspace contains `source-baseline.json`, `reference-logical.json`, `working-logical.json`, and `report.json`. The source baseline is the **current** state, including the three files that changed during the earlier smoke test. Comparisons through byte-identical copies establish equivalence with that snapshot; they cannot determine whether the earlier incident changed historical logical content. Hash changes alone do not establish corruption.

`RAG_INDEX_PATH` is resolved at call time by the active BGE retriever. Isolated workers also set `RAG_TEST_INDEX_ROOT`; missing, original, unrelated, and path-alias destinations are refused. A stale client for another path is rejected without closing it, because closing it might write that original index. The legacy MiniLM scripts honor the isolated path when imported in these fresh workers and use `get_collection`, not `get_or_create_collection`. Do not configure an already-running app as a substitute for the guarded worker workflow.

Why physical files may change: the installed Chroma Rust adapter passes a persistent directory and SQLite URL to native bindings. `migrations="validate"` selects migration validation; it supplies no filesystem read-only flag. Startup/query/shutdown can therefore perform persistence work. Lazy log replay or HNSW flushing is a possible explanation for the observed SQLite/HNSW changes, but the exact native write sequence from the earlier incident has not been traced. The verifier treats physical byte stability and logical content equivalence as separate checks.

Limitations: the snapshot lock implementation currently requires Windows and fails closed elsewhere. The storage guard uses a private Chroma initializer, so review it after upgrading Chroma. Normal application access to the original index remains writable. Temporary copies consume disk space and are intentionally retained. Live generation/UI smoke testing is a separate, later step within the guarded isolation workflow.

## Repository layout

```text
├── app.py                         # Streamlit interface
├── extract_text.py                # PDF text extraction
├── chunk_text.py                  # Article-aware chunking
├── check_chunks.py                # Corpus/chunk coverage checks
├── build_vector_store.py          # Original MiniLM vector index
├── retrieve.py                    # Original retriever
├── retrieve_bge.py                # BGE semantic retriever
├── retrieve_hybrid.py             # Production retriever: BGE + BM25 keyword passages
├── generate_answer.py             # DeepSeek grounded generation
├── compare_embedding_models.py    # MiniLM / MPNet / BGE benchmark
├── evaluate.py                    # Retrieval and generation evaluation
├── rag_evaluation_20_questions.json
├── requirements.txt
└── data/                           # PDFs, generated chunks and indexes are local
```

Additional backup/experimental scripts may be present from earlier development iterations.

## Next improvements

- **Manually verify legal answers** and cited clauses against primary documents.
- **Test generalization** on more questions, paraphrases, and adversarial/out-of-scope prompts.
- **Calibrate abstention/relevance handling** for BGE cosine distances; do not reuse a MiniLM distance threshold blindly.
- **Measure answer quality live** with the 20-passage hybrid evidence, against the earlier 10-question pilot.
- **Consolidate configuration and setup** so a fresh clone can build the selected index through a single documented command.
