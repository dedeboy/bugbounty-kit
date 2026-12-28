from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from bbkit import catalog, installer, recon, report, scope as scope_mod, util
from bbkit.platform import PlatformInfo, normalize_arch


def fake_info(os_name="linux", family="debian", arch="amd64", managers=None, is_termux=False):
    return PlatformInfo(
        os=os_name, arch=arch, machine="x86_64", family=family, release="",
        package_manager=None, is_wsl=False, is_termux=is_termux, is_ish=False,
        managers=managers or {}, helpers={}, python="/usr/bin/python3", python_version="3",
    )


class TestPlatform(unittest.TestCase):
    def test_arch_normalization(self):
        self.assertEqual(normalize_arch("x86_64"), "amd64")
        self.assertEqual(normalize_arch("aarch64"), "arm64")
        self.assertEqual(normalize_arch("armv7l"), "arm")
        self.assertEqual(normalize_arch("i686"), "386")
        self.assertEqual(normalize_arch("mips64"), "mips64")

    def test_detect_sane(self):
        from bbkit.platform import detect
        info = detect()
        self.assertIn(info.os, {"linux", "macos", "windows", "android", "ios"})
        self.assertTrue(info.arch)
        self.assertTrue(info.python)


class TestCatalog(unittest.TestCase):
    def test_unique_names_and_valid_categories(self):
        names = [t.name for t in catalog.TOOLS]
        self.assertEqual(len(names), len(set(names)))
        for tool in catalog.TOOLS:
            self.assertIn(tool.category, catalog.CATEGORIES)
            self.assertTrue(tool.description)
            self.assertTrue(tool.methods)
            for method in tool.methods:
                self.assertIn(method["kind"], {"go", "pip", "cargo", "system", "release"})
                if method["kind"] == "release":
                    self.assertTrue(method["repo"])
                    self.assertIn("{goos}", method["asset"])
                    self.assertIn("{goarch}", method["asset"])
                    catalog.asset_regex(method["asset"], "linux", "amd64")

    def test_release_asset_matching(self):
        assets = [
            {"name": "nuclei_3.1.0_linux_amd64.zip", "browser_download_url": "x"},
            {"name": "nuclei_3.1.0_checksums.txt", "browser_download_url": "y"},
        ]
        hit = installer.select_asset(assets, "nuclei_*_{goos}_{goarch}.zip", "linux", "amd64")
        self.assertIsNotNone(hit)
        self.assertEqual(hit["name"], "nuclei_3.1.0_linux_amd64.zip")
        self.assertIsNone(installer.select_asset(assets, "nuclei_*_{goos}_{goarch}.zip", "darwin", "arm64"))

    def test_gobuster_system_alternative(self):
        tool = catalog.get("gobuster")
        self.assertIn("system", catalog.method_kinds(tool))
        self.assertIn("apt", tool.methods[1]["packages"])

    def test_shadow_detection(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp) / "httpx"
            script.write_text("#!/usr/bin/env python3\nprint('python httpx')\n", encoding="utf-8")
            binary = Path(tmp) / "real"
            binary.write_bytes(b"\x7fELF" + b"\x00" * 60)
            self.assertTrue(catalog.is_shadowed("httpx", str(script)))
            self.assertFalse(catalog.is_shadowed("httpx", str(binary)))
            self.assertFalse(catalog.is_shadowed("nuclei", str(script)))
            with mock.patch("bbkit.util.shutil.which", return_value=str(script)):
                self.assertIsNone(util.which_tool("httpx"))


