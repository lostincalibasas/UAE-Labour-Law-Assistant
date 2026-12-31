# Phase 7 implementation and validation report

Implemented on `feature/docker-deployment`. No branch switches, commits, pushes,
merges, index rebuilds, production retrieval changes or paid API requests.

## Files added or changed

- `Dockerfile.backend`, `Dockerfile.frontend`, `compose.yaml`: separate non-root
  services, pinned Python image, Linux amd64 runtime, loopback host ports,
  health checks, readiness dependency, bounded restart policy and graceful shutdown.
- `.dockerignore`: explicit build-context allowlist excludes credentials, Git,
  virtual environments, all source indexes, snapshots and historical results.
- `.env.example`, `.gitignore`: safe variable template and ignored local exports;
  existing `.env` was not read, printed, rewritten or mounted.
- `deployment/requirements/backend.txt`, `frontend.txt`: 102/42 pinned runtime
  dependencies. CPU PyTorch uses the existing 2.14.1 release; frontend excludes ML.
  Original `requirements.txt` and the installed environment are unchanged.
- `prepare_docker_index.py`: Windows locked export, native inspection exclusively
  through a second isolated copy, non-overwriting manifest, original hash checks.
- `deployment/snapshot.py`: shared strict manifest/inventory verification and
  guarded logical inspection. Rejects incomplete exports, links, hardlinks,
  incompatible/empty BGE collections, wrong Chroma versions and changed content.
- `backend/container.py`: Linux read-only-mount requirement, independent writable
  runtime copy, byte/logical verification, SDK path guard and single-worker Uvicorn.
- `tests/test_docker.py`, `tests/test_docker_live.py`: offline coverage and an
  opt-in actual-container smoke test that never submits a legal question.
- `README.md`, `deployment/README.md`: setup, commands, model-cache preparation,
  health semantics, safety constraints, troubleshooting and execution limitations.

## Executed checks

**213 tests passed, 0 failed, 1 skipped**: all 188 existing tests plus 25 new
offline tests passed. The actual-container smoke test was skipped because Docker
is not installed and it was not opted into. Two initial temporary-fixture tests
were corrected to keep their source and inspection directories disjoint; the
production snapshot refusal remained unchanged.

The suite checks Compose structure, required interpolation variables, internal
frontend URL, read-only mounts, isolated writable runtime, image copy allowlists,
dependency pins, malformed/tampered exports, native-access guards, hash preservation,
safe startup errors, single-worker binding, health and API response compatibility.
Existing HTTP tests cover backend unavailability, exact citation rendering and
Streamlit-to-FastAPI calls using mocks. No browser UI session was run.

`pip check` found no broken requirements in the existing host environment.
`git diff --check` passed. Docker Compose parser validation and Linux dependency
installation were not run: YAML/static tests do not replace an actual build.

The real host export command completed successfully:

```powershell
python -B prepare_docker_index.py --output .docker-data/snapshot-01
```

The protected original was read only through write-denying snapshot handles.
Native Chroma opened a separate temporary copy, never the original or sealed
export. The export has 25 index files and preserves all three existing collections:

| Collection | Chunks | Embedding dimensions |
| --- | ---: | ---: |
| compliance_bge | 252 | 768 |
| compliance_docs | 252 | 384 |
| compliance_mpnet | 252 | 768 |

Manifest fingerprints cover names, counts, IDs, documents, metadata, dimensions
and exact returned embedding values. The container will compare its Linux runtime
copy against these fingerprints before starting the API. That Linux comparison
has **not yet executed** here.

All **36 protected artifacts** are unchanged. All historical outputs/review
materials and frozen application files match the pre-work baseline: **92 files
checked, zero changed**. Evidence: `runs/phase7-baseline-01.json` and
`runs/phase7-integrity-01.json`. New files do not replace previous reports.

## Remaining limits and next step

Docker CLI/Desktop are unavailable, so **neither image was built and neither
container was executed**. Actual Linux read-only mount flags, native index
compatibility, non-root volume ownership, Linux wheel resolution, real Compose
networking and signal handling remain runtime checks. The code fails closed on
index/mount/version/logical mismatches instead of opening the original.

The prepared export is ready for the documented Docker smoke test after Docker
Desktop is installed. It uses a dummy key, verifies both health endpoints and
frontend-to-backend HTTP connectivity, and makes no Ask/DeepSeek request. Use
`deployment/README.md` for commands. A later paid answer-quality smoke test still
needs separate approval.

The model cache is persistent and excluded from images. Explicit model warming
needs network access; readiness does not check cached weights or remote credentials.
The existing model identifier/revision behavior remains unchanged. Base images and
Python package versions are pinned, but Debian system package updates and model
repository contents are not claimed to be immutable or fully reproducible forever.

The source export is mounted read-only; it must also remain unchanged on the host.
Its manifest detects accidental changes but is not a signature against a malicious
host. Graceful shutdown verifies the seal; forced termination cannot produce that
last report. The original index is never mounted at all. Runtime tmpfs is limited
to 1 GiB; larger future corpora require deliberate resource review.

This remains local development deployment with one backend worker and no public
authentication, cloud hosting or CI/CD. Experimental regime selection is unchanged
and disabled. Valid citations still do not establish semantic claim support.
