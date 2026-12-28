from __future__ import annotations

import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from bbkit import cli


def run_cli(argv):
    buf = io.StringIO()
    with redirect_stdout(buf):
        rc = cli.main(argv)
    return rc, buf.getvalue()


class TestCLI(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.env = mock.patch.dict(os.environ, {"BBKIT_HOME": str(Path(self.tmp.name) / "home")})
        self.env.start()
        self.addCleanup(self.env.stop)

    def test_scope_check(self):
        scope_file = Path(self.tmp.name) / "scope.txt"
        scope_file.write_text("*.example.com\n", encoding="utf-8")
        rc, out = run_cli(["scope", "check", "api.example.com", "--scope", str(scope_file)])
        self.assertEqual(rc, 0)
        self.assertIn("IN SCOPE", out)
        rc, out = run_cli(["scope", "check", "evil.com", "--scope", str(scope_file)])
        self.assertEqual(rc, 2)
        self.assertIn("OUT OF SCOPE", out)

    def test_recon_dry_run(self):
        fake = lambda name: f"/usr/bin/{name}" if name in {"subfinder", "httpx"} else None  # noqa: E731
        with mock.patch("bbkit.util.which_tool", side_effect=fake):
            rc, out = run_cli(["recon", "example.com", "--dry-run", "--stages", "subs,http", "--out", str(Path(self.tmp.name) / "run")])
        self.assertEqual(rc, 0)
        self.assertIn("dry-run", out)
        self.assertIn("$ ", out)
        self.assertFalse((Path(self.tmp.name) / "run").exists())

    def test_invalid_target(self):
        rc, out = run_cli(["recon", "*.example.com", "--dry-run"])
        self.assertEqual(rc, 2)
        self.assertIn("invalid target", out)

    def test_install_dry_run(self):
        rc, out = run_cli(["install", "sqlmap", "definitely-not-installed-tool-xyz", "--dry-run"])
        self.assertEqual(rc, 2)
        self.assertIn("unknown tool", out)
        rc, out = run_cli(["install", "sqlmap", "--dry-run"])
        self.assertEqual(rc, 0)
        self.assertIn("dry-run complete", out)

    def test_ai_unknown_run_dir(self):
        rc, out = run_cli(["ai", str(Path(self.tmp.name) / "nope"), "--offline"])
        self.assertEqual(rc, 2)
        self.assertIn("not a bbkit run directory", out)

    def test_models_list(self):
        rc, out = run_cli(["models", "list"])
        self.assertEqual(rc, 0)
        self.assertIn("qwen2.5-coder-1.5b", out)
        self.assertIn("recommended", out)
        self.assertIn("llama.cpp runtime", out)

    def test_app_help(self):
        rc = 0
        buf = io.StringIO()
        try:
            with redirect_stdout(buf):
                cli.main(["app", "--help"])
        except SystemExit as exc:
            rc = exc.code or 0
        self.assertEqual(rc, 0)
        self.assertIn("8787", buf.getvalue())

    def test_hunt_offline_end_to_end(self):
        out_dir = Path(self.tmp.name) / "hunt-run"

        def fake_recon(target, **kwargs):
            out = Path(kwargs["out_dir"])
            out.mkdir(parents=True, exist_ok=True)
            (out / "subs.txt").write_text("api.example.com\n", encoding="utf-8")
            (out / "live.txt").write_text("https://api.example.com [200] [API] [nginx]\n", encoding="utf-8")
            (out / "urls.txt").write_text("https://api.example.com/v1/users?id=1\n", encoding="utf-8")
            (out / "nuclei.txt").write_text("[high] [exposed] https://api.example.com/admin\n", encoding="utf-8")
            meta = {
                "tool": "bbkit", "version": "test", "target": target, "started_at": "t0", "finished_at": "t1",
                "platform": {"label": "linux/debian/amd64"},
                "scope": {"source": None, "matched": None},
                "steps": [],
                "counts": {"subdomains": 1, "live": 1, "urls": 1, "nuclei": 1},
            }
            (out / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
            return 0

        with mock.patch("bbkit.recon.run_recon", side_effect=fake_recon):
            rc, out = run_cli(["hunt", "example.com", "--offline", "--out", str(out_dir)])
        self.assertEqual(rc, 0)
        self.assertIn("FEEDBACK", out)
        self.assertIn("AI feedback", out)
        self.assertTrue((out_dir / "AI-FEEDBACK.md").exists())
        meta = json.loads((out_dir / "meta.json").read_text(encoding="utf-8"))
        self.assertEqual(meta["ai"]["engine"], "offline")


if __name__ == "__main__":
    unittest.main()
