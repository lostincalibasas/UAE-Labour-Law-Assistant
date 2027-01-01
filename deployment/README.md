# Local Docker deployment (Phase 7)

Compose runs two services. Streamlit calls `http://backend:8000` over the private
Compose network. Only the backend has ML dependencies, an isolated index, a model
cache and DeepSeek configuration. Host ports bind only to `127.0.0.1`.

**Status:** built and tested on one Windows 11 computer with Docker Desktop. This is
a local development setup and is **not ready for production**: it has no
authentication, HTTPS or load testing.

## What was tested

Tested on 1 January 2027 with Docker Engine 29.9.3, Linux containers on amd64:

- Both images build, and `pip check` passes in each.
- Neither image contains a `.env` file, a project API key, index data or model weights.
- The container smoke test passes: startup, health checks and frontend-to-backend
  connection.
- Liveness, readiness and the Streamlit health check return HTTP 200.
- The read-only export passes the startup checks on Linux, including the comparison
  of its contents with the manifest.
- With the model cached and offline mode on, a search inside the backend container
  returns 20 passages from the 252 in the index. This check did not call DeepSeek.
- One question asked in the browser returned a correct answer and citation.
- After `docker compose down` and `docker compose up -d`, both services become
  healthy again and the cached model still loads offline.

Not tested: other computers or operating systems, ARM images, several users at once,
long running periods, or answer quality beyond that one question.

## Prerequisites

