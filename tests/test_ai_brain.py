from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from bbkit import ai, brain, report, scope as scope_mod


class FakeLLM:
    """Minimal OpenAI-compatible server for offline tests."""

    def __init__(self, responses):
        self.responses = list(responses)
        self.requests = []
        self.models = ["test-model"]
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _send(self, code, obj):
                data = json.dumps(obj).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                if self.path.endswith("/models"):
                    self._send(200, {"object": "list", "data": [{"id": m, "object": "model"} for m in outer.models]})
                else:
                    self._send(404, {"error": "not found"})

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(length) or b"{}")
                outer.requests.append(body)
                if not self.path.endswith("/chat/completions"):
                    self._send(404, {"error": "not found"})
                    return
                if outer.responses:
                    content = outer.responses.pop(0)
                else:
                    content = '{"action":"final","answer":"empty queue fallback"}'
                self._send(200, {
                    "id": "chatcmpl-test", "object": "chat.completion", "model": body.get("model"),
                    "choices": [{"index": 0, "message": {"role": "assistant", "content": content}, "finish_reason": "stop"}],
                })

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    @property
    def base_url(self):
        return f"http://127.0.0.1:{self.server.server_address[1]}/v1"

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()


def make_run(tmp: Path, target="example.com", scope_entries=None):
    run = tmp / "run"
    run.mkdir()
    (run / "subs.txt").write_text("api.example.com\nwww.example.com\n", encoding="utf-8")
    (run / "live.txt").write_text(
        "https://api.example.com [200] [API] [nginx] [React]\n"
        "https://www.example.com [200] [Home] [nginx]\n",
        encoding="utf-8",
    )
    (run / "urls.txt").write_text(
        "https://api.example.com/v1/users?id=1\n"
        "https://api.example.com/.git/config\n"
        "https://www.example.com/redirect?next=https://x\n",
        encoding="utf-8",
    )
    (run / "nuclei.txt").write_text(
        "[high] [exposed-panel] https://api.example.com/admin — exposed\n"
        "[info] [tech-detect] https://www.example.com nginx\n",
        encoding="utf-8",
    )
    scope_meta = {"source": None, "matched": None}
    if scope_entries:
        scope_file = tmp / "scope.txt"
        scope_file.write_text("\n".join(scope_entries) + "\n", encoding="utf-8")
        scope_meta = {"source": str(scope_file), "matched": True}
    meta = {
        "tool": "bbkit", "version": "test", "target": target, "started_at": "t0", "finished_at": "t1",
        "platform": {"label": "linux/debian/amd64"},
        "scope": scope_meta,
        "steps": [{"stage": "subs", "tool": "subfinder", "status": "ok", "rc": 0, "lines": 2, "duration_s": 1.0, "note": ""}],
        "counts": {"subdomains": 2, "live": 2, "urls": 3, "nuclei": 2},
    }
    (run / "meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    return run


class TestActionParsing(unittest.TestCase):
    def test_parse_variants(self):
        self.assertEqual(brain.parse_action('{"action":"final","answer":"ok"}')["answer"], "ok")
        fenced = 'Here you go:\n```json\n{"action":"run","tool":"httpx","args":["-u","https://a.example.com"]}\n```'
        parsed = brain.parse_action(fenced)
        self.assertEqual(parsed["action"], "run")
        self.assertEqual(parsed["tool"], "httpx")
        self.assertIsNone(brain.parse_action("just some text"))
        self.assertIsNone(brain.parse_action('{"action":"other"}'))
        self.assertIsNone(brain.parse_action(""))

    def test_validate_action_scope_and_flags(self):
        sc = scope_mod.Scope(source="test", entries=["*.example.com"])
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp)
            ok, err, argv = brain.validate_action({"action": "run", "tool": "httpx", "args": ["-silent", "-u", "https://api.example.com"]}, sc, run)
            self.assertTrue(ok, err)
            self.assertEqual(argv, ["httpx", "-silent", "-u", "https://api.example.com"])
            ok, err, _ = brain.validate_action({"action": "run", "tool": "httpx", "args": ["-u", "https://evil.com"]}, sc, run)
            self.assertFalse(ok)
            self.assertIn("outside scope", err)
            ok, err, _ = brain.validate_action({"action": "run", "tool": "nuclei", "args": ["-o", "x.txt"]}, sc, run)
            self.assertFalse(ok)
            self.assertIn("-o", err)
            ok, err, _ = brain.validate_action({"action": "run", "tool": "sh", "args": ["-c", "id"]}, sc, run)
            self.assertFalse(ok)
            ok, err, _ = brain.validate_action({"action": "run", "tool": "httpx", "args": ["-l", "/etc/passwd"]}, sc, run)
            self.assertFalse(ok)
            self.assertIn("outside the run directory", err)
            ok, err, _ = brain.validate_action({"action": "run", "tool": "httpx", "args": ["-l", "subs.txt"]}, sc, run)
            self.assertTrue(ok, err)
            self.assertTrue(sc.allows("api.example.com"))