class TestScope(unittest.TestCase):
    def test_valid_target(self):
        self.assertTrue(scope_mod.is_valid_target("example.com"))
        self.assertTrue(scope_mod.is_valid_target("sub.example.co.uk"))
        self.assertTrue(scope_mod.is_valid_target("10.0.0.1"))
        self.assertFalse(scope_mod.is_valid_target("-example.com"))
        self.assertFalse(scope_mod.is_valid_target("example.com/path"))
        self.assertFalse(scope_mod.is_valid_target("*.example.com"))
        self.assertFalse(scope_mod.is_valid_target("exa mple.com"))
        self.assertFalse(scope_mod.is_valid_target(""))

    def test_scope_matching(self):
        sc = scope_mod.Scope(source="x", entries=["example.com", "*.example.org", "api.test.io"])
        self.assertTrue(sc.allows("example.com"))
        self.assertFalse(sc.allows("sub.example.com"))
        self.assertTrue(sc.allows("a.example.org"))
        self.assertTrue(sc.allows("a.b.example.org"))
        self.assertFalse(sc.allows("example.org"))
        self.assertFalse(sc.allows("notexample.org"))
        self.assertTrue(sc.allows("API.TEST.IO."))

    def test_scope_file_parsing(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "scope.txt"
            path.write_text(
                "# comment\nhttps://api.example.com/v1\n*.example.org # wildcard\nnot a host!\n\n",
                encoding="utf-8",
            )
            sc = scope_mod.load_scope(path)
            self.assertEqual(sc.entries, ["api.example.com", "*.example.org"])
            self.assertEqual(len(sc.invalid), 1)
            self.assertTrue(sc.allows("api.example.com"))
            self.assertTrue(sc.allows("x.example.org"))


class TestInstaller(unittest.TestCase):
    def test_go_plan(self):
        tool = catalog.get("subfinder")
        info = fake_info()
        caps = {"go": True, "pip": True, "cargo": False, "release": False, "managers": {}}
        with mock.patch("bbkit.util.which_tool", return_value=None):
            plan = installer.plan_for(tool, info, caps)
        self.assertEqual(plan.action, "install")
        self.assertEqual(plan.kind, "go")
        self.assertEqual(plan.env["GOBIN"], str(util.bin_dir()))
        self.assertIn("github.com/projectdiscovery/subfinder", plan.commands[0][-1])

    def test_unavailable_plan(self):
        tool = catalog.get("nmap")
        info = fake_info(os_name="ios", family="ish", arch="386")
        caps = {"go": False, "pip": True, "cargo": False, "release": False, "managers": {}}
        with mock.patch("bbkit.util.which_tool", return_value=None):
            plan = installer.plan_for(tool, info, caps)
        self.assertEqual(plan.action, "skip")
        self.assertEqual(plan.kind, "unavailable")

    def test_windows_winget_plan(self):
        tool = catalog.get("nmap")
        info = fake_info(os_name="windows", family="windows", managers={"winget": "winget.exe"})
        caps = {"go": False, "pip": True, "cargo": False, "release": False, "managers": {"winget": "winget.exe"}}
        with mock.patch("bbkit.util.which_tool", return_value=None):
            plan = installer.plan_for(tool, info, caps)
        self.assertEqual(plan.kind, "system")
        self.assertEqual(plan.commands[0][0], "winget")
        self.assertIn("Insecure.Nmap", plan.commands[0])

    def test_pip_plan_uses_managed_venv(self):
        tool = catalog.get("sqlmap")
        info = fake_info(arch="arm64")
        caps = {"go": False, "pip": True, "cargo": False, "release": False, "managers": {}}
        with mock.patch("bbkit.util.which_tool", return_value=None):
            plan = installer.plan_for(tool, info, caps)
        self.assertEqual(plan.kind, "pip")
        self.assertIn(str(util.venv_python()), plan.commands[0][0])
        self.assertIn("sqlmap", plan.commands[0])

    def test_dry_run_makes_no_changes(self):
        tool = catalog.get("subfinder")
        info = fake_info()
        plan = installer.InstallPlan(tool.name, "install", "go", method={"kind": "go"}, commands=[["go", "install", "x"]])
        result = installer.execute_plan(plan, info, dry_run=True, log=lambda line: None)
        self.assertEqual(result["status"], "dry-run")

    def test_build_system_cmd(self):
        self.assertEqual(installer.build_system_cmd("brew", "nmap"), ["brew", "install", "nmap"])
        self.assertEqual(installer.build_system_cmd("pkg", "nmap"), ["pkg", "install", "-y", "nmap"])
        with mock.patch.object(installer, "_is_root", return_value=False):
            cmd = installer.build_system_cmd("apt", "nmap")
        self.assertEqual(cmd[:2], ["sudo", "-n"])
        self.assertIn("nmap", cmd)


class TestRecon(unittest.TestCase):
    def test_parse_stages(self):
        self.assertEqual(recon.parse_stages(""), ["subs", "http", "urls"])
        self.assertEqual(recon.parse_stages("all"), ["subs", "http", "urls", "nuclei"])
        self.assertEqual(recon.parse_stages("urls,subs"), ["subs", "urls"])
        self.assertEqual(recon.parse_stages("subs", with_nuclei=True), ["subs", "nuclei"])
        with self.assertRaises(ValueError):
            recon.parse_stages("nope")

    def test_step_building(self):
        finder = {"subfinder": "/bin/subfinder", "httpx": "/bin/httpx", "gau": "/bin/gau"}.get
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            steps, note = recon.subs_steps("example.com", out, finder, deep=False)
            self.assertEqual(steps[0].tool, "subfinder")
            self.assertIn("-d", steps[0].argv)
            self.assertNotIn("-all", steps[0].argv)
            steps_deep, _ = recon.subs_steps("example.com", out, finder, deep=True)
            self.assertIn("-all", steps_deep[0].argv)
            http, note = recon.http_steps("example.com", out, finder)
            self.assertEqual(http[0].tool, "httpx")
            self.assertIn("-status-code", http[0].argv)
            urls, _ = recon.urls_steps("example.com", out, finder, has_live=False)
            self.assertEqual([s.tool for s in urls], ["gau"])
            nuclei, note = recon.nuclei_steps("example.com", out, finder, False)
            self.assertEqual(nuclei, [])
            self.assertIn("nuclei", note)

    def test_merge_urls_and_extract(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            (out / "live.txt").write_text(
                "https://a.example.com [200] [Home] [nginx]\nhttps://a.example.com [200] [Home] [nginx]\n",
                encoding="utf-8",
            )
            (out / "wayback.txt").write_text("https://a.example.com/x\nhttps://a.example.com/y\n", encoding="utf-8")
            (out / "gau.txt").write_text("https://a.example.com/y\nhttps://a.example.com/z\n", encoding="utf-8")
            count = recon.extract_live_urls(out / "live.txt", out / "live_urls.txt")
            self.assertEqual(count, 1)
            merged = recon.merge_urls(out)
            self.assertEqual(merged, 3)
            self.assertEqual((out / "urls.txt").read_text(encoding="utf-8").splitlines(),
                             ["https://a.example.com/x", "https://a.example.com/y", "https://a.example.com/z"])


class TestReport(unittest.TestCase):
    def test_nuclei_breakdown_and_summary(self):
        self.assertEqual(report.nuclei_breakdown(["[high] x", "[info] y", "no tag"]),
                         {"critical": 0, "high": 1, "medium": 0, "low": 0, "info": 1})
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            (out / "subs.txt").write_text("a.example.com\nb.example.com\n", encoding="utf-8")
            (out / "nuclei.txt").write_text("[high] https://a.example.com exposed\n", encoding="utf-8")
            meta = {
                "target": "example.com", "started_at": "t0", "finished_at": "t1",
                "platform": {"label": "linux/debian/amd64"}, "scope": {"source": "scope.txt", "matched": True},
                "steps": [{"stage": "subs", "tool": "subfinder", "status": "ok", "lines": 2, "duration_s": 1.0, "note": ""}],
                "counts": {"subdomains": 2, "nuclei": 1},
            }
            text = report.build_summary(meta, out)
            self.assertTrue((out / "summary.md").exists())
            self.assertIn("Recon summary", text)
            self.assertIn("a.example.com", text)
            self.assertIn("**high**: 1", text)


if __name__ == "__main__":
    unittest.main()
