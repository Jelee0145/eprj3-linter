"""端到端案例回归测试与 lceda-pro CLI 集成测试。"""

from __future__ import annotations

import io
import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from http.client import HTTPConnection
from pathlib import Path
from unittest.mock import patch

from eprj3_linter.lceda_cli import export_netlist_with_cli
from eprj3_linter.mcp_server import handle_mcp_request, run_mcp_stdio
from eprj3_linter.preview import export_preview_image
from eprj3_linter.server import create_app_server

from eprj3_linter.cli import main
from eprj3_linter.lceda_cli import find_lceda_cli, validate_project_files

CASES_DIR = Path(__file__).resolve().parents[1] / "cases"


def _run_cli_json(case_name: str, extra_args: list[str] | None = None) -> tuple[int, dict, float]:
    buf = io.StringIO()
    args = [str(CASES_DIR / case_name), "--json", *(extra_args or [])]
    t0 = time.perf_counter()
    with redirect_stdout(buf):
        code = main(args)
    elapsed = time.perf_counter() - t0
    return code, json.loads(buf.getvalue()), elapsed


class CasesAndCliTests(unittest.TestCase):
    def test_case_01_typec_wrong_cc_resistance(self) -> None:
        code, data, elapsed = _run_cli_json("01_typec_wrong_cc_resistance")
        self.assertEqual(code, 1)
        self.assertLess(elapsed, 2.0)
        rule_ids = {f["rule_id"] for f in data["findings"]}
        self.assertEqual(rule_ids, {"SCH-CC-001"})

    def test_case_02_pcb_silk_and_width_violations(self) -> None:
        code, data, elapsed = _run_cli_json("02_pcb_silk_and_width_violations")
        self.assertEqual(code, 1)
        self.assertLess(elapsed, 2.0)
        rule_ids = {f["rule_id"] for f in data["findings"]}
        self.assertEqual(rule_ids, {"PCB-SILK-001", "PCB-TRACE-001"})

    def test_case_03_power_pin_floating(self) -> None:
        code, data, elapsed = _run_cli_json("03_power_pin_floating")
        self.assertEqual(code, 1)
        self.assertLess(elapsed, 2.0)
        rule_ids = {f["rule_id"] for f in data["findings"]}
        self.assertEqual(rule_ids, {"SCH-PWR-001"})

    def test_case_04_clean_reference_board(self) -> None:
        code, data, elapsed = _run_cli_json("04_clean_reference_board", ["--fail-on", "warning"])
        self.assertEqual(code, 0)
        self.assertLess(elapsed, 2.0)
        self.assertEqual(data["summary"]["total"], 0)
        self.assertEqual(data["summary"]["parse_issues"], 0)

    def test_case_05_typec_555_breathing_led_clean(self) -> None:
        code, data, elapsed = _run_cli_json(
            "05_typec_555_breathing_led_clean", ["--fail-on", "warning"]
        )
        self.assertEqual(code, 0)
        self.assertLess(elapsed, 2.0)
        self.assertEqual(data["summary"]["total"], 0)
        self.assertEqual(data["summary"]["parse_issues"], 0)

    def test_case_06_typec_555_breathing_led_defective(self) -> None:
        code, data, elapsed = _run_cli_json("06_typec_555_breathing_led_defective")
        self.assertEqual(code, 1)
        self.assertLess(elapsed, 2.0)
        rule_ids = {f["rule_id"] for f in data["findings"]}
        self.assertEqual(rule_ids, {"SCH-CC-001", "PCB-SILK-001", "PCB-TRACE-001"})

    def test_list_rules_cli(self) -> None:
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = main(["--list-rules", "--json"])
        self.assertEqual(code, 0)
        rules = json.loads(buf.getvalue())
        ids = {r["rule_id"] for r in rules}
        self.assertEqual(ids, {"SCH-CC-001", "SCH-PWR-001", "PCB-SILK-001", "PCB-TRACE-001"})

    def _copy_case(self) -> Path:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        src = CASES_DIR / "01_typec_wrong_cc_resistance"
        return shutil.copytree(src, Path(tmp.name) / src.name)

    def test_http_invalid_fix_never_writes(self) -> None:
        project = self._copy_case()

        def snapshot():
            return {p: p.read_bytes() for p in project.rglob('*') if p.is_file()}

        before = snapshot()
        server = create_app_server(project, port=0)
        self.addCleanup(server.server_close)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        bodies = [
            b'', b'{', b'\xff', b'null', b'[]', b'{}', b'1',
            b'{"target":false,"target":"all"}', b'{"target":"all","x":NaN}',
        ]
        bodies.extend(json.dumps({'target': t}).encode() for t in (True, False, -1, 0.0, '0', 'bad', None, 999))
        for body in bodies:
            with self.subTest(body=body):
                conn = HTTPConnection(*server.server_address, timeout=5)
                try:
                    conn.request('POST', '/api/fix', body, {'Content-Type': 'application/json'})
                    response = conn.getresponse()
                    self.assertEqual(response.status, 400)
                    self.assertTrue(json.load(response)['error'])
                    self.assertEqual(snapshot(), before)
                finally:
                    conn.close()

    def test_mcp_invalid_requests_and_notifications(self) -> None:
        messages = [None, [], 3, 'x', {'method': 'ping', 'jsonrpc': '2.0'},
                    {'method': 'notifications/initialized', 'jsonrpc': '2.0'},
                    {'method': 'ping', 'jsonrpc': '2.0', 'id': 0}]
        out = io.StringIO()
        run_mcp_stdio(io.StringIO('\n'.join(map(json.dumps, messages))), out)
        responses = [json.loads(line) for line in out.getvalue().splitlines()]
        self.assertEqual([r['error']['code'] for r in responses[:-1]], [-32600] * 4)
        self.assertEqual(responses[-1], {'jsonrpc': '2.0', 'id': 0, 'result': {}})

    def test_mcp_invalid_params(self) -> None:
        project = self._copy_case()
        base = {'project_path': str(project)}
        args = [('fix', {}), ('fix', base), ('lint', []), ('lint', {})]
        args.extend(('fix', dict(base, target=t)) for t in (False, True, -1, 999, '0', 0.0, None))
        for key in ('min_width_mil', 'min_clearance_mil'):
            args.extend(('lint', {**base, key: v}) for v in (True, 0, -1, float('nan'), float('inf'), '6'))
        for name, arguments in args:
            with self.subTest(arguments=arguments):
                response = handle_mcp_request({
                    'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call',
                    'params': {'name': name, 'arguments': arguments},
                })
                self.assertEqual(response['error']['code'], -32602)
        self.assertFalse((project / '.eprj3_linter_backups').exists())

    def test_invalid_thresholds(self) -> None:
        for prefix in ([], ['serve']):
            for flag in ('--min-width-mil', '--min-clearance-mil'):
                for value in ('0', '-1', 'nan', 'inf'):
                    with self.subTest(flag=flag, value=value), redirect_stderr(io.StringIO()):
                        with self.assertRaises(SystemExit) as exc:
                            main([*prefix, '.', flag, value])
                        self.assertEqual(exc.exception.code, 2)

    def test_cli_timeout_preserves_json(self) -> None:
        with patch('eprj3_linter.lceda_cli.subprocess.run', side_effect=subprocess.TimeoutExpired('cli', 1)):
            code, data, _ = _run_cli_json('04_clean_reference_board', ['--lceda-validate', '--lceda-bin', __file__])
        self.assertEqual(code, 1)
        self.assertTrue(data['cli_validation'])
        for item in data['cli_validation']:
            self.assertFalse(item['ok'])
            self.assertIn('超时', item['error'])

    def test_export_without_files_fails(self) -> None:
        project = self._copy_case()
        for netlist, bom in ((False, True), (True, False), (True, True)):
            responses = [{'ok': True, 'value': {'sessionId': 'test'}},
                         {'ok': True, 'value': {'hasNetlist': netlist, 'hasBom': bom}}, {'ok': True}]
            with patch('eprj3_linter.lceda_cli._run_lceda_json', side_effect=responses) as run:
                result = export_netlist_with_cli(project, project / 'out', cli_path=Path('cli'))
                self.assertFalse(result['ok'])
                self.assertTrue(result['error'])
                self.assertEqual(run.call_args.args[1][:2], ['session', 'close'])

    def test_preview_cleanup_on_open_exception(self) -> None:
        project = self._copy_case()
        for error in (subprocess.TimeoutExpired('open', 1), RuntimeError('open failed')):
            with patch('eprj3_linter.preview._run_lceda_json', side_effect=error) as run:
                result = export_preview_image(project, 'sch', cli_path=Path('cli'), force=True)
                self.assertFalse(result.ok)
                self.assertFalse(Path(run.call_args.args[1][2]).parent.parent.exists())

    @unittest.skipUnless(
        os.environ.get("EPRJ3_RUN_LCEDA_TESTS") == "1",
        "设置 EPRJ3_RUN_LCEDA_TESTS=1 后运行 lceda-pro format validate 集成校验",
    )
    def test_lceda_cli_format_validate_all_cases(self) -> None:
        cli_bin = find_lceda_cli()
        self.assertIsNotNone(cli_bin, "未找到 lceda-pro 可执行文件")
        for case_dir in sorted(p for p in CASES_DIR.iterdir() if p.is_dir() and p.name != "real_samples"):
            results = validate_project_files(case_dir, cli_path=cli_bin)
            self.assertGreaterEqual(len(results), 2)
            for res in results:
                self.assertTrue(res.ok, f"{res.file_path} 校验失败: {res.problems or res.error}")


if __name__ == "__main__":
    unittest.main()
