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
from codecs import BOM_UTF8
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

from eprj3_linter.autofix import (
    BACKUP_DIR_NAME,
    FixPlan,
    apply_fix_plans,
    compute_fix_plan,
    create_backup,
    list_backups,
    undo_last_fix,
)
from eprj3_linter.mcp_server import handle_mcp_request, run_mcp_stdio
from eprj3_linter.models import LintConfig
from eprj3_linter.parser import load_project
from eprj3_linter.rules.engine import LinterEngine
from eprj3_linter.server import create_app_server

CASES_DIR = Path(__file__).resolve().parents[1] / "cases"


class FixTransactionTests(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve() / "A"
        self.root.mkdir()
        self.paths = [self.root / name for name in ("a", "b")]
        self.plans = []
        for path in self.paths:
            path.write_bytes(b"old\n")
            self.plans.append(FixPlan("test", str(path), 1, "", "old", "new", ""))

    def contents(self) -> list[bytes]:
        return [p.read_bytes() for p in self.paths]

    def test_undo_copy_only_restores_copy(self) -> None:
        result = apply_fix_plans(self.root, self.plans)
        data = json.loads(Path(result["backup_file"]).read_text(encoding="utf-8"))
        self.assertEqual(set(data["files"]), {"a", "b"})
        self.assertEqual(data["root_sha256"], sha256(self.root.as_posix().encode()).hexdigest())
        copy = shutil.copytree(self.root, self.root.parent / "B")
        self.assertEqual(undo_last_fix(copy)["restored"], 2)
        self.assertEqual([(copy / p.name).read_bytes() for p in self.paths], [b"old\n"] * 2)
        self.assertEqual(self.contents(), [b"new\n"] * 2)
        self.assertEqual(len(list_backups(self.root)), 1)

    def test_legacy_external_path_rejected_before_first_write(self) -> None:
        folder = self.root / BACKUP_DIR_NAME
        folder.mkdir()
        manifest = folder / "backup_0001_1.json"
        outside = self.root.parent / "external"
        outside.write_bytes(b"safe")
        files = {str(self.paths[0]): "restored", str(outside): "unsafe"}
        manifest.write_text(json.dumps({"files": files}), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "当前工程"):
            undo_last_fix(self.root)
        self.assertEqual(self.contents(), [b"old\n"] * 2)
        self.assertEqual(outside.read_bytes(), b"safe")
        del files[str(outside)]
        manifest.write_text(json.dumps({"files": files}), encoding="utf-8")
        self.assertEqual(undo_last_fix(self.root)["restored"], 1)
        self.assertEqual(self.paths[0].read_bytes(), b"restored")

    def test_manifest_traversal_rejected(self) -> None:
        manifest = Path(apply_fix_plans(self.root, self.plans)["backup_file"])
        data = json.loads(manifest.read_text(encoding="utf-8"))
        data["files"]["../A/b"] = data["files"].pop("b")
        manifest.write_text(json.dumps(data), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "越界"):
            undo_last_fix(self.root)
        self.assertEqual(self.contents(), [b"new\n"] * 2)

    def test_apply_and_undo_rollback_partial_second_write(self) -> None:
        write = Path.write_bytes
        for undo in (False, True):
            if undo:
                apply_fix_plans(self.root, self.plans)
            original = self.contents()
            backups = list_backups(self.root)
            writes = []

            def fail_second(path, data):
                writes.append(path)
                if len(writes) == 2:
                    write(path, data[:1])
                    raise OSError("second write")
                return write(path, data)

            with patch.object(Path, "write_bytes", fail_second), self.assertRaisesRegex(OSError, "second write"):
                if undo:
                    undo_last_fix(self.root)
                else:
                    apply_fix_plans(self.root, self.plans)
            self.assertEqual(writes[:2], self.paths)
            self.assertEqual(self.contents(), original)
            self.assertEqual(list_backups(self.root), backups)
        self.assertEqual(undo_last_fix(self.root)["restored"], 2)

    def test_stale_plan_aborts_batch(self) -> None:
        self.paths[1].write_bytes(b"edited")
        with self.assertRaisesRegex(ValueError, "冲突"):
            apply_fix_plans(self.root, self.plans)
        self.assertEqual(self.contents(), [b"old\n", b"edited"])
        self.assertFalse(list_backups(self.root))

    def test_invalid_or_overlapping_plans_do_not_create_backups(self) -> None:
        for line_no in (0, 2):
            self.plans[1].line_no = line_no
            with self.assertRaisesRegex(ValueError, "冲突"):
                apply_fix_plans(self.root, self.plans)
        with self.assertRaisesRegex(ValueError, "重叠"):
            apply_fix_plans(self.root, [self.plans[0]] * 2)
        self.assertEqual(self.contents(), [b"old\n"] * 2)
        self.assertFalse(list_backups(self.root))

    def test_corrupt_snapshot_does_not_partially_restore(self) -> None:
        manifest = Path(apply_fix_plans(self.root, self.plans)["backup_file"])
        data = json.loads(manifest.read_text(encoding="utf-8"))
        data["files"]["b"]["before_base64"] = ""
        manifest.write_text(json.dumps(data), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "备份摘要"):
            undo_last_fix(self.root)
        self.assertEqual(self.contents(), [b"new\n"] * 2)
        self.assertEqual(list_backups(self.root), [manifest])

    def test_undo_refuses_later_edit(self) -> None:
        apply_fix_plans(self.root, self.plans)
        self.paths[1].write_bytes(b"edited")
        with self.assertRaisesRegex(ValueError, "撤销冲突"):
            undo_last_fix(self.root)
        self.assertEqual(self.contents(), [b"new\n", b"edited"])
        self.assertEqual(len(list_backups(self.root)), 1)

    def test_byte_round_trip_and_multiple_edits(self) -> None:
        path = self.paths[0]
        raw = BOM_UTF8 + b"old\r\nuntouched\r\nlast"
        path.write_bytes(raw)
        plans = [self.plans[0], FixPlan("test", str(path), 3, "", "last", "done", "")]
        self.assertEqual(apply_fix_plans(self.root, plans)["applied"], 2)
        self.assertEqual(path.read_bytes(), BOM_UTF8 + b"new\r\nuntouched\r\ndone")
        undo_last_fix(self.root)
        self.assertEqual(sha256(path.read_bytes()).digest(), sha256(raw).digest())

    def test_concurrent_backups_have_unique_names(self) -> None:
        with ThreadPoolExecutor(max_workers=4) as pool:
            snapshots = list(pool.map(lambda _: create_backup(self.root, self.paths), range(8)))
        self.assertEqual(len({p.parent for p in snapshots}), 8)
        self.assertCountEqual(list_backups(self.root), snapshots)

    def test_rotated_long_silk_and_localized_cc(self) -> None:
        shutil.copytree(CASES_DIR / "06_typec_555_breathing_led_defective", self.root, dirs_exist_ok=True)
        cfg = LintConfig()
        project = load_project(self.root)
        finding = next(f for f in LinterEngine().run(project, cfg).findings if f.rule_id == "PCB-SILK-001")
        path = Path(finding.file_path)
        lines = path.read_text(encoding="utf-8-sig").splitlines()
        idx = finding.line_no - 1
        header, payload = lines[idx].split("||", 1)
        record = json.loads(payload.rstrip("|"))
        record.update(angle=90, value="LONG_ROTATED_SILK", text="LONG_ROTATED_SILK")
        lines[idx] = header + "||" + json.dumps(record) + "|"
        path.write_bytes("\n".join(lines).encode())
        project = load_project(self.root)
        findings = LinterEngine().run(project, cfg).findings
        self.assertTrue(any(f.rule_id == "SCH-CC-001" for f in findings))
        self.assertTrue(any(f.rule_id == "PCB-SILK-001" and "LONG_ROTATED" in f.metadata["text"] for f in findings))
        # 另一块无焊盘的 PCB 不应影响当前板的避让计算。
        from dataclasses import replace

        project.pcbs.append(replace(project.pcbs[0], file_path=self.root / "other.epcb2", pads=[]))
        plans = []
        for finding in findings:
            finding.title = "Translated title"
            plan = compute_fix_plan(finding, project, cfg)
            self.assertIsNotNone(plan)
            plans.append(plan)
        raw = path.read_bytes()
        path.write_bytes(raw + b"\n")
        with self.assertRaisesRegex(ValueError, "过期"):
            apply_fix_plans(self.root, plans)
        path.write_bytes(raw)
        apply_fix_plans(self.root, plans)
        self.assertFalse(LinterEngine().run(load_project(self.root), cfg).findings)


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