class TestOfflineBrain(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.env = mock.patch.dict(os.environ, {"BBKIT_HOME": str(Path(self.tmp.name) / "home")})
        self.env.start()
        self.addCleanup(self.env.stop)

    def test_offline_feedback(self):
        run = make_run(Path(self.tmp.name), scope_entries=["*.example.com", "example.com"])
        result = brain.analyze_run(run, offline=True, echo=lambda *a, **k: None)
        self.assertEqual(result["engine"], "offline")
        self.assertIn("AI feedback", result["text"])
        path = Path(run) / "AI-FEEDBACK.md"
        self.assertTrue(path.exists())
        text = path.read_text(encoding="utf-8")
        self.assertIn("offline analyzer", text)
        self.assertIn("Nuclei flagged 0 critical and 1 high", text)
        self.assertIn("sensitive files / backups", text)
        self.assertIn("parameterized URLs", text)
        meta = report.load_meta(run)
        self.assertEqual(meta["ai"]["engine"], "offline")

    def test_offline_fallback_when_server_down(self):
        run = make_run(Path(self.tmp.name))
        cfg = mock.patch.object(ai, "load_config", return_value=ai.AIConfig(base_url="http://127.0.0.1:9/v1", api_key="x", model="m", timeout=1))
        cfg.start()
        self.addCleanup(cfg.stop)
        result = brain.analyze_run(run, offline=False, echo=lambda *a, **k: None)
        self.assertEqual(result["engine"], "offline-fallback")
        self.assertTrue((Path(run) / "AI-FEEDBACK.md").exists())
        self.assertIn("AI feedback", result["text"])


class TestAIClient(unittest.TestCase):
    def test_models_and_chat(self):
        with FakeLLM(['{"action":"final","answer":"hello"}']) as llm:
            cfg = ai.AIConfig(base_url=llm.base_url, api_key="local", model="", timeout=5)
            self.assertEqual(ai.list_models(cfg), ["test-model"])
            self.assertEqual(ai.resolve_model(cfg), "test-model")
            reply = ai.chat([{"role": "user", "content": "hi"}], cfg)
            self.assertIn("hello", reply)
            self.assertEqual(llm.requests[0]["model"], "test-model")

    def test_unreachable_raises(self):
        cfg = ai.AIConfig(base_url="http://127.0.0.1:9/v1", api_key="x", model="m", timeout=1)
        with self.assertRaises(ai.AIError):
            ai.list_models(cfg)

    def test_base_url_normalization(self):
        cfg = ai.AIConfig(base_url="http://127.0.0.1:11434", api_key="x", model="m")
        self.assertEqual(cfg.resolved_base(), "http://127.0.0.1:11434/v1")
        cfg = ai.AIConfig(base_url="http://127.0.0.1:11434/v1/", api_key="x", model="m")
        self.assertEqual(cfg.resolved_base(), "http://127.0.0.1:11434/v1")


class TestAgentLoop(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.env = mock.patch.dict(os.environ, {"BBKIT_HOME": str(Path(self.tmp.name) / "home")})
        self.env.start()
        self.addCleanup(self.env.stop)

    def _shim(self, tmp: Path) -> Path:
        shim = tmp / "fake_tool"
        shim.write_text(
            f"#!{sys.executable}\n"
            "import sys\n"
            "print('https://api.example.com [200] [API]')\n"
            "print('args:', ' '.join(sys.argv[1:]))\n",
            encoding="utf-8",
        )
        shim.chmod(0o755)
        return shim

    def test_agent_runs_tool_then_final(self):
        tmp = Path(self.tmp.name)
        run = make_run(tmp, scope_entries=["*.example.com", "example.com"])
        shim = self._shim(tmp)
        responses = [
            '{"action":"run","tool":"httpx","args":["-silent","-u","https://api.example.com"],"why":"confirm live endpoint"}',
            '{"action":"final","answer":"# Findings\\n\\n- Verify the exposed admin panel on api.example.com.\\n"}',
        ]
        with FakeLLM(responses) as llm:
            with mock.patch("bbkit.brain.util.which_tool", return_value=str(shim)):
                result = brain.analyze_run(
                    run, offline=False, model="test-model", base_url=llm.base_url,
                    allow_actions=True, echo=lambda *a, **k: None,
                )
        self.assertEqual(result["engine"], "llm")
        self.assertEqual(len(result["actions"]), 1)
        self.assertEqual(result["actions"][0]["tool"], "httpx")
        self.assertEqual(result["actions"][0]["rc"], 0)
        feedback = (run / "AI-FEEDBACK.md").read_text(encoding="utf-8")
        self.assertIn("exposed admin panel", feedback)
        self.assertIn("Follow-up actions the AI ran", feedback)
        self.assertTrue((run / "ai" / "trace.jsonl").exists())
        self.assertTrue((run / "ai" / "step-1-httpx.txt").exists())
        meta = report.load_meta(run)
        self.assertEqual(meta["ai"]["engine"], "llm")
        self.assertEqual(len(meta["ai"]["actions"]), 1)
        # The observation fed back to the model includes tool output.
        self.assertEqual(len(llm.requests), 2)
        self.assertIn("api.example.com", json.dumps(llm.requests[1]["messages"]))

    def test_out_of_scope_action_is_rejected(self):
        tmp = Path(self.tmp.name)
        run = make_run(tmp, scope_entries=["*.example.com"])
        responses = [
            '{"action":"run","tool":"httpx","args":["-u","https://evil.com"],"why":"bad"}',
            '{"action":"final","answer":"# Done\\n\\nStayed in scope."}',
        ]
        with FakeLLM(responses) as llm:
            result = brain.analyze_run(
                run, offline=False, model="test-model", base_url=llm.base_url,
                echo=lambda *a, **k: None,
            )
        self.assertEqual(result["engine"], "llm")
        self.assertEqual(result["actions"][0]["status"], "rejected")
        self.assertIn("outside scope", result["actions"][0]["error"])

    def test_action_budget_forces_final(self):
        tmp = Path(self.tmp.name)
        run = make_run(tmp, scope_entries=["*.example.com"])
        shim = self._shim(tmp)
        responses = [
            '{"action":"run","tool":"httpx","args":["-u","https://api.example.com"]}',
            '{"action":"run","tool":"httpx","args":["-u","https://api.example.com"]}',
            '{"action":"final","answer":"# Final after budget"}',
        ]
        with FakeLLM(responses) as llm:
            with mock.patch("bbkit.brain.util.which_tool", return_value=str(shim)):
                result = brain.analyze_run(
                    run, offline=False, model="test-model", base_url=llm.base_url,
                    max_steps=1, echo=lambda *a, **k: None,
                )
        self.assertEqual(result["engine"], "llm")
        self.assertEqual(len(result["actions"]), 1)
        self.assertIn("Final after budget", (run / "AI-FEEDBACK.md").read_text(encoding="utf-8"))

    def test_no_actions_mode(self):
        tmp = Path(self.tmp.name)
        run = make_run(tmp, scope_entries=["*.example.com"])
        responses = [
            '{"action":"run","tool":"httpx","args":["-u","https://api.example.com"]}',
            '{"action":"final","answer":"# Static review only"}',
        ]
        with FakeLLM(responses) as llm:
            result = brain.analyze_run(
                run, offline=False, model="test-model", base_url=llm.base_url,
                allow_actions=False, echo=lambda *a, **k: None,
            )
        self.assertEqual(result["engine"], "llm")
        self.assertEqual(result["actions"], [])
        self.assertIn("Static review only", (run / "AI-FEEDBACK.md").read_text(encoding="utf-8"))


class TestResolveScope(unittest.TestCase):
    def test_implicit_target_scope(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = mock.patch.dict(os.environ, {"BBKIT_HOME": str(Path(tmp) / "home")})
            env.start()
            try:
                meta = {"target": "example.com", "scope": {"source": None, "matched": None}}
                sc = brain.resolve_scope(meta, Path(tmp))
                self.assertTrue(sc.allows("example.com"))
                self.assertTrue(sc.allows("sub.example.com"))
                self.assertFalse(sc.allows("evil.com"))
            finally:
                env.stop()


if __name__ == "__main__":
    unittest.main()
