# Local setup without Docker

[Back to the README](../README.md) · For Docker, see the [deployment guide](../deployment/README.md).

## Getting started (Windows / PowerShell)

### 1. Clone and install

```powershell
git clone https://github.com/lostincalibasas/UAE-Labour-Law-Assistant.git
cd UAE-Labour-Law-Assistant
python -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

The first run may download Sentence Transformers model weights from Hugging Face. A CPU is sufficient for this small corpus, though indexing may take some time.

### 2. Configure your DeepSeek API key

Create a local `.env` file in the repository root:

```dotenv
DEEPSEEK_API_KEY=your_deepseek_api_key_here
```

**Never commit this file or your real credentials.** `.env` is excluded through `.gitignore`.

### 3. Supply the source PDFs

Create `data/raw_docs/` and place the three input PDFs there, using these filenames:

```text
data/raw_docs/
├── Cabinet Decision No. 106 of 2022.pdf
├── Federal Decree-Law No. 33 of 2021.pdf
└── Federal Decree-Law No. 9 of 2022.pdf
```

The same three files are in `review/phase43/corpus/`, so you can copy them:

```powershell
New-Item -ItemType Directory -Force data/raw_docs
Copy-Item review/phase43/corpus/*.pdf data/raw_docs/
```

`data/raw_docs/`, the extracted text and the index are not committed to GitHub.

### 4. Extract and chunk the documents

Run commands from the repository root:

```powershell
python extract_text.py
python chunk_text.py
python check_chunks.py
```

This creates `data/extracted_text.json` and `data/chunks.json`.

### 5. Build the BGE index used by the app

On a fresh setup, build the selected BGE collection directly:

```powershell
python build_vector_store_bge.py
```

This creates `compliance_bge` using normalized BGE embeddings and cosine distance. If the collection already exists, the command leaves it unchanged. `--rebuild` deliberately replaces it; use that option only for an intentional rebuild after backing up the database.

The backend reuses `generate_answer.py` and its BGE retriever. Streamlit calls the backend over HTTP and does not import retrieval or generation. A MiniLM index and an embedding comparison run are **not required** to launch it. `build_vector_store.py` remains the legacy MiniLM builder and replaces its own collection when run. Existing installations should skip extraction and index building above.

Optional: compare all three models in a fresh benchmark database:

```powershell
python compare_embedding_models.py --output runs/embedding-comparison-01.json
```

The comparison never opens `data/chroma_db`. It builds MiniLM, MPNet, and BGE under a unique `data/benchmarks/` directory, or a new directory supplied with `--db-path`. Existing directories and paths overlapping the active database are refused. Collections use `benchmark_*` names and are never deleted or reused.

MiniLM is rebuilt from the same chunks with its original unnormalized embeddings and L2 distance; MPNet and BGE retain normalized embeddings and cosine distance. This costs an additional MiniLM embedding pass and may differ from historical scores if the old baseline was stale. Benchmark databases are retained for inspection, including after failed runs. They do not populate the app's BGE index.

### 6. Launch the app

From the repository root, activate the virtual environment in each terminal.
Close any process using the original index. Start the API in terminal one:

```powershell
python -B -m backend --port 8000
```

This Windows launcher reuses Phase 3.5 write-denying locks, copies the complete
index into a new temporary directory, verifies file hashes, and starts one
Uvicorn worker with the Chroma path guard. Source locks remain held until that
worker stops. No embeddings are rebuilt. The copy and shutdown integrity report
are retained under the printed temporary workspace. The launcher refuses active
writers, unsafe paths, unsupported locking platforms, or a changed copy.

The backend binds only to `127.0.0.1`. Keep the parent terminal open; stop with
Ctrl+C. Do not enable Uvicorn reload or multiple workers, which would bypass the
guard initialization. Plain `uvicorn backend.main:app` exposes liveness/docs but
intentionally returns unavailable for readiness and questions without the snapshot
guard. Never set a backend index path to the original directory.

Start Streamlit in terminal two:

```powershell
$env:RAG_API_BASE_URL = "http://127.0.0.1:8000"
streamlit run app.py
```

`RAG_API_BASE_URL` is read from the frontend process environment (default above),
not from `.env`. The backend loads `DEEPSEEK_API_KEY` from the environment or root
`.env` through the existing generation helper. Do not put keys in URLs.
`RAG_INDEX_PATH` and `RAG_TEST_INDEX_ROOT` are set by the isolated launcher and
must not be overridden. It also enables Hugging Face offline mode: BGE weights
must already be cached. Installing a fresh environment does not install weights.

The Streamlit HTTP client uses a 5-second connection timeout and 120-second
read/write timeout, with no automatic retries, redirects, or environment proxies.
A frontend timeout does not cancel work already running on the backend. The
existing DeepSeek timeout and zero-retry policy remain unchanged.

Example questions:

- How much notice must an employee give when resigning?
- I am on probation and want to join another company in the UAE. How much notice should I give?
- If I leave the UAE during probation, what notice is required?

### HTTP API (Phase 6)

| Endpoint | Response |
| --- | --- |
| `GET /health/live` | HTTP 200, `{"status":"alive"}`; no embeddings, index clients, or DeepSeek initialization |
| `GET /health/ready` | HTTP 200 `ready` or 503 `unavailable`, `scope: "local_configuration"`, safe `error` or null |
| `POST /api/v1/ask` | HTTP 200 for `ok` or `insufficient_evidence`; HTTP 503 for `operational_error`; HTTP 422 for invalid input |

Readiness checks the isolated-path guard, dependency availability, copied database
file readability and local API-key validation. It does not load BGE, open a Chroma
client, query a collection, authenticate with DeepSeek, or send a paid request.
It is a local preflight, **not** proof of upstream connectivity, available weights,
collection completeness or index integrity. Ask requests handle those failures
through the existing safe error catalog. Swagger UI is at
`http://127.0.0.1:8000/docs`; submitting an Ask request there invokes DeepSeek.

Request fields are `question` (strict nonblank string, at most 4,000 characters)
and optional `top_k` (strict integer 1–50, default 20). Extra fields are rejected;
callers cannot supply evidence or override citation validation.

```json
{"question":"How much notice must an employee give when resigning?","top_k":20}
```

The response uses exactly the structure in
[Evidence-bound citation responses](technical-details.md#evidence-bound-citation-responses), including `sources`, exact citation excerpts, `citation_validation`,
`claim_support` and safe error objects. Citation identity still does not establish
legal correctness or semantic claim support. HTTP validation errors omit submitted
values. Operational messages come only from the safe message catalog.

Modules: `backend/main.py` creates the ASGI app; `routes.py` defines endpoints;
`schemas.py` supplies shared contracts; `service.py` delegates to the existing
pipeline. `backend_client.py` is the frontend's HTTP adapter. Calls are serialized
inside this single-process prototype to protect lazy retriever initialization;
health endpoints stay independent. Experimental regime selection remains disabled.
There is no authentication, public deployment or reranking in this adapter. Keep
this development server on loopback. Optional Docker execution is documented in the
[deployment guide](../deployment/README.md); it uses a separate Linux startup guard.

### Offline backend and regression tests

```powershell
python -B -m unittest discover -s tests -p test_backend.py -v
python -B -m unittest discover -s tests -v
python -B -m pip check
```

Tests use mocked generation, in-process HTTP transports and temporary index
fixtures. They cover Streamlit → HTTP → FastAPI → pipeline integration without
paid API calls or opening the protected original index. Readiness intentionally
cannot prove live generation works; a live smoke test is a separate approved step.
