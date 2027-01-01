"""Linux container startup: sealed read-only export -> disposable guarded index."""

import json
import os
from pathlib import Path
import shutil
import sys
import tempfile

from deployment.snapshot import inspect_copy, inventory, verify_export
from index_isolation import install_chroma_guard, tree_hashes
from index_paths import disjoint

SNAPSHOT = Path("/snapshot")
RUNTIME = Path("/runtime")


def require_readonly_mount(path):
    # Windows sharing locks cannot protect a Linux client. The exported source
    # must instead be a Docker read-only mount, independent of UNIX permissions.
    if sys.platform != "linux" or not os.statvfs(path).f_flag & os.ST_RDONLY:
        raise ValueError("A Linux read-only snapshot mount is required")


def stage_runtime(snapshot=SNAPSHOT, runtime=RUNTIME):
    snapshot, runtime = Path(snapshot).absolute(), Path(runtime).absolute()
    require_readonly_mount(snapshot)
    if not disjoint(runtime, snapshot) or not disjoint(runtime):
        raise ValueError("Runtime overlaps protected storage")
    inventory(runtime)
    manifest = verify_export(snapshot)
    workspace = Path(tempfile.mkdtemp(prefix="rag-", dir=runtime))
    target = workspace / "working"
    shutil.copytree(snapshot / "index", target, copy_function=shutil.copyfile)
    # Verify copy bytes before ANY native database access; keep directories too.
    if (inventory(target) != (sorted(manifest["files"]), manifest["directories"])
            or tree_hashes(target) != manifest["files"]):
        raise ValueError("Runtime copy mismatch")
    verify_export(snapshot, expected=manifest)
    os.environ["RAG_TEST_INDEX_ROOT"] = str(workspace)
    os.environ["RAG_INDEX_PATH"] = str(target)
    install_chroma_guard(target)
    if inspect_copy(target) != manifest["logical"]:
        raise ValueError("Runtime logical contents differ from reviewed snapshot")
    verify_export(snapshot, expected=manifest)
    return target, manifest


def run():
    target, manifest = stage_runtime()
    try:
        import uvicorn
        # One process owns the guard and cached BGE model. No reload/workers.
        uvicorn.run("backend.main:app", host="0.0.0.0", port=8000, workers=1,
                    access_log=False, timeout_graceful_shutdown=40)
    finally:
        # Native shutdown writes can affect only this container's runtime copy.
        retrieval = sys.modules.get("retrieve_bge")
        if retrieval is not None and retrieval.client is not None:
            retrieval.client.close()
            retrieval.client = None
            retrieval.client_path = None
        verify_export(SNAPSHOT, expected=manifest)
        print(json.dumps({"event": "container_shutdown", "snapshot_unchanged": True}), flush=True)


def main():
    try:
        run()
    except Exception:
        print(json.dumps({"event": "container_startup_or_integrity_failure",
                          "action": "Check the isolated snapshot, read-only mount, permissions and pinned dependencies."}),
              file=sys.stderr, flush=True)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
