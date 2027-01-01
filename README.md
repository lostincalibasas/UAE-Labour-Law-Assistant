# UAE Labour Law Assistant

## What it does

Ask a question about UAE labour law in plain English, and the app finds the most relevant passages in English versions of four UAE legal texts. It then uses an AI model (DeepSeek) to write an answer from those passages and shows the law articles it cites.

Built with Python, FastAPI, Streamlit, ChromaDB, BGE embeddings, BM25 keyword search, DeepSeek and Docker. [Run it with Docker](#run-it-with-docker).

This is a portfolio project. **It isn't legal advice, and it isn't ready for production.**

![App answer about probation notice, with the cited law article shown below](docs/images/app-answer.png)

## Main results

| Question set | Semantic search only (10 passages) | Hybrid search (20 passages) |
| --- | ---: | ---: |
| Main set | 68/72 | **72/72** |
| Challenge set | 13/16 | **16/16** |

**What the numbers mean:** for how many questions a right law article was among the passages found. They measure search, not whether the final answers are correct.

**How it works:** hybrid search adds keyword matches to the 10 best matches by meaning. Part of the gain comes from reading more passages: semantic search alone with 20 passages scored 71/72 and 14/16.

**Limits of this test:**

- I also used these questions to choose the search method, so this isn't an independent test.
- The answer keys were drafted by an AI model and haven't been reviewed by a legal expert.
- I haven't measured how hybrid search changes the quality of the final answers.

## What I tested and rejected

I tried to send the AI model fewer passages without losing the right articles:

- **Six reranker setups:** two models that re-sort the passages, each keeping the best 5, 8 or 10.
- **Four mixed setups:** combinations of semantic search, keyword search and a reranker.

All ten used fewer tokens (about 40% to 70% fewer, estimated), but every one lost needed articles. I didn't ship them.

Read the [reranker and mixed-setup report](https://github.com/lostincalibasas/UAE-Labour-Law-Assistant/blob/feature/reranker/reports/rerank-fusion-offline-01.md) on the `feature/reranker` branch.

## Run it with Docker

You need Windows, Docker Desktop (Linux containers), Python 3.14 and a DeepSeek API key. Python is used once, to build the search index.

**1. Get the code and build the index** (PowerShell)

```powershell
git clone https://github.com/lostincalibasas/UAE-Labour-Law-Assistant.git
cd UAE-Labour-Law-Assistant
python -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt

New-Item -ItemType Directory -Force data/raw_docs
Copy-Item review/phase43/corpus/*.pdf data/raw_docs/
python extract_text.py
python chunk_text.py
python build_vector_store_bge.py
python -B prepare_docker_index.py --output .docker-data/snapshot-01
```

**2. Add your settings.** Copy `.env.example` to `.env`. Set `DEEPSEEK_API_KEY` to your key and `RAG_DOCKER_SNAPSHOT` to the full path of `.docker-data/snapshot-01`, using forward slashes.

**3. Download the search model once, then start the app**

```powershell
docker compose build
docker compose run --rm -e HF_HUB_OFFLINE=0 backend python -c "from sentence_transformers import SentenceTransformer; SentenceTransformer('BAAI/bge-base-en-v1.5')"
docker compose up
```

Open <http://127.0.0.1:8501>. Each question you ask can incur a small DeepSeek charge. For help, see the [deployment guide](deployment/README.md).

## Architecture

```mermaid
flowchart TD
    A[UAE labour-law PDFs] --> B[PDF text extraction]
    B --> C[Article-aware text chunking]
    C --> D[252 indexed chunks]
    D --> E[BGE document embeddings]
    E --> F[(ChromaDB: compliance_bge)]
    Q[Streamlit user question] --> API[FastAPI POST /api/v1/ask]
    API --> G[BGE query embedding]
    G --> F
    F --> H[10 best semantic passages + up to 10 BM25 keyword passages]
    H --> I[Grounded DeepSeek answer generation]
    API --> I
    I --> R[API response with evidence citations]
    R --> J[Streamlit answer and citations]
```

## Tech stack

| Layer | Technology |
| --- | --- |
| Interface | Streamlit |
| Backend | FastAPI + Uvicorn, shared Pydantic HTTP contracts |
| Language | Python |
| PDF extraction | pypdf |
| Chunking | Article-aware processing + LangChain text splitters |
| Embeddings | Sentence Transformers (MiniLM, MPNet, BGE benchmarked) |
| Vector storage | ChromaDB (local persistent index) |
| Generation | DeepSeek via the OpenAI-compatible Python client |
| Evaluation | Fixed JSON question set + Python scripts |

## Known limits

- **Small, unreviewed tests.** No legal expert has checked the answer keys or the answers.
- **Citations can still mislead.** The app checks that each cited passage was really retrieved, not that it supports the claim.
- **The law may have changed.** The app only knows the supplied English texts, some of which are unofficial translations.
- **Local use only.** There is no login, HTTPS or load testing. Docker was tested on one Windows computer.

Always check current official sources or ask a qualified professional.

## Sources

The three law PDFs were downloaded from the [UAE Ministry of Human Resources and Emiratisation website](https://www.mohre.gov.ae/en/laws-and-regulations/laws.aspx) (mohre.gov.ae). They are English translations, and at least one says it isn't an official translation. For real decisions, use the current official sources. This project isn't affiliated with or endorsed by the ministry.

## More documentation

- [Local setup without Docker, and the HTTP API](docs/setup.md)
- [Evaluation details and all test phases](docs/evaluation.md)
- [Technical details: documents, citations, error handling, index safety, code layout](docs/technical-details.md)
- [Docker deployment guide](deployment/README.md)
