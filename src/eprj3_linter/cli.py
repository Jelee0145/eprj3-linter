"""eprj3-linter 命令行入口。"""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

from eprj3_linter.lceda_cli import check_doctor, find_lceda_cli, validate_project_files
from eprj3_linter.models import LintConfig, LintReport, Severity
from eprj3_linter.parser import load_project
from eprj3_linter.rules.engine import LinterEngine, default_rules


def _positive_mil(raw: str) -> float:
    value = float(raw)
    if not math.isfinite(value) or value <= 0:
        raise argparse.ArgumentTypeError("阈值必须为有限正数")
    return value


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="eprj3-linter",
        description="嘉立创 EDA 专业版 (.eprj3) 原理图与 PCB 规则审图工具",
    )
    parser.add_argument(
        "project",
        nargs="?",
        help=".eprj3 工程目录或 .eprj3 索引文件路径",
    )
    parser.add_argument(
        "--list-rules",
        action="store_true",
        help="列出所有内置审图规则及说明后退出",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="以结构化 JSON 格式输出审图报告",
    )
    parser.add_argument(
        "--enable-rule",
        action="append",
        default=[],
        help="仅启用指定规则 ID（可多次传入）",
    )
    parser.add_argument(
        "--disable-rule",
        action="append",
        default=[],
        help="禁用指定规则 ID（可多次传入）",
    )
    parser.add_argument(
        "--min-width-mil",
        type=_positive_mil,
        default=6.0,
        help="PCB 最小线宽阈值（单位 mil，默认 6.0）",
    )
    parser.add_argument(
        "--min-clearance-mil",
        type=_positive_mil,
        default=6.0,
        help="PCB 最小安全间距阈值（单位 mil，默认 6.0）",
    )
    parser.add_argument(
        "--lceda-validate",
        action="store_true",
        help="调用本地 lceda-pro format validate 对 .esch2/.epcb2 执行官方格式辅助校验",
    )
    parser.add_argument(
        "--lceda-bin",
        type=str,
        default=None,
        help="显式指定 lceda-pro.exe 路径",
    )
    parser.add_argument(
        "--fail-on",
        choices=("error", "warning"),
        default="error",
        help="触发非零退出码的最低告警级别（默认 error）",
    )
    return parser


def _format_text_report(report: LintReport) -> str:
    lines: list[str] = []
    lines.append(f"=== eprj3-linter 审图报告: {report.project_name} ===")
    lines.append(f"工程路径: {report.project_dir}")
    lines.append(
        "统计: "
        f"原理图 {report.stats.get('schematic_docs', 0)} 页 | "
        f"PCB {report.stats.get('pcb_docs', 0)} 份 | "
        f"错误 {report.error_count} | 警告 {report.warning_count} | 提示 {report.info_count}"
    )

    if report.parse_issues:
        lines.append("\n[解析告警]")
        for issue in report.parse_issues:
            lines.append(f"  - {issue.file_path}:{issue.line_no}: {issue.message}")

    if report.findings:
        lines.append("\n[审图发现]")
        for idx, f in enumerate(report.findings, start=1):
            loc = f"{f.file_path}:{f.line_no}" if f.line_no else f.file_path
            lines.append(
                f"  {idx}. [{f.severity.value.upper()}] {f.rule_id} - {f.title}\n"
                f"     位置: {f.location or '-'} ({loc})\n"
                f"     说明: {f.message}\n"
                f"     建议: {f.suggestion or '-'}"
            )
    else:
        lines.append("\n[审图发现]\n  未发现违规项，全部启用规则通过。")

    if report.cli_validation:
        lines.append("\n[lceda-pro CLI 格式校验]")
        for item in report.cli_validation:
            status = "PASS" if item.get("ok") else "FAIL"
            err = f" ({item['error']})" if item.get("error") else ""
            lines.append(f"  - [{status}] {item['file_path']}{err}")

    return "\n".join(lines)


def _should_fail(report: LintReport, fail_on: str) -> bool:
    if report.error_count > 0:
        return True
    if fail_on == "warning" and report.warning_count > 0:
        return True
    if any(not item.get("ok", True) for item in report.cli_validation):
        return True
    return False


def _run_serve(argv: list[str]) -> int:
    from eprj3_linter.server import serve_project

    p = argparse.ArgumentParser(prog="eprj3-linter serve", description="启动 PR Review 风格本地 Web UI")
    p.add_argument("project", help=".eprj3 工程目录或索引文件路径")
    p.add_argument("--host", default="127.0.0.1", help="监听地址（默认 127.0.0.1）")
    p.add_argument("--port", type=int, default=8765, help="监听端口（默认 8765）")
    p.add_argument("--no-browser", action="store_true", help="不自动打开浏览器")
    p.add_argument("--min-width-mil", type=_positive_mil, default=6.0)
    p.add_argument("--min-clearance-mil", type=_positive_mil, default=6.0)
    args = p.parse_args(argv)
    cfg = LintConfig(
        min_trace_width_mil=args.min_width_mil,
        min_clearance_mil=args.min_clearance_mil,
    )
    serve_project(
        args.project,
        host=args.host,
        port=args.port,
        open_browser=not args.no_browser,
        config=cfg,
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    # Windows 终端下确保 UTF-8 输出不乱码
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except Exception:
            pass

    raw_args = list(sys.argv[1:] if argv is None else argv)
    if raw_args and raw_args[0] == "serve":
        return _run_serve(raw_args[1:])
    if raw_args and raw_args[0] == "mcp":
        from eprj3_linter.mcp_server import run_mcp_stdio

        return run_mcp_stdio()

    parser = _build_parser()
    args = parser.parse_args(raw_args)

    if args.list_rules:
        rules = default_rules()
        if args.json:
            print(
                json.dumps(
                    [
                        {
                            "rule_id": r.meta.rule_id,
                            "name": r.meta.name,
                            "category": r.meta.category,
                            "severity": r.meta.default_severity.value,
                            "description": r.meta.description,
                        }
                        for r in rules
                    ],
                    ensure_ascii=False,
                    indent=2,
                )
            )
        else:
            for r in rules:
                print(
                    f"{r.meta.rule_id} [{r.meta.default_severity.value}] "
                    f"({r.meta.category}) {r.meta.name}: {r.meta.description}"
                )
        return 0

    if not args.project:
        parser.error("请提供 .eprj3 工程目录或索引文件路径（或使用 --list-rules）")

    project = load_project(args.project)
    config = LintConfig(
        min_trace_width_mil=args.min_width_mil,
        min_clearance_mil=args.min_clearance_mil,
        enabled_rules=set(args.enable_rule) if args.enable_rule else None,
        disabled_rules=set(args.disable_rule),
    )

    engine = LinterEngine()
    report = engine.run(project, config)

    if args.lceda_validate:
        cli_exe = find_lceda_cli(args.lceda_bin)
        if cli_exe is None:
            report.cli_validation.append(
                {
                    "file_path": str(project.root_dir),
                    "ok": False,
                    "error": "未检测到 lceda-pro 可执行文件，请通过 --lceda-bin 或 LCEDA_PRO_BIN 指定",
                }
            )
        else:
            doctor = check_doctor(cli_exe)
            results = validate_project_files(project.root_dir, cli_path=cli_exe)
            for res in results:
                d = res.to_dict()
                d["doctor_connected"] = bool((doctor.get("value") or {}).get("connected", False))
                report.cli_validation.append(d)

    if args.json:
        print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
    else:
        print(_format_text_report(report))

    return 1 if _should_fail(report, args.fail_on) else 0


if __name__ == "__main__":
    raise SystemExit(main())
