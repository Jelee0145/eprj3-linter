"""基于同一套规则与修复引擎的 MCP Server（stdio JSON-RPC 2.0）。"""

from __future__ import annotations

import json
import sys
from typing import Any, TextIO

from eprj3_linter import __version__
from eprj3_linter.autofix import apply_fix_plans, compute_fix_plan, undo_last_fix
from eprj3_linter.models import LintConfig
from eprj3_linter.parser import load_project
from eprj3_linter.rules.engine import LinterEngine, default_rules
from eprj3_linter.server import build_ui_report

TOOLS_SPEC: list[dict[str, Any]] = [
    {
        "name": "list_rules",
        "description": "列出 eprj3-linter 内置的所有审图规则、级别与是否支持高确定性自动修复。",
        "inputSchema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
    },
    {
        "name": "lint",
        "description": "对指定 .eprj3 工程目录或索引文件执行审图，返回结构化 Issue 列表与可执行修复 Diff。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_path": {"type": "string", "description": ".eprj3 工程目录或索引文件路径"},
                "min_width_mil": {"type": "number", "default": 6.0},
                "min_clearance_mil": {"type": "number", "default": 6.0},
            },
            "required": ["project_path"],
            "additionalProperties": False,
        },
    },
    {
        "name": "fix",
        "description": "对高确定性 Issue 执行自动修复（修改前自动备份），并自动重跑审图校验。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_path": {"type": "string", "description": ".eprj3 工程目录或索引文件路径"},
                "target": {
                    "description": "传入 'all' 修复全部可自动修复项，或传入 0-based Issue 索引整数",
                    "default": "all",
                },
            },
            "required": ["project_path"],
            "additionalProperties": False,
        },
    },
    {
        "name": "undo",
        "description": "撤销指定 .eprj3 工程最近一次自动修复并恢复备份文件。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_path": {"type": "string", "description": ".eprj3 工程目录或索引文件路径"},
            },
            "required": ["project_path"],
            "additionalProperties": False,
        },
    },
]


def _call_tool(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    if name == "list_rules":
        auto_fix_rules = {"PCB-TRACE-001", "PCB-SILK-001", "SCH-CC-001"}
        rules = [
            {
                "rule_id": r.meta.rule_id,
                "name": r.meta.name,
                "category": r.meta.category,
                "severity": r.meta.default_severity.value,
                "auto_fixable": r.meta.rule_id in auto_fix_rules,
                "description": r.meta.description,
            }
            for r in default_rules()
        ]
        return {"rules": rules}

    if name == "lint":
        cfg = LintConfig(
            min_trace_width_mil=float(arguments.get("min_width_mil", 6.0)),
            min_clearance_mil=float(arguments.get("min_clearance_mil", 6.0)),
        )
        return build_ui_report(arguments["project_path"], cfg)

    if name == "fix":
        project = load_project(arguments["project_path"])
        cfg = LintConfig()
        report = LinterEngine().run(project, cfg)
        target = arguments.get("target", "all")
        plans = []
        if target == "all":
            for f in report.findings:
                p = compute_fix_plan(f, project, cfg)
                if p is not None:
                    plans.append(p)
        elif isinstance(target, int) and 0 <= target < len(report.findings):
            p = compute_fix_plan(report.findings[target], project, cfg)
            if p is not None:
                plans.append(p)
        res = apply_fix_plans(project.root_dir, plans)
        return {
            "applied": res["applied"],
            "backup_file": res["backup_file"],
            "report": build_ui_report(arguments["project_path"], cfg),
        }

    if name == "undo":
        project = load_project(arguments["project_path"])
        res = undo_last_fix(project.root_dir)
        return {
            "restored": res["restored"],
            "report": build_ui_report(arguments["project_path"]),
        }

    raise ValueError(f"未知工具: {name}")


def handle_mcp_request(req: dict[str, Any]) -> dict[str, Any] | None:
    """处理单条 JSON-RPC 2.0 请求；通知类消息返回 None。"""
    req_id = req.get("id")
    method = req.get("method", "")
    params = req.get("params") or {}

    if req_id is None and method.startswith("notifications/"):
        return None

    try:
        if method == "initialize":
            result: Any = {
                "protocolVersion": "2024-11-05",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "eprj3-linter", "version": __version__},
            }
        elif method == "ping":
            result = {}
        elif method == "tools/list":
            result = {"tools": TOOLS_SPEC}
        elif method == "tools/call":
            tool_name = str(params.get("name", ""))
            tool_args = dict(params.get("arguments") or {})
            payload = _call_tool(tool_name, tool_args)
            result = {
                "content": [
                    {
                        "type": "text",
                        "text": json.dumps(payload, ensure_ascii=False, indent=2),
                    }
                ]
            }
        else:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32601, "message": f"Method not found: {method}"},
            }
        return {"jsonrpc": "2.0", "id": req_id, "result": result}
    except Exception as exc:  # noqa: BLE001
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32000, "message": str(exc)},
        }


def run_mcp_stdio(
    in_stream: TextIO | None = None,
    out_stream: TextIO | None = None,
) -> int:
    """启动 stdio 模式 MCP Server。"""
    stdin = in_stream or sys.stdin
    stdout = out_stream or sys.stdout
    for raw in stdin:
        line = raw.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError as exc:
            resp = {
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32700, "message": f"Parse error: {exc}"},
            }
            stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            stdout.flush()
            continue

        resp = handle_mcp_request(req)
        if resp is not None:
            stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            stdout.flush()
    return 0
