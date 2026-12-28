from __future__ import annotations

import io
import json
import os
import tarfile
import tempfile
import threading
import unittest
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from bbkit import models
from bbkit.platform import PlatformInfo


def fake_info(os_name="linux", arch="amd64"):
    return PlatformInfo(
        os=os_name, arch=arch, machine="x86_64", family="linux", release="",
        package_manager=None, is_wsl=False, is_termux=False, is_ish=False,
        managers={}, helpers={}, python="/usr/bin/python3", python_version="3",
    )


class TestLlamaAssets(unittest.TestCase):
    def test_patterns_per_platform(self):
        self.assertTrue(models.asset_pattern_for(fake_info("linux", "amd64")))
        self.assertTrue(models.asset_pattern_for(fake_info("linux", "arm64")))
        self.assertTrue(models.asset_pattern_for(fake_info("windows", "amd64")))
        self.assertTrue(models.asset_pattern_for(fake_info("windows", "arm64")))
        self.assertTrue(models.asset_pattern_for(fake_info("macos", "arm64")))
        self.assertTrue(models.asset_pattern_for(fake_info("android", "arm64")))
        self.assertIsNone(models.asset_pattern_for(fake_info("macos", "amd64")))
        self.assertIsNone(models.asset_pattern_for(fake_info("ios", "arm64")))

    def test_select_asset_prefers_newest_complete_release(self):
        releases = [
            {"tag_name": "b200", "draft": False, "assets": [{"name": "llama-b200-bin-android-arm64-snapdragon.tar.gz", "browser_download_url": "x", "size": 1}]},
            {"tag_name": "b199", "draft": False, "assets": [
                {"name": "llama-b199-bin-android-arm64-snapdragon.tar.gz", "browser_download_url": "a", "size": 1},
                {"name": "llama-b199-bin-android-arm64.tar.gz", "browser_download_url": "b", "size": 89},
                {"name": "llama-b199-bin-win-cpu-x64.zip", "browser_download_url": "c", "size": 20},
            ]},
        ]
        hit = models.select_llama_asset(releases, fake_info("android", "arm64"))
        self.assertEqual(hit["tag"], "b199")
        self.assertEqual(hit["name"], "llama-b199-bin-android-arm64.tar.gz")
        self.assertEqual(hit["url"], "b")
        win = models.select_llama_asset(releases, fake_info("windows", "amd64"))
        self.assertEqual(win["name"], "llama-b199-bin-win-cpu-x64.zip")
        self.assertIsNone(models.select_llama_asset(releases, fake_info("linux", "amd64")))


class TestSafeExtract(unittest.TestCase):
    def test_zip_extract_and_traversal_block(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            good = tmp / "good.zip"
            with zipfile.ZipFile(good, "w") as zf:
                zf.writestr("bin/llama-server", b"binary")
                zf.writestr("lib/libggml.so", b"lib")
            out = tmp / "out"
            models.safe_extract(good, out)
            self.assertEqual((out / "bin" / "llama-server").read_bytes(), b"binary")

            bad = tmp / "bad.zip"
            with zipfile.ZipFile(bad, "w") as zf:
                zf.writestr("../escape.txt", b"evil")
            with self.assertRaises(models.ModelsError):
                models.safe_extract(bad, tmp / "out2")
            self.assertFalse((tmp / "escape.txt").exists())

    def test_tar_extract_skips_links(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            archive = tmp / "a.tar.gz"
            with tarfile.open(archive, "w:gz") as tf:
                info = tarfile.TarInfo("llama-server")
                info.size = 4
                tf.addfile(info, io.BytesIO(b"exec"))
                link = tarfile.TarInfo("evil-link")
                link.type = tarfile.SYMTYPE
                link.linkname = "/etc/passwd"
                tf.addfile(link)
            out = tmp / "out"
            models.safe_extract(archive, out)
            self.assertTrue((out / "llama-server").is_file())
            self.assertFalse((out / "evil-link").exists())


class TestModelCatalog(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.env = mock.patch.dict(os.environ, {"BBKIT_HOME": str(Path(self.tmp.name) / "home")})
        self.env.start()
        self.addCleanup(self.env.stop)

    def test_list_models(self):
        rows = models.list_models()
        self.assertEqual(len(rows), 3)
        self.assertTrue(all(r["downloaded"] is False for r in rows))
        self.assertEqual([r["id"] for r in rows if r["recommended"]], ["qwen2.5-coder-1.5b"])

    def test_unknown_model(self):
        with self.assertRaises(models.ModelsError):
            models.model_path("nope")

    def test_server_status_idle(self):
        status = models.LlamaServer().status()
        self.assertFalse(status["running"])
        self.assertIsNone(status["pid"])
        self.assertFalse(models.LlamaServer().stop()["stopped"])

    def test_download_and_resume(self):
        payload = b"A" * (600 * 1024)

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                range_header = self.headers.get("Range")
                if range_header:
                    start = int(range_header.split("=")[1].split("-")[0])
                    chunk = payload[start:]
                    self.send_response(206)
                    self.send_header("Content-Range", f"bytes {start}-{len(payload) - 1}/{len(payload)}")
                    self.send_header("Content-Length", str(len(chunk)))
                    self.end_headers()
                    self.wfile.write(chunk)
                    return
                self.send_response(200)
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            url = f"http://127.0.0.1:{server.server_address[1]}/file.bin"
            dest = Path(self.tmp.name) / "models" / "file.bin"
            # simulate a partial download for resume
            dest.parent.mkdir(parents=True, exist_ok=True)
            (dest.parent / "file.bin.part").write_bytes(payload[:100_000])
            calls = []
            models._download(url, dest, progress=lambda d, t: calls.append((d, t)), expected=len(payload))
            self.assertEqual(dest.read_bytes(), payload)
            self.assertTrue(calls)
            self.assertEqual(calls[-1][0], len(payload))
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main()
