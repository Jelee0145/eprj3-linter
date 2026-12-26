"""基于同一套规则与修复引擎的 MCP Server（stdio JSON-RPC 2.0）。"""

from __future__ import annotations

import json
import math
import sys
from typing import Any, TextIO

from eprj3_linter import __version__
from eprj3_linter.autofix import undo_last_fix
from eprj3_linter.models import LintConfig
from eprj3_linter.parser import load_project
from eprj3_linter.rules.engine import default_rules
from eprj3_linter.server import InvalidTarget, apply_target, build_ui_report

TOOLS_SPEC: list[dict[str, Any]] = [
    {
        "name": "list_rules",
        "description": "列出 eprj3-linter 内置的所有审图规则、级别与是否支持生成修复方案。",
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
                "min_width_mil": {"type": "number", "exclusiveMinimum": 0, "default": 6.0},
                "min_clearance_mil": {"type": "number", "exclusiveMinimum": 0, "default": 6.0},
            },
            "required": ["project_path"],
            "additionalProperties": False,
        },
    },
    {
        "name": "fix",
        "description": "应用已确认的修复方案（修改前自动备份），并自动重跑审图校验。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_path": {"type": "string", "description": ".eprj3 工程目录或索引文件路径"},
                "target": {
                    "description": "传入 'all' 修复全部可自动修复项，或传入 0-based Issue 索引整数",
                    "oneOf": [{"const": "all"}, {"type": "integer", "minimum": 0}],
                },
            },
            "required": ["project_path", "target"],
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


class InvalidParams(ValueError):
    pass


def _threshold(arguments: dict[str, Any], key: str) -> float:
    value = arguments.get(key, 6.0)
    if type(value) in (int, float) and 0 < value <= sys.float_info.max:
        return float(value)
    raise InvalidParams(f"{key} 必须为有限正数")


def _call_tool(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    spec = next((tool for tool in TOOLS_SPEC if tool["name"] == name), None)
    if spec is None or not isinstance(arguments, dict):
        raise InvalidParams("请提供有效的工具 name 和 arguments 对象")
    schema = spec["inputSchema"]
    for key in schema.get("required", []):
        if key not in arguments:
            raise InvalidParams(f"缺少必填参数 {key}")
    if arguments.keys() - schema["properties"].keys():
        raise InvalidParams("包含未知工具参数")
    if "project_path" in arguments:
        path = arguments["project_path"]
        if not isinstance(path, str) or not path.strip() or "\x00" in path:
            raise InvalidParams("project_path 必须为非空字符串")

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
            min_trace_width_mil=_threshold(arguments, "min_width_mil"),
            min_clearance_mil=_threshold(arguments, "min_clearance_mil"),
        )
        return build_ui_report(arguments["project_path"], cfg)

    if name == "fix":
        cfg = LintConfig()
        res = apply_target(arguments["project_path"], cfg, arguments["target"])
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


def handle_mcp_request(req: Any) -> dict[str, Any] | None:
    """处理单条 JSON-RPC 2.0 请求；通知类消息返回 None。"""
    if (
        not isinstance(req, dict)
        or req.get("jsonrpc") != "2.0"
        or not isinstance(req.get("method"), str)
        or type(req.get("id")) not in (str, int, float, type(None))
        or (isinstance(req.get("id"), float) and not math.isfinite(req["id"]))
    ):
        return {"jsonrpc": "2.0", "id": None,
                "error": {"code": -32600, "message": "Invalid Request"}}
    if "id" not in req:
        return None
    req_id = req["id"]
    method = req["method"]
    params = req.get("params", {})
    try:
        if not isinstance(params, dict):
            raise InvalidParams("params 必须为对象")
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
            payload = _call_tool(params.get("name", ""), params.get("arguments", {}))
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
    except (InvalidParams, InvalidTarget) as exc:
        return {"jsonrpc": "2.0", "id": req_id,
                "error": {"code": -32602, "message": f"Invalid Params: {exc}"}}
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
        except (ValueError, RecursionError) as exc:
            resp = {
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32700, "message": f"Parse error: {exc}"},
            }
            stdout.write(json.dumps(resp) + "\n")
            stdout.flush()
            continue

        resp = handle_mcp_request(req)
        if resp is not None:
            stdout.write(json.dumps(resp) + "\n")
            stdout.flush()
    return 0
