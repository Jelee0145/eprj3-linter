"""自动修复引擎、备份/撤销、HTTP Web UI 服务与 MCP stdio Server 测试。"""

from __future__ import annotations

import io
import json
import os
import shutil
import tempfile
import threading
import unittest
import urllib.request
from pathlib import Path

from eprj3_linter.autofix import apply_fix_plans, compute_fix_plan, undo_last_fix
from eprj3_linter.mcp_server import handle_mcp_request, run_mcp_stdio
from eprj3_linter.models import LintConfig
from eprj3_linter.parser import load_project
from eprj3_linter.rules.engine import LinterEngine
from eprj3_linter.server import create_app_server

CASES_DIR = Path(__file__).resolve().parents[1] / "cases"


class AutofixAndServerTests(unittest.TestCase):
    def test_autofix_and_undo_on_defective_case(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            proj_dir = Path(td) / "proj"
            shutil.copytree(CASES_DIR / "06_typec_555_breathing_led_defective", proj_dir)

            cfg = LintConfig()
            proj = load_project(proj_dir)
            report = LinterEngine().run(proj, cfg)
            self.assertEqual(report.error_count, 3)
            self.assertEqual(report.warning_count, 1)

            plans = [
                p
                for f in report.findings
                if (p := compute_fix_plan(f, proj, cfg)) is not None
            ]
            self.assertEqual(len(plans), 4)

            res = apply_fix_plans(proj.root_dir, plans)
            self.assertEqual(res["applied"], 4)

            after_report = LinterEngine().run(load_project(proj_dir), cfg)
            self.assertEqual(after_report.error_count, 0)
            self.assertEqual(after_report.warning_count, 0)

            undo_res = undo_last_fix(proj.root_dir)
            self.assertEqual(undo_res["restored"], 2)
            restored_report = LinterEngine().run(load_project(proj_dir), cfg)
            self.assertEqual(restored_report.error_count, 3)
            self.assertEqual(restored_report.warning_count, 1)

    def test_floating_power_pin_is_not_auto_fixable(self) -> None:
        cfg = LintConfig()
        proj = load_project(CASES_DIR / "03_power_pin_floating")
        report = LinterEngine().run(proj, cfg)
        self.assertGreaterEqual(len(report.findings), 1)
        for f in report.findings:
            self.assertIsNone(compute_fix_plan(f, proj, cfg))

    def test_http_serve_endpoints_report_fix_and_undo(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            proj_dir = Path(td) / "proj"
            shutil.copytree(CASES_DIR / "06_typec_555_breathing_led_defective", proj_dir)

            server = create_app_server(proj_dir, host="127.0.0.1", port=0)
            port = server.server_address[1]
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                base = f"http://127.0.0.1:{port}"
                with urllib.request.urlopen(f"{base}/") as r:
                    html = r.read().decode("utf-8")
                self.assertIn("eprj3-linter", html)

                with urllib.request.urlopen(f"{base}/api/report") as r:
                    rep = json.loads(r.read().decode("utf-8"))
                self.assertEqual(rep["summary"]["total"], 4)
                self.assertFalse(rep["can_undo"])
                self.assertTrue(all(f["fixable"] for f in rep["findings"]))

                req_fix = urllib.request.Request(
                    f"{base}/api/fix",
                    data=json.dumps({"target": "all"}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req_fix) as r:
                    fix_resp = json.loads(r.read().decode("utf-8"))
                self.assertEqual(fix_resp["applied"], 4)
                self.assertEqual(fix_resp["report"]["summary"]["total"], 0)
                self.assertTrue(fix_resp["report"]["can_undo"])

                req_undo = urllib.request.Request(f"{base}/api/undo", data=b"{}", method="POST")
                with urllib.request.urlopen(req_undo) as r:
                    undo_resp = json.loads(r.read().decode("utf-8"))
                self.assertEqual(undo_resp["restored"], 2)
                self.assertEqual(undo_resp["report"]["summary"]["total"], 4)
            finally:
                server.shutdown()
                server.server_close()

    def test_mcp_stdio_server_tools(self) -> None:
        init_resp = handle_mcp_request({"jsonrpc": "2.0", "id": 1, "method": "initialize"})
        assert init_resp is not None
        self.assertEqual(init_resp["result"]["serverInfo"]["name"], "eprj3-linter")

        list_resp = handle_mcp_request({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        assert list_resp is not None
        names = {t["name"] for t in list_resp["result"]["tools"]}
        self.assertEqual(names, {"list_rules", "lint", "fix", "undo"})

        with tempfile.TemporaryDirectory() as td:
            proj_dir = Path(td) / "proj"
            shutil.copytree(CASES_DIR / "06_typec_555_breathing_led_defective", proj_dir)
            stdin_data = "\n".join(
                [
                    json.dumps(
                        {
                            "jsonrpc": "2.0",
                            "id": 10,
                            "method": "tools/call",
                            "params": {"name": "lint", "arguments": {"project_path": str(proj_dir)}},
                        }
                    ),
                    json.dumps(
                        {
                            "jsonrpc": "2.0",
                            "id": 11,
                            "method": "tools/call",
                            "params": {"name": "fix", "arguments": {"project_path": str(proj_dir), "target": "all"}},
                        }
                    ),
                    json.dumps(
                        {
                            "jsonrpc": "2.0",
                            "id": 12,
                            "method": "tools/call",
                            "params": {"name": "undo", "arguments": {"project_path": str(proj_dir)}},
                        }
                    ),
                ]
            ) + "\n"
            out = io.StringIO()
            run_mcp_stdio(io.StringIO(stdin_data), out)
            responses = [json.loads(line) for line in out.getvalue().splitlines() if line.strip()]
            self.assertEqual(len(responses), 3)
            lint_payload = json.loads(responses[0]["result"]["content"][0]["text"])
            fix_payload = json.loads(responses[1]["result"]["content"][0]["text"])
            undo_payload = json.loads(responses[2]["result"]["content"][0]["text"])
            self.assertEqual(lint_payload["summary"]["total"], 4)
            self.assertEqual(fix_payload["applied"], 4)
            self.assertEqual(fix_payload["report"]["summary"]["total"], 0)
            self.assertEqual(undo_payload["report"]["summary"]["total"], 4)

    def test_preview_export_mock_and_cache(self) -> None:
        import base64
        from unittest.mock import patch

        from eprj3_linter.preview import export_preview_image

        fake_png = b"\x89PNG\r\n\x1a\nfake-preview-bytes"
        calls: list[list[str]] = []

        def fake_run(_exe: Path, args: list[str], timeout_sec: int = 30) -> dict:
            calls.append(args)
            if args[0] == "open":
                return {"ok": True, "value": {"sessionId": "sess-123"}}
            if args[0] == "invoke":
                return {
                    "ok": True,
                    "value": {
                        "ok": True,
                        "mimeType": "image/png",
                        "base64": base64.b64encode(fake_png).decode("ascii"),
                    },
                }
            if args[0] == "session":
                return {"ok": True}
            return {"ok": False}

        with tempfile.TemporaryDirectory() as td:
            proj_dir = Path(td) / "proj"
            shutil.copytree(CASES_DIR / "05_typec_555_breathing_led_clean", proj_dir)
            with (
                patch("eprj3_linter.preview.find_lceda_cli", return_value=Path("lceda-pro.exe")),
                patch("eprj3_linter.preview._run_lceda_json", side_effect=fake_run),
            ):
                res1 = export_preview_image(proj_dir, "sch")
                self.assertTrue(res1.ok)
                self.assertTrue(res1.available)
                self.assertFalse(res1.cached)
                self.assertIsNotNone(res1.image_path)
                self.assertEqual(Path(res1.image_path).read_bytes(), fake_png)
                self.assertEqual([c[0] for c in calls], ["open", "invoke", "session"])
                self.assertIn("sess-123", calls[2])
                self.assertIn("--destroy", calls[2])

                # 第二次命中缓存，不再调用 CLI
                res2 = export_preview_image(proj_dir, "sch")
                self.assertTrue(res2.ok)
                self.assertTrue(res2.cached)
                self.assertEqual(len(calls), 3)

    def test_preview_graceful_degradation_when_cli_missing(self) -> None:
        from unittest.mock import patch

        from eprj3_linter.preview import export_preview_image

        with tempfile.TemporaryDirectory() as td:
            proj_dir = Path(td) / "proj"
            shutil.copytree(CASES_DIR / "05_typec_555_breathing_led_clean", proj_dir)
            with patch("eprj3_linter.preview.find_lceda_cli", return_value=None):
                res = export_preview_image(proj_dir, "pcb")
                self.assertFalse(res.ok)
                self.assertFalse(res.available)
                self.assertIn("lceda-pro", res.error or "")

    def test_http_serve_preview_endpoints(self) -> None:
        import base64
        from unittest.mock import patch

        fake_png = b"\x89PNG\r\n\x1a\nhttp-preview"

        def fake_run(_exe: Path, args: list[str], timeout_sec: int = 30) -> dict:
            if args[0] == "open":
                return {"ok": True, "value": {"sessionId": "sess-http"}}
            if args[0] == "invoke":
                return {
                    "ok": True,
                    "value": {
                        "ok": True,
                        "mimeType": "image/png",
                        "base64": base64.b64encode(fake_png).decode("ascii"),
                    },
                }
            return {"ok": True}

        with tempfile.TemporaryDirectory() as td:
            proj_dir = Path(td) / "proj"
            shutil.copytree(CASES_DIR / "05_typec_555_breathing_led_clean", proj_dir)

            server = create_app_server(proj_dir, host="127.0.0.1", port=0)
            port = server.server_address[1]
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                base = f"http://127.0.0.1:{port}"
                with urllib.request.urlopen(f"{base}/") as r:
                    html = r.read().decode("utf-8")
                self.assertIn("preview-panel", html)

                with patch("eprj3_linter.preview.find_lceda_cli", return_value=None):
                    with urllib.request.urlopen(f"{base}/api/preview?kind=sch") as r:
                        degraded = json.loads(r.read().decode("utf-8"))
                    self.assertFalse(degraded["ok"])
                    self.assertFalse(degraded["available"])

                with (
                    patch("eprj3_linter.preview.find_lceda_cli", return_value=Path("lceda-pro.exe")),
                    patch("eprj3_linter.preview._run_lceda_json", side_effect=fake_run),
                ):
                    with urllib.request.urlopen(f"{base}/api/preview?kind=sch") as r:
                        ok_meta = json.loads(r.read().decode("utf-8"))
                    self.assertTrue(ok_meta["ok"])
                    self.assertIn("/api/preview/image?kind=sch", ok_meta["image_url"])

                    with urllib.request.urlopen(f"{base}{ok_meta['image_url']}") as r:
                        self.assertEqual(r.headers.get("Content-Type"), "image/png")
                        self.assertEqual(r.read(), fake_png)
            finally:
                server.shutdown()
                server.server_close()

    @unittest.skipUnless(
        os.environ.get("EPRJ3_RUN_LCEDA_TESTS") == "1",
        "设置 EPRJ3_RUN_LCEDA_TESTS=1 后运行 lceda-pro 无头预览图集成校验",
    )
    def test_lceda_preview_export_real_cli(self) -> None:
        from eprj3_linter.lceda_cli import find_lceda_cli
        from eprj3_linter.preview import export_preview_image

        if find_lceda_cli() is None:
            self.skipTest("未找到 lceda-pro 可执行文件")

        with tempfile.TemporaryDirectory() as td:
            proj_dir = Path(td) / "proj"
            shutil.copytree(CASES_DIR / "05_typec_555_breathing_led_clean", proj_dir)
            for kind in ("sch", "pcb"):
                res = export_preview_image(proj_dir, kind)
                self.assertTrue(res.ok, f"{kind}: {res.error}")
                self.assertIsNotNone(res.image_path)
                data = Path(res.image_path).read_bytes()
                self.assertTrue(data.startswith(b"\x89PNG\r\n\x1a\n"), f"{kind} 不是有效 PNG")
                self.assertGreater(len(data), 2000, f"{kind} 预览图疑似空白")


if __name__ == "__main__":
    unittest.main()
