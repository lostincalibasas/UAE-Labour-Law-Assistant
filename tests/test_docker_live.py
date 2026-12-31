"""Opt-in Docker smoke: startup/health/connectivity only, never Ask or paid APIs.

Run with RAG_RUN_DOCKER_TESTS=1 and a prepared RAG_DOCKER_SNAPSHOT. Requires
Docker Desktop, free local ports 8000/8501, and time/disk for image builds.
"""

import os
from pathlib import Path
import shutil
import subprocess
import unittest
import urllib.request
import uuid

from deployment.snapshot import verify_export
from index_isolation import tree_hashes

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(os.environ.get("RAG_RUN_DOCKER_TESTS") == "1" and shutil.which("docker"),
                     "Opt-in container smoke requires Docker and RAG_RUN_DOCKER_TESTS=1")
class ActualContainerSmoke(unittest.TestCase):
    def test_container_startup_health_and_frontend_backend_connectivity(self):
        bundle = Path(os.environ["RAG_DOCKER_SNAPSHOT"])
        verify_export(bundle)
        before = tree_hashes(bundle)
        project = "rag-phase7-test-" + uuid.uuid4().hex[:10]
        env = {**os.environ, "DEEPSEEK_API_KEY": "offline-smoke-not-a-real-key"}
        command = ["docker", "compose", "-p", project]
        def run(args, timeout=1800):
            result = subprocess.run(command + args, cwd=ROOT, env=env, capture_output=True, timeout=timeout)
            self.assertEqual(result.returncode, 0, "Container check failed: " + args[0])
        run(["config", "--quiet"])
        try:
            run(["up", "--build", "-d", "--wait", "--wait-timeout", "180"])
            for url in ("http://127.0.0.1:8000/health/live", "http://127.0.0.1:8000/health/ready",
                        "http://127.0.0.1:8501/_stcore/health"):
                with urllib.request.urlopen(url, timeout=10) as response:
                    self.assertEqual(response.status, 200)
            run(["exec", "-T", "frontend", "python", "-c",
                 "import urllib.request; assert urllib.request.urlopen('http://backend:8000/health/live', timeout=5).status == 200"])
        finally:
            # Only this unique test project; deliberately retain its model cache.
            run(["down", "--timeout", "60"], timeout=120)
            self.assertEqual(tree_hashes(bundle), before)


if __name__ == "__main__":
    unittest.main()
