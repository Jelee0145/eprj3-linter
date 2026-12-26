"""本地嘉立创 EDA 专业版 (lceda-pro) CLI 集成模块。

支持：
1. 自动探测本地安装的 lceda-pro.exe / easyeda-pro（优先环境变量 LCEDA_PRO_BIN，其次 D:\\LCEDA-Pro\\lceda-pro.exe 与 PATH）。
2. 调用 `lceda-pro format validate --file <path>` 对 `.esch2` / `.epcb2` 做官方格式与 Schema 辅助校验。
3. 查询 `doctor` / `mode query` 状态，并在需要时提供无头打开会话与导出扩展命令封装。
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

DEFAULT_LCEDA_CANDIDATES = (
    r"D:\LCEDA-Pro\lceda-pro.exe",
    r"C:\Program Files\LCEDA-Pro\lceda-pro.exe",
    r"C:\Program Files\EasyEDA-Pro\easyeda-pro.exe",
)


@dataclass(slots=True)
class CliValidationResult:
    """单个文件调用 `lceda-pro format validate` 的结构化结果。"""

    file_path: str
    ok: bool
    summary: dict[str, Any] = field(default_factory=dict)
    problems: list[dict[str, Any]] = field(default_factory=list)
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "file_path": self.file_path,
            "ok": self.ok,
            "summary": self.summary,
            "problems": self.problems,
            "error": self.error,
        }


def find_lceda_cli(explicit_path: str | Path | None = None) -> Path | None:
    """探测可用的 lceda-pro / easyeda-pro 可执行文件路径。"""
    if explicit_path:
        p = Path(explicit_path)
        return p if p.is_file() else None

    env_bin = os.environ.get("LCEDA_PRO_BIN")
    if env_bin:
        p = Path(env_bin)
        if p.is_file():
            return p

    for cmd in ("lceda-pro", "easyeda-pro"):
        found = shutil.which(cmd)
        if found:
            return Path(found)

    for candidate in DEFAULT_LCEDA_CANDIDATES:
        p = Path(candidate)
        if p.is_file():
            return p

    return None


def _decode_cli_output(raw: bytes) -> str:
    """解码 lceda-pro CLI 输出，优先 UTF-8，回退 GBK/CP936，最后替换非法字节。"""
    if not raw:
        return ""
    for encoding in ("utf-8-sig", "gbk", "cp936"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _run_lceda_json(cli_path: Path, args: list[str], timeout_sec: int = 30) -> dict[str, Any]:
    try:
        proc = subprocess.run(
            [str(cli_path), *args],
            capture_output=True,
            text=False,
            timeout=timeout_sec,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": {"code": "TIMEOUT", "message": f"lceda-pro {args[0]} 超时 ({timeout_sec}s)"}}
    except OSError as exc:
        return {"ok": False, "error": {"code": "OS_ERROR", "message": str(exc)}}
    stdout = _decode_cli_output(proc.stdout or b"").strip()
    stderr = _decode_cli_output(proc.stderr or b"").strip()
    # lceda-pro 正常返回单行 JSON；若包含前后置日志则提取最后一行 JSON
    for line in reversed(stdout.splitlines()):
        s = line.strip()
        if s.startswith("{") and s.endswith("}"):
            try:
                return json.loads(s)
            except json.JSONDecodeError:
                pass
    return {
        "ok": False,
        "error": {"message": stderr or stdout or f"exit code {proc.returncode}"},
    }


def check_doctor(cli_path: Path, timeout_sec: int = 15) -> dict[str, Any]:
    """查询本地编辑器桥接连通状态 (`lceda-pro doctor`)。"""
    return _run_lceda_json(cli_path, ["doctor"], timeout_sec=timeout_sec)


def query_mode(cli_path: Path, timeout_sec: int = 15) -> dict[str, Any]:
    """查询运行模式 (`lceda-pro mode query`)。"""
    return _run_lceda_json(cli_path, ["mode", "query"], timeout_sec=timeout_sec)


def validate_file(
    cli_path: Path,
    file_path: str | Path,
    *,
    lenient: bool = False,
    max_problems: int = 50,
    timeout_sec: int = 30,
) -> CliValidationResult:
    """调用 `lceda-pro format validate` 校验 `.esch2` / `.epcb2` 文件。"""
    target = Path(file_path).resolve()
    args = [
        "format",
        "validate",
        "--file",
        target.as_posix(),
        "--max-problems",
        str(max_problems),
    ]
    if lenient:
        args.extend(["--lenient", "true"])

    resp = _run_lceda_json(cli_path, args, timeout_sec=timeout_sec)
    if not resp.get("ok"):
        err = resp.get("error")
        err_msg = err.get("message") if isinstance(err, dict) else str(err)
        return CliValidationResult(
            file_path=str(target),
            ok=False,
            error=err_msg or "lceda-pro format validate 调用失败",
        )

    val = resp.get("value") or {}
    return CliValidationResult(
        file_path=str(target),
        ok=bool(val.get("ok", False)),
        summary=dict(val.get("summary") or {}),
        problems=list(val.get("problems") or []),
    )


def validate_project_files(
    project_dir: str | Path,
    *,
    cli_path: Path | None = None,
    lenient: bool = False,
) -> list[CliValidationResult]:
    """批量对工程下全部 `.esch2` / `.epcb2` / `.epan2` 执行 CLI 格式校验。"""
    exe = cli_path or find_lceda_cli()
    if exe is None:
        raise FileNotFoundError("未找到可用的 lceda-pro / easyeda-pro 可执行文件")

    root = Path(project_dir).resolve()
    if root.is_file():
        root = root.parent

    targets = sorted(
        p
        for p in root.rglob("*")
        if p.is_file() and p.suffix.lower() in {".esch2", ".epcb2", ".epan2"}
    )
    return [validate_file(exe, f, lenient=lenient) for f in targets]


def export_netlist_with_cli(
    project_path: str | Path,
    output_dir: str | Path,
    *,
    cli_path: Path | None = None,
    headless: bool = True,
    timeout_sec: int = 60,
) -> dict[str, Any]:
    """通过 `lceda-pro` 探测网表与 BOM 是否可用，当前未实现文件落盘（需要桌面桥接可用）。

    当客户端处于未启动或无图形环境限制时，返回包含错误信息的字典并确保清理会话。
    """
    exe = cli_path or find_lceda_cli()
    if exe is None:
        return {"ok": False, "error": "未找到 lceda-pro 可执行文件"}

    proj = Path(project_path).resolve()
    if proj.is_dir():
        idx = proj / f"{proj.name}.eprj3"
        if not idx.is_file():
            candidates = sorted(proj.glob("*.eprj3"))
            if candidates:
                idx = candidates[0]
        proj = idx

    out_dir = Path(output_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    open_args = ["open", "--path", proj.as_posix()]
    if headless:
        open_args.extend(["--headless", "true"])

    open_resp = _run_lceda_json(exe, open_args, timeout_sec=timeout_sec)
    if not open_resp.get("ok"):
        return {"ok": False, "stage": "open", "error": "打开工程失败，未导出网表/BOM", "response": open_resp}

    session_id = (open_resp.get("value") or {}).get("sessionId")
    if not session_id:
        return {"ok": False, "stage": "open", "error": "open 未返回 sessionId", "response": open_resp}

    try:
        js_code = (
            "const netlist = await eda.sch_ManufactureData.getNetlistFile('JLCEDA');"
            "const bom = await eda.sch_ManufactureData.getBomFile();"
            "return { hasNetlist: Boolean(netlist), hasBom: Boolean(bom) };"
        )
        inv_resp = _run_lceda_json(
            exe,
            ["invoke", "--session", str(session_id), "--code", js_code],
            timeout_sec=timeout_sec,
        )
        value = inv_resp.get("value") or {}
        if not inv_resp.get("ok"):
            reason = f"网表/BOM 调用失败，未导出文件 ({inv_resp.get('error')})"
        elif not isinstance(value, dict) or not value.get("hasNetlist") or not value.get("hasBom"):
            reason = "未获取网表或 BOM，无法导出文件"
        else:
            # invoke 只返回两个布尔值，目录中已有的文件不能作为本次导出的凭据。
            reason = "已获取网表和 BOM，但当前接口未实现文件写入，未产生导出文件"
        return {"ok": False, "error": reason, "sessionId": session_id, "invoke": inv_resp}
    finally:
        _run_lceda_json(
            exe,
            ["session", "close", "--session", str(session_id), "--destroy", "true"],
            timeout_sec=15,
        )
