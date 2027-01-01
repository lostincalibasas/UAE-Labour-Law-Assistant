"""Offline container contracts and isolation tests; optional Docker smoke is separate."""

import ast
import copy
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import yaml
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

from backend import container
from backend.main import create_app
from backend import service
from deployment import snapshot
from index_isolation import tree_hashes
from index_paths import PROTECTED_INDEX
import prepare_docker_index

ROOT = Path(__file__).resolve().parents[1]
LOGICAL = {"compliance_bge": {"count": 2, "dimensions": [768], "records": {"chunk-1": {}}}}


def make_bundle(root):
    index = root / "index"
    index.mkdir(parents=True)
    (index / "chroma.sqlite3").write_bytes(b"Synthetic SQLite fixture, never native-opened")
    (index / "segment").mkdir()
    (index / "segment" / "vectors.bin").write_bytes(b"Synthetic vectors")
    (index / "empty").mkdir()
    manifest = {"format": snapshot.FORMAT, "files": tree_hashes(index),
                "directories": snapshot.inventory(index)[1], "logical": copy.deepcopy(LOGICAL),
                "collection": snapshot.COLLECTION, "model": snapshot.MODEL,
                "chromadb_version": snapshot.CHROMA_VERSION, "original_unchanged": True}
    (root / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return manifest


class ExportTests(unittest.TestCase):
    def setUp(self):
        self.temp = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(self.temp)
        self.bundle = self.root / "bundle"
        self.manifest = make_bundle(self.bundle)
        self.scratch = self.root / "scratch"
        self.scratch.mkdir()

    def test_verified_bundle_preserves_exact_files_and_empty_directories(self):
        before = tree_hashes(self.bundle)
        self.assertEqual(snapshot.verify_export(self.bundle), self.manifest)
        self.assertEqual(tree_hashes(self.bundle), before)

    def test_missing_changed_added_or_removed_snapshot_files_refused(self):
        (self.bundle / "index" / "chroma.sqlite3").write_bytes(b"changed")
        with self.assertRaises(ValueError):
            snapshot.verify_export(self.bundle)
        (self.bundle / "index" / "unexpected").write_bytes(b"added")
        with self.assertRaises(ValueError):
            snapshot.verify_export(self.bundle)
        with self.assertRaises(ValueError):
            snapshot.verify_export(self.root / "missing")

    def test_manifest_schema_versions_duplicates_and_missing_bge_refused(self):
        cases = [{**self.manifest, "format": "unknown"}, {**self.manifest, "original_unchanged": False},
                 {**self.manifest, "chromadb_version": "different"}, {**self.manifest, "logical": {}},
                 {**self.manifest, "logical": {"compliance_bge": {"count": 0, "dimensions": [768]}}}]
        for item in cases:
            (self.bundle / "manifest.json").write_text(json.dumps(item))
            with self.assertRaises(ValueError):
                snapshot.verify_export(self.bundle)
        (self.bundle / "manifest.json").write_text('{"format":"one","format":"two"}')
        with self.assertRaises(ValueError):
            snapshot.verify_export(self.bundle)

    def test_path_traversal_and_nonrelative_inventory_refused(self):
        for name in ("../original", "/absolute", "C:/original", "a\\b", "a/../b", "", ".", "./x"):
            with self.subTest(name=name):
                self.assertFalse(snapshot.valid_relative(name))
        self.assertTrue(snapshot.valid_relative("segment/data.bin"))

    def test_hardlinked_snapshot_file_refused(self):
        os.link(self.bundle / "index" / "chroma.sqlite3", self.root / "alias")
        with self.assertRaises(ValueError):
            snapshot.verify_export(self.bundle)

    def test_changed_manifest_cannot_replace_expected_seal(self):
        changed = copy.deepcopy(self.manifest)
        changed["logical"]["compliance_bge"]["count"] = 3
        (self.bundle / "manifest.json").write_text(json.dumps(changed))
        with self.assertRaises(ValueError):
            snapshot.verify_export(self.bundle, expected=self.manifest)

    @unittest.skipUnless(os.name == "nt", "Host export intentionally uses Windows locks")
    def test_host_export_inspects_only_copy_and_preserves_source(self):
        source = self.bundle / "index"
        before = tree_hashes(source)
        output = self.root / "export"
        def inspect(command, **kwargs):
            target = Path(command[command.index("--inspect") + 1])
            report = Path(command[command.index("--output") + 1])
            self.assertNotEqual(target, source)
            self.assertEqual(tree_hashes(target), before)
            with self.assertRaises(OSError):
                (source / "chroma.sqlite3").write_bytes(b"blocked")
            (target / "chroma.sqlite3").write_bytes(b"Chroma is allowed to change the disposable copy")
            report.write_text(json.dumps(LOGICAL))
            return SimpleNamespace(returncode=0)
        with patch.object(prepare_docker_index.tempfile, "gettempdir", return_value=str(self.scratch)), \
             patch.object(prepare_docker_index.subprocess, "run", side_effect=inspect):
            prepare_docker_index.prepare(output, source)
        self.assertEqual(snapshot.verify_export(output)["files"], before)
        self.assertEqual(tree_hashes(source), before)
        with self.assertRaises(FileExistsError):
            prepare_docker_index.prepare(output, source)

    @unittest.skipUnless(os.name == "nt", "Host export intentionally uses Windows locks")
    def test_failed_native_inspection_does_not_create_a_valid_seal(self):
        output = self.root / "failed-export"
        before = tree_hashes(self.bundle / "index")
        with patch.object(prepare_docker_index.tempfile, "gettempdir", return_value=str(self.scratch)), \
             patch.object(prepare_docker_index.subprocess, "run", return_value=SimpleNamespace(returncode=2)):
            with self.assertRaises(RuntimeError):
                prepare_docker_index.prepare(output, self.bundle / "index")
        self.assertFalse((output / "manifest.json").exists())
        self.assertEqual(tree_hashes(self.bundle / "index"), before)

    def test_export_into_original_is_rejected_before_snapshot_open(self):
        with patch.object(prepare_docker_index, "locked_snapshot") as lock:
            with self.assertRaises(ValueError):
                prepare_docker_index.prepare(PROTECTED_INDEX / "unsafe-export")
            lock.assert_not_called()


class ContainerIsolationTests(unittest.TestCase):
    def setUp(self):
        self.temp = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(self.temp)
        self.bundle = self.root / "bundle"
        self.runtime = self.root / "runtime"
        self.runtime.mkdir()
        self.manifest = make_bundle(self.bundle)
        self.enterContext(patch.dict(os.environ))

    def test_only_new_writable_runtime_copy_is_guarded_and_native_opened(self):
        before = tree_hashes(self.bundle)
        def inspect(target):
            self.assertEqual(tree_hashes(target), self.manifest["files"])
            self.assertEqual(Path(os.environ["RAG_INDEX_PATH"]), target)
            self.assertEqual(target.name, "working")
            self.assertNotEqual(target, self.bundle / "index")
            self.assertFalse(os.path.samefile(target / "chroma.sqlite3", self.bundle / "index" / "chroma.sqlite3"))
            (target / "chroma.sqlite3").write_bytes(b"runtime Chroma initialization changed bytes")
            return copy.deepcopy(LOGICAL)
        with patch.object(container, "require_readonly_mount"), \
             patch.object(container, "install_chroma_guard") as guard, \
             patch.object(container, "inspect_copy", side_effect=inspect):
            target, manifest = container.stage_runtime(self.bundle, self.runtime)
        guard.assert_called_once_with(target)
        self.assertEqual(manifest, self.manifest)
        self.assertEqual(tree_hashes(self.bundle), before)

    def test_readonly_filesystem_flag_is_mandatory_not_just_permissions(self):
        with patch.object(container.sys, "platform", "linux"), \
             patch.object(container.os, "ST_RDONLY", 1, create=True), \
             patch.object(container.os, "statvfs", create=True) as flags:
            flags.return_value.f_flag = 0
            with self.assertRaises(ValueError):
                container.require_readonly_mount(self.bundle)
            flags.return_value.f_flag = 1
            container.require_readonly_mount(self.bundle)
        with patch.object(container.sys, "platform", "win32"):
            with self.assertRaises(ValueError):
                container.require_readonly_mount(self.bundle)

    def test_bad_mount_or_bundle_prevents_guard_and_native_access(self):
        for bad_mount in (True, False):
            with patch.object(container, "require_readonly_mount",
                              side_effect=ValueError("not readonly") if bad_mount else None), \
                 patch.object(container, "install_chroma_guard") as guard, \
                 patch.object(container, "inspect_copy") as inspect:
                with self.assertRaises(ValueError):
                    container.stage_runtime(self.root / "missing", self.runtime)
                guard.assert_not_called()
                inspect.assert_not_called()

    def test_overlapping_runtime_refused(self):
        with patch.object(container, "require_readonly_mount"), \
             patch.object(container.tempfile, "mkdtemp") as create:
            with self.assertRaises(ValueError):
                container.stage_runtime(self.bundle, self.bundle / "runtime")
            create.assert_not_called()

    def test_changed_copy_or_logical_mismatch_prevents_server_start(self):
        with patch.object(container, "require_readonly_mount"), \
             patch.object(container, "install_chroma_guard"), \
             patch.object(container, "inspect_copy", return_value={}), patch("uvicorn.run") as server:
            with self.assertRaises(ValueError):
                container.stage_runtime(self.bundle, self.runtime)
            server.assert_not_called()
        with patch.object(container, "require_readonly_mount"), \
             patch.object(container, "tree_hashes", return_value={}), \
             patch.object(container, "install_chroma_guard") as guard:
            with self.assertRaises(ValueError):
                container.stage_runtime(self.bundle, self.runtime)
            guard.assert_not_called()

    def test_manifest_changes_during_copy_are_detected(self):
        real_copy = container.shutil.copytree
        def mutate(*args, **kwargs):
            result = real_copy(*args, **kwargs)
            (self.bundle / "index" / "chroma.sqlite3").write_bytes(b"host changed mount source")
            return result
        with patch.object(container, "require_readonly_mount"), \
             patch.object(container.shutil, "copytree", side_effect=mutate), \
             patch.object(container, "install_chroma_guard") as guard:
            with self.assertRaises(ValueError):
                container.stage_runtime(self.bundle, self.runtime)
            guard.assert_not_called()

    def test_container_server_is_single_worker_and_rechecks_seal_on_shutdown(self):
        with patch.object(container, "stage_runtime", return_value=(self.runtime, self.manifest)), \
             patch.object(container, "verify_export") as verify, \
             patch("uvicorn.run") as server, patch.dict(sys.modules, {"retrieve_bge": None}):
            container.run()
        self.assertEqual(server.call_args.kwargs["host"], "0.0.0.0")
        self.assertEqual(server.call_args.kwargs["workers"], 1)
        self.assertFalse(server.call_args.kwargs["access_log"])
        verify.assert_called_once_with(container.SNAPSHOT, expected=self.manifest)

    def test_startup_error_is_sanitized(self):
        with patch.object(container, "run", side_effect=RuntimeError("secret-do-not-log")), \
             patch("builtins.print") as log:
            self.assertEqual(container.main(), 2)
        self.assertNotIn("secret-do-not-log", str(log.call_args))

    def test_container_api_contract_and_health_without_paid_requests(self):
        from fastapi.testclient import TestClient
        from evidence_citations import build_evidence, resolve_answer
        response = resolve_answer("Synthetic claim [E1].", build_evidence([
            {"text": "Synthetic excerpt", "source_document": "Fixture law", "article": "Article 1"}]))
        with TestClient(create_app()) as http, \
             patch.object(service, "isolated_path", return_value=self.runtime), \
             patch("generate_answer.generate_answer", return_value=response) as generate:
            self.assertEqual(http.get("/health/live").json(), {"status": "alive"})
            result = http.post("/api/v1/ask", json={"question": "Synthetic fixture question"})
            self.assertEqual(result.json(), response)
            generate.assert_called_once()


class DockerConfigTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.compose = yaml.safe_load((ROOT / "compose.yaml").read_text())

    def test_two_services_loopback_ports_and_internal_http(self):
        services = self.compose["services"]
        self.assertEqual(set(services), {"backend", "frontend"})
        self.assertEqual(services["backend"]["ports"], ["127.0.0.1:8000:8000"])
        self.assertEqual(services["frontend"]["ports"], ["127.0.0.1:8501:8501"])
        self.assertEqual(services["frontend"]["environment"]["RAG_API_BASE_URL"], "http://backend:8000")
        self.assertEqual(services["frontend"]["depends_on"]["backend"]["condition"], "service_healthy")

    def test_only_readonly_export_is_bound_and_runtime_is_disposable(self):
        services = self.compose["services"]
        binds = [v for v in services["backend"]["volumes"] if v["type"] == "bind"]
        self.assertEqual(len(binds), 1)
        self.assertEqual(binds[0]["target"], "/snapshot")
        self.assertTrue(binds[0]["read_only"])
        self.assertFalse(binds[0]["bind"]["create_host_path"])
        self.assertIn("${RAG_DOCKER_SNAPSHOT:?", binds[0]["source"])
        self.assertNotIn("volumes", services["frontend"])
        self.assertTrue(any(p.startswith("/runtime:rw,") for p in services["backend"]["tmpfs"]))

    def test_missing_variables_rejected_by_compose_and_secret_not_sent_to_frontend(self):
        env = self.compose["services"]["backend"]["environment"]
        self.assertIn("${DEEPSEEK_API_KEY:?", env["DEEPSEEK_API_KEY"])
        self.assertNotIn("DEEPSEEK_API_KEY", self.compose["services"]["frontend"]["environment"])

    def test_healthchecks_shutdown_restart_and_nonroot_images(self):
        for role, service_config in self.compose["services"].items():
            self.assertTrue(service_config["init"])
            self.assertTrue(service_config["read_only"])
            self.assertEqual(service_config["restart"], "on-failure:3")
            self.assertIn("stop_grace_period", service_config)
            self.assertEqual(service_config["healthcheck"]["test"][0], "CMD")
            dockerfile = (ROOT / f"Dockerfile.{role}").read_text()
            self.assertIn("USER 10001:10001", dockerfile)
            self.assertIn("@sha256:", dockerfile.splitlines()[0])
            self.assertNotIn("COPY . ", dockerfile)
        self.assertIn("/health/ready", self.compose["services"]["backend"]["healthcheck"]["test"][-1])

    def test_frontend_does_not_include_backend_services_or_models(self):
        text = (ROOT / "Dockerfile.frontend").read_text()
        self.assertIn("--server.address=0.0.0.0", text)
        self.assertNotIn("retrieve_bge.py", text)
        self.assertNotIn("generate_answer.py", text)
        pins = (ROOT / "deployment/requirements/frontend.txt").read_text()
        for name in ("torch==", "chromadb==", "sentence-transformers==", "openai=="):
            self.assertNotIn(name, pins)

    def test_all_dependency_versions_pinned_and_match_existing_environment(self):
        original = {}
        for line in (ROOT / "requirements.txt").read_text(encoding="utf-16").splitlines():
            if "==" in line:
                name, version = line.split("==")
                original[canonicalize_name(name)] = version
        for role in ("backend", "frontend"):
            for line in (ROOT / "deployment/requirements" / f"{role}.txt").read_text().splitlines():
                if not line or line.startswith(("#", "--")):
                    continue
                requirement = Requirement(line)
                expected = original[canonicalize_name(requirement.name)]
                if requirement.name == "torch":
                    expected += "+cpu"
                self.assertEqual(str(requirement.specifier), "==" + expected)

    def test_images_contain_every_local_module_they_import(self):
        allowed = {line[1:] for line in (ROOT / ".dockerignore").read_text().splitlines() if line.startswith("!")}
        for role in ("backend", "frontend"):
            copied = {name for line in (ROOT / f"Dockerfile.{role}").read_text().splitlines()
                      if line.startswith("COPY ") for name in line.split()[1:-1]}
            self.assertLessEqual(copied, allowed, role)
            for name in (n for n in copied if n.endswith(".py")):
                for node in ast.walk(ast.parse((ROOT / name).read_text(encoding="utf-8"))):
                    if isinstance(node, ast.Import):
                        modules = [alias.name for alias in node.names]
                    elif isinstance(node, ast.ImportFrom) and node.module:
                        modules = [node.module] + [f"{node.module}.{alias.name}" for alias in node.names]
                    else:
                        continue
                    for module in modules:
                        path = module.replace(".", "/") + ".py"
                        if (ROOT / path).is_file():
                            self.assertIn(path, copied, f"{role} image: {name} imports {module}")

    def test_dockerignore_allowlist_excludes_secrets_indexes_and_outputs(self):
        lines = [line for line in (ROOT / ".dockerignore").read_text().splitlines()
                 if line and not line.startswith("#")]
        self.assertEqual(lines[0], "**")
        allowed = {line[1:] for line in lines if line.startswith("!") and not line.endswith("/")}
        for name in (".env", ".env.example", "data/chroma_db/chroma.sqlite3", "venv/python.exe",
                     "runs/eval.json", "reports/result.json", ".git/HEAD", ".docker-data/snapshot/index/chroma.sqlite3",
                     "backend/.env", "deployment/secret.json", "backend/__pycache__/schema.pyc"):
            self.assertNotIn(name, allowed)
        self.assertIn("backend/**", lines)
        self.assertIn("deployment/**", lines)
        self.assertIn("deployment/requirements/**", lines)
        for name in allowed:
            self.assertTrue((ROOT / name).is_file(), name)


if __name__ == "__main__":
    unittest.main()