Install/start Docker Desktop with WSL 2 and **Linux containers**, including Compose
v2. Follow the [Windows installation guide](https://docs.docker.com/desktop/setup/install/windows-install/)
and [WSL instructions](https://docs.docker.com/desktop/features/wsl/). Check
`docker version` and `docker compose version`. Stop local Phase 6 servers to free
ports 8000 and 8501. Allow several GB for images and cached model weights.

The host exporter requires Windows Python and the existing pinned Chroma 1.5.9
environment. Do not run it inside Linux/WSL or substitute an ordinary directory
copy. Builds require registry access; initial model-cache preparation needs Hugging
Face access. No model download or paid API request happens during image build.

Both images use CPython 3.14.7 slim Bookworm pinned by digest. Compose targets
`linux/amd64`; ARM-native images are not validated. The dependency files contain
102 backend and 42 frontend pins derived from the existing environment using Linux
platform markers. The backend selects `torch==2.14.1+cpu` from the
[official CPU wheel index](https://download.pytorch.org/whl/cpu/torch/), keeping the
existing PyTorch release without CUDA packages. The frontend includes no PyTorch,
Chroma, Sentence Transformers or DeepSeek SDK. Both image builds run `pip check`.
All pinned Linux packages installed in the tested build. The OpenMP system package
comes from Debian; these pins do not promise byte-identical rebuilds forever.

## Prepare the isolated export

Close all applications using the original index. In Windows PowerShell, from the
repository root with the project virtual environment activated:

```powershell
python -B prepare_docker_index.py --output .docker-data/snapshot-01
```

Use a **new** directory each time. If `snapshot-01` exists, reuse that verified
export or choose `snapshot-02`. Failed exports are retained without a valid seal;
correct the problem and choose a new path, never overwrite or repair the export.

The exporter holds write/delete-denying handles on every original index file,
copies the complete directory, including SQLite/WAL files and vector segments,
and verifies hashes. It opens Chroma only on a **second temporary copy** in a fresh
guarded process. It checks collection names/counts, IDs, document/metadata hashes,
embedding dimensions/values and collection metadata. The manifest is written only
after inspection succeeds and original hashes still match. There is no retrieval
query, BGE load, embedding rebuild or paid API call.

The resulting export contains only `index/` and `manifest.json`. Compose mounts
this export at `/snapshot`, read-only, with `create_host_path: false`. It never
mounts the original. Linux startup requires a read-only filesystem flag, validates
the complete inventory and hashes, then copies into fresh writable
`/runtime/rag-*/working` storage. Before serving requests it verifies the copied
bytes, rechecks the source, installs the shared Chroma SDK path guard, and compares
the runtime logical fingerprint to the manifest. The BGE model and generation
client remain lazy; only the disposable database undergoes startup inspection.

Chroma can modify the disposable runtime bytes, not the export or original.
Runtime storage is tmpfs with a 1 GiB limit. **Known issue:** the backend should
recheck the export on shutdown and log `snapshot_unchanged: true`, but in testing it
exited with code 143 before that check ran. The read-only mount still prevents
writes, and the export was verified unchanged from Windows afterwards.

Do not edit exports on the host while containers use them. Hashes detect accidental
changes; the manifest is not a signature against a malicious host rewriting both
manifest and files. Never mount a running index, the repository root, or
`data/chroma_db`. A bare original directory lacks the required export structure
and is refused, even if accidentally selected.

## Environment variables

Keep the existing `.env`. Add missing entries from `.env.example` manually; do not
copy the example over an existing credential file.

| Variable | Use |
| --- | --- |
| `DEEPSEEK_API_KEY` | Required by Compose; backend only. Local placeholder checks remain enabled. Never place a real key in a Dockerfile, build argument or URL. |
| `RAG_DOCKER_SNAPSHOT` | Required absolute host path to the **export directory**, using forward slashes on Windows. No default points at the original. |
| `HF_HUB_OFFLINE` | Backend; defaults to `1`. Use `0` for an explicit model download. |
| `RAG_API_BASE_URL` | Frontend; Compose fixes this to `http://backend:8000`. |

Set the export path without editing `.env`:

```powershell
$env:RAG_DOCKER_SNAPSHOT = (Resolve-Path .docker-data/snapshot-01).Path.Replace('\', '/')
docker compose config --quiet
```

Use `config --quiet`; plain `config` can print resolved secrets. Compose reads
host `.env` for interpolation, but does not mount it or include it in build
contexts. Container environment credentials remain visible to authorized local
Docker administrators; this is local deployment, not cloud secret management.

## Build, cache the model and launch

The named `model-cache` volume retains Hugging Face files across restarts and
ordinary `docker compose down`. It is owned by the image's UID 10001 user.
Warm it explicitly on first installation:

```powershell
docker compose build
docker compose run --rm -e HF_HUB_OFFLINE=0 backend python -c "from sentence_transformers import SentenceTransformer; SentenceTransformer('BAAI/bge-base-en-v1.5')"
docker compose up --build
```

With the export and cache prepared, the final command launches the whole app.
Warming downloads existing model weights/configuration; it does not compute corpus
embeddings, modify the export or contact DeepSeek. Weights are never baked into an
image. Readiness does not load BGE, so an empty cache can leave readiness green but
make Ask fail safely with `embedding_unavailable`.

- Streamlit: `http://127.0.0.1:8501`
- Swagger: `http://127.0.0.1:8000/docs`
- Liveness: `http://127.0.0.1:8000/health/live`
- Readiness: `http://127.0.0.1:8000/health/ready`

**Submitting a question in Streamlit or Swagger can incur DeepSeek charges.**
Startup, health checks, model warming and the smoke test below do not.

One backend Uvicorn worker listens on `0.0.0.0:8000` inside the container. Streamlit
listens on `0.0.0.0:8501` and initially waits for backend readiness. Later backend
failures use the existing frontend error handling. Readiness remains a local
configuration check, not remote authentication, model-cache or answer-quality
verification. Evidence IDs do not prove semantic claim support.

Inspect logs and stop cleanly:

```powershell
docker compose ps
docker compose logs --tail 100 backend frontend
docker compose down --timeout 60
```

Both services run as UID/GID 10001 with read-only root filesystems, dropped
capabilities and an init process for signals. They retry process failures at most
three times; health-check failures alone do not restart a process. Backend shutdown
has 60 seconds, including a 40-second Uvicorn grace period. The source export and
model cache remain. Do not use `down -v` unless deliberately removing the cache.

## Tests

```powershell
python -B -m unittest discover -s tests -v
python -B -m pip check
```

To run the actual Docker smoke test after Docker and the export are available:

```powershell
$env:RAG_RUN_DOCKER_TESTS = '1'
python -B -m unittest discover -s tests -p test_docker_live.py -v
Remove-Item Env:RAG_RUN_DOCKER_TESTS
```

It builds a uniquely named Compose project, starts both services, checks host
health endpoints and frontend-to-backend DNS/HTTP connectivity, verifies export
hashes, and stops only that test project. It substitutes a nonfunctional test key
and never calls `/api/v1/ask`. Ports 8000/8501 must be free. Its named cache volume
is retained, not deleted. Image builds can take several minutes. This check proves
startup/connectivity only; citation/status compatibility uses offline mocked HTTP
tests. It does not independently establish live generation or browser rendering.

## Troubleshooting

| Symptom | Action |
| --- | --- |
| Docker missing or daemon unavailable | Install/start Docker Desktop; select Linux containers and check WSL integration. |
| Missing Compose variable | Set the snapshot path and backend key in the host environment or `.env`; do not publish resolved values. |
| Host export refused | Close index users, use Windows Python with pinned Chroma, normal permissions and a new path. Do not bypass locking. |
| Missing/mutable/mismatched snapshot | Check the prepared bundle and read-only bind. Prepare a new export if needed; never edit hashes or select the original. |
| Native SQLite/HNSW incompatibility on Linux | Startup fails closed. Investigate the pinned runtime using copies; never rebuild or migrate the original to work around it. |
| Backend unhealthy / frontend waiting | Inspect safe logs and `/health/ready`; correct key/configuration. Readiness makes no paid request. |
| Missing BGE cache | Run the model-warming command. Offline mode is the default and images contain no weights. |
| Cache permissions | Use the fresh named volume owned by UID 10001; do not replace it with a root-owned/host cache without checking access. |
| Runtime out of space | Review the tmpfs limit and Docker memory; deliberately increase it for a larger verified corpus. |
| Port conflict | Stop the prior local service; do not expose ports on all host interfaces as a workaround. |
| Pinned Linux package cannot resolve | Retain pins and review the specific package failure. The pins installed in the tested build; do not silently upgrade Chroma or change the protected index. |

Local Python uses `python -m backend` and Windows source locks for the server's
lifetime. Docker uses a previously sealed export, Linux read-only mount and
startup byte/logical checks. Neither promotes regime filtering, changes generation,
adds public authentication, or deploys to a cloud service.

References: [Compose services](https://docs.docker.com/reference/compose-file/services/),
[build-context rules](https://docs.docker.com/build/concepts/context/),
[official Python image](https://hub.docker.com/_/python).
