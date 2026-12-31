"""Export a new Docker snapshot under Windows write-denying locks; never overwrite."""

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from artifact_io import require_new_output, write_new_json
from deployment.snapshot import CHROMA_VERSION, COLLECTION, FORMAT, MODEL, inventory, verify_export
from index_isolation import locked_snapshot
from index_paths import PROTECTED_INDEX, disjoint

ROOT = Path(__file__).resolve().parent


def prepare(output, source=PROTECTED_INDEX):
    output, source = Path(output).absolute(), Path(source).absolute()
    require_new_output(output)
    if not disjoint(output, source) or not disjoint(output):
        raise ValueError("Export must be outside protected storage")
    # Validate ancestors before mkdir; do not follow a link into protected files.
    for parent in output.parents:
        if parent.exists():
            if parent.is_symlink() or getattr(parent.lstat(), "st_file_attributes", 0) & 0x400:
                raise ValueError("Unsafe export location")
    temporary_base = Path(tempfile.gettempdir()).resolve()
    if not disjoint(temporary_base, source) or not disjoint(temporary_base):
        raise ValueError("Unsafe inspection location")
    with locked_snapshot(source) as snapshot:
        before = snapshot.hashes()
        output.mkdir(parents=True, exist_ok=False)
        snapshot.copy_to(output / "index")
        # Chroma sees a second disposable copy; it never opens the exported seal.
        with tempfile.TemporaryDirectory(prefix="rag-docker-inspect-", dir=temporary_base) as scratch:
            scratch = Path(scratch)
            snapshot.copy_to(scratch / "working")
            inventory(scratch / "working")
            result = subprocess.run([
                sys.executable, "-B", "-m", "deployment.snapshot", "--inspect",
                str(scratch / "working"), "--output", str(scratch / "logical.json"),
            ], cwd=ROOT, capture_output=True, env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
            if result.returncode:
                raise RuntimeError("Isolated Chroma inspection failed; export is not sealed")
            logical = json.loads((scratch / "logical.json").read_text(encoding="utf-8"))
        if snapshot.hashes() != before:
            raise RuntimeError("Original index changed; export is not sealed")
        write_new_json(output / "manifest.json", {
            "format": FORMAT, "files": before, "directories": snapshot.directories,
            "logical": logical, "collection": COLLECTION, "model": MODEL,
            "chromadb_version": CHROMA_VERSION, "original_unchanged": True,
        })
        verify_export(output)
        if snapshot.hashes() != before:
            raise RuntimeError("Original index integrity check failed")
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True,
                        help="New export directory outside protected storage")
    args = parser.parse_args()
    try:
        output = prepare(args.output)
    except Exception:
        print("Snapshot export failed. Close index users, check dependencies and permissions, and choose a new output directory.",
              file=sys.stderr)
        return 2
    print(f"Verified isolated Docker snapshot: {output}")
    print("Original hashes unchanged. Set RAG_DOCKER_SNAPSHOT to this directory; never to data/chroma_db.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
