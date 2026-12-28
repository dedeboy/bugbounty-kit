from __future__ import annotations

import json
import os
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

from bbkit import webui


class WebClient:
    def __init__(self, base):
        self.base = base

    def get(self, path):
        with urllib.request.urlopen(self.base + path, timeout=15) as resp:
            return resp.status, resp.read().decode("utf-8", errors="replace")

    def get_json(self, path):
        status, body = self.get(path)
        return status, json.loads(body)

    def post(self, path, body):
        data = json.dumps(body).encode()
        req = urllib.request.Request(self.base + path, data=data, headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                return resp.status, json.loads(resp.read().decode())
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode())

    def wait_job(self, timeout=25):
        lines = []
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            _, job = self.get_json("/api/job?since=" + str(len(lines)))
            lines.extend(job.get("lines", []))
            if job.get("status") != "running":
                return job, lines
            time.sleep(0.15)
        raise AssertionError("job did not finish in time; lines=" + "\n".join(lines[-20:]))


class TestWebUI(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.env = mock.patch.dict(os.environ, {"BBKIT_HOME": str(Path(self.tmp.name) / "home")})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.server = webui.create_server(port=0)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.client = WebClient(self.base)

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()

    def _make_run(self) -> Path:
        run = Path(self.tmp.name) / "run"
        run.mkdir(exist_ok=True)
        (run / "subs.txt").write_text("api.example.com\n", encoding="utf-8")
        (run / "live.txt").write_text("https://api.example.com [200] [API] [nginx]\n", encoding="utf-8")
        (run / "urls.txt").write_text("https://api.example.com/v1/users?id=1\n", encoding="utf-8")
        (run / "nuclei.txt").write_text("[high] [exposed] https://api.example.com/admin\n", encoding="utf-8")
        meta = {
            "tool": "bbkit", "version": "test", "target": "example.com", "started_at": "t0", "finished_at": "t1",
            "platform": {"label": "linux/debian/amd64"}, "scope": {"source": None, "matched": None},
            "steps": [], "counts": {"subdomains": 1, "live": 1, "urls": 1, "nuclei": 1},
        }
        (run / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
        return run

    def test_index_and_state(self):
        status, html = self.client.get("/")
        self.assertEqual(status, 200)
        self.assertIn("bbkit", html)
        self.assertIn("Models", html)
        status, state = self.client.get_json("/api/state")
        self.assertEqual(status, 200)
        self.assertIn("platform", state)
        self.assertEqual(len(state["ai"]["models"]), 3)
        self.assertIn("tools", state)
        self.assertIn("scope", state)

    def test_scope_roundtrip(self):
        status, res = self.client.post("/api/scope", {"content": "*.example.com\nexample.org\n\n"})
        self.assertEqual(status, 200)
        self.assertEqual(res["entries"], ["*.example.com", "example.org"])
        _, scope = self.client.get_json("/api/scope")
        self.assertIn("*.example.com", scope["content"])
        self.assertTrue(Path(scope["path"]).is_file())

    def test_doctor_job(self):
        status, res = self.client.post("/api/job/doctor", {})
        self.assertEqual(status, 200)
        job, lines = self.client.wait_job()
        self.assertEqual(job["status"], "done")
        self.assertTrue(any("bbkit" in line for line in lines))

    def test_install_dry_run_job(self):
        with mock.patch("bbkit.util.which_tool", return_value=None):
            status, _ = self.client.post("/api/install", {"tools": ["sqlmap"], "dry_run": True})
            self.assertEqual(status, 200)
            job, lines = self.client.wait_job()
        self.assertEqual(job["status"], "done")
        self.assertTrue(any("dry-run" in line for line in lines))
        self.assertTrue(any(line.strip().startswith("$ ") for line in lines))

    def test_recon_dry_run_job(self):
        out = Path(self.tmp.name) / "recon-out"
        fake = lambda name: f"/usr/bin/{name}" if name in {"subfinder", "httpx"} else None  # noqa: E731
        with mock.patch("bbkit.util.which_tool", side_effect=fake):
            status, res = self.client.post("/api/recon", {"target": "example.com", "stages": "subs,http", "dry_run": True, "out": str(out)})
            self.assertEqual(status, 200)
            job, lines = self.client.wait_job()
        self.assertEqual(job["status"], "done")
        self.assertEqual(job["result"]["rc"], 0)
        self.assertTrue(any(line.startswith("$ ") for line in lines))
        self.assertFalse(out.exists())

    def test_ai_offline_job_and_feedback(self):
        run = self._make_run()
        status, _ = self.client.post("/api/ai", {"run_dir": str(run), "offline": True})
        self.assertEqual(status, 200)
        job, lines = self.client.wait_job()
        self.assertEqual(job["status"], "done")
        self.assertEqual(job["result"]["engine"], "offline")
        self.assertIn("AI feedback", job["result"]["text"])
        self.assertTrue((run / "AI-FEEDBACK.md").exists())
        _, fb = self.client.get_json("/api/feedback?dir=" + str(run))
        self.assertIn("offline analyzer", fb["feedback"])

    def test_console_command(self):
        status, _ = self.client.post("/api/console", {"command": "list --missing"})
        self.assertEqual(status, 200)
        job, lines = self.client.wait_job()
        self.assertEqual(job["status"], "done")
        self.assertTrue(any("missing" in line for line in lines))
        status, _ = self.client.post("/api/console", {"command": "rm -rf /"})
        self.assertEqual(status, 200)
        job, lines = self.client.wait_job()
        self.assertEqual(job["status"], "failed")
        self.assertIn("allowed commands", job["error"])

    def test_bad_requests(self):
        status, body = self.client.post("/api/recon", {"target": "*.example.com", "dry_run": True})
        self.assertEqual(status, 200)
        job, _ = self.client.wait_job()
        self.assertEqual(job["status"], "failed")
        self.assertIn("invalid target", job["error"])

        status, res = self.client.post("/api/nope", {})
        self.assertEqual(status, 404)
        _, fb = self.client.get_json("/api/feedback?dir=/nonexistent")
        self.assertIn("error", fb)


if __name__ == "__main__":
    unittest.main()
