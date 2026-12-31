"""Verify sealed, complete snapshot exports and inspect disposable copies only."""

import argparse
import importlib.metadata
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat

from artifact_io import write_new_json
from index_integrity import index_fingerprint
from index_isolation import install_chroma_guard, tree_hashes
from index_paths import disjoint

FORMAT = "compliance-rag-docker-snapshot-v1"
COLLECTION = "compliance_bge"
MODEL = "BAAI/bge-base-en-v1.5"
CHROMA_VERSION = "1.5.9"


def inventory(path):
    """Reject links, reparse points, hardlinks and special files on both platforms."""
    path = Path(path).absolute()
    for entry in (path, *path.parents):
        if entry.is_symlink() or (entry.exists() and getattr(entry.lstat(), "st_file_attributes", 0) & 0x400):
            raise ValueError("Snapshot links are not permitted")
    if not path.is_dir():
        raise ValueError("Missing snapshot directory")
    files, directories = [], []
    for parent, dirs, names in os.walk(path, followlinks=False):
        for name in dirs + names:
            entry = Path(parent) / name
            info = entry.lstat()
            if (entry.is_symlink() or getattr(info, "st_file_attributes", 0) & 0x400
                    or not (stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode))):
                raise ValueError("Unsafe snapshot entry")
            if stat.S_ISREG(info.st_mode) and info.st_nlink != 1:
                raise ValueError("Snapshot hardlinks are not permitted")
            (directories if name in dirs else files).append(entry.relative_to(path).as_posix())
    return sorted(files), sorted(directories)


def no_duplicate_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate manifest key")
        result[key] = value
    return result


def valid_relative(name):
    if not isinstance(name, str) or not name or "\\" in name or ":" in name:
        return False
    path = PurePosixPath(name)
    return bool(path.parts) and not path.is_absolute() and name == path.as_posix() and all(p not in {".", ".."} for p in path.parts)


def verify_export(root, expected=None):
    """No Chroma or SQLite clients. A manifest is an integrity seal, not a signature."""
    root = Path(root).absolute()
    inventory(root)
    if not disjoint(root) or {p.name for p in root.iterdir()} != {"index", "manifest.json"}:
        raise ValueError("Invalid snapshot bundle")
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"),
                          object_pairs_hook=no_duplicate_keys,
                          parse_constant=lambda value: (_ for _ in ()).throw(ValueError("Non-finite JSON")))
    required = {"format", "files", "directories", "logical", "collection", "model",
                "chromadb_version", "original_unchanged"}
    if (not isinstance(manifest, dict) or set(manifest) != required
            or manifest["format"] != FORMAT or manifest["collection"] != COLLECTION
            or manifest["model"] != MODEL or manifest["chromadb_version"] != CHROMA_VERSION
            or manifest["original_unchanged"] is not True):
        raise ValueError("Invalid snapshot manifest")
    files, directories = manifest["files"], manifest["directories"]
    if (not isinstance(files, dict) or "chroma.sqlite3" not in files
            or not all(valid_relative(n) and isinstance(h, str) and re.fullmatch(r"[0-9a-f]{64}", h)
                       for n, h in files.items())
            or not isinstance(directories, list) or not all(valid_relative(n) for n in directories)
            or directories != sorted(set(directories))):
        raise ValueError("Invalid snapshot inventory")
    check_logical(manifest["logical"])
    if (inventory(root / "index") != (sorted(files), directories)
            or tree_hashes(root / "index") != files
            or (expected is not None and manifest != expected)):
        raise ValueError("Snapshot integrity mismatch")
    return manifest


def check_logical(logical):
    if not isinstance(logical, dict) or not isinstance(logical.get(COLLECTION), dict):
        raise ValueError("Required BGE collection missing")
    entry = logical[COLLECTION]
    if (type(entry.get("count")) is not int or entry["count"] <= 0
            or entry.get("dimensions") != [768]):
        raise ValueError("Empty or incompatible BGE collection")


def inspect_copy(target):
    """Called only after the shared SDK guard permits this disposable path."""
    from index_isolation import require_isolated_index
    from index_paths import resolve_index_path
    require_isolated_index()
    if Path(target).resolve() != resolve_index_path():
        raise ValueError("Unexpected inspection path")
    if importlib.metadata.version("chromadb") != CHROMA_VERSION:
        raise ValueError("Chroma version differs from snapshot contract")
    import chromadb
    from chromadb.config import Settings
    with chromadb.PersistentClient(path=str(target), settings=Settings(
            migrations="validate", anonymized_telemetry=False)) as client:
        logical = index_fingerprint(client)
    check_logical(logical)
    return logical


def inspection_worker(target, output):
    target = Path(target).resolve()
    if target.name != "working" or not disjoint(target.parent):
        raise ValueError("Inspection needs an isolated working copy")
    inventory(target)
    os.environ["RAG_TEST_INDEX_ROOT"] = str(target.parent)
    os.environ["RAG_INDEX_PATH"] = str(target)
    install_chroma_guard(target)
    write_new_json(output, inspect_copy(target))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inspect", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        inspection_worker(args.inspect, args.output)
    except Exception:
        print("Snapshot inspection failed; no source index was opened.")
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
