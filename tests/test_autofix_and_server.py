"""自动修复引擎、备份/撤销、HTTP Web UI 服务与 MCP stdio Server 测试。"""

from __future__ import annotations

import io
import json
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


if __name__ == "__main__":
    unittest.main()
