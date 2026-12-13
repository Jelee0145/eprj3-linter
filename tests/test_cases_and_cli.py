"""端到端案例回归测试与 lceda-pro CLI 集成测试。"""

from __future__ import annotations

import io
import json
import os
import time
import unittest
from contextlib import redirect_stdout
from pathlib import Path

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
