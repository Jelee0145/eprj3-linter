"""高确定性自动修复引擎：支持修改前自动备份、生成行级 Diff 预览与一键撤销。"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from eprj3_linter.models import Eprj3Project, Finding, LintConfig
from eprj3_linter.rules.base import pad_axis_aligned_bbox_mil

BACKUP_DIR_NAME = ".eprj3_linter_backups"


@dataclass(slots=True)
class FixPlan:
    """单条审图 Issue 的可执行修复方案与 Diff 预览。"""

    rule_id: str
    file_path: str
    line_no: int
    description: str
    before_line: str
    after_line: str
    diff_text: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "rule_id": self.rule_id,
            "file_path": self.file_path,
            "line_no": self.line_no,
            "description": self.description,
            "before_line": self.before_line,
            "after_line": self.after_line,
            "diff_text": self.diff_text,
        }


def _read_lines_lf(file_path: Path) -> list[str]:
    return file_path.read_text(encoding="utf-8-sig").splitlines()


def _write_lines_lf(file_path: Path, lines: list[str]) -> None:
    content = "\n".join(lines) + "\n"
    with file_path.open("w", encoding="utf-8", newline="\n") as fh:
        fh.write(content)


def _update_record_payload(raw_line: str, updates: dict[str, Any]) -> str | None:
    stripped = raw_line.strip()
    has_pipe = stripped.endswith("|")
    body = stripped[:-1] if has_pipe else stripped
    if "||" not in body:
        return None
    header_str, payload_str = body.split("||", 1)
    try:
        payload = json.loads(payload_str)
    except json.JSONDecodeError:
        return None
    if not isinstance(payload, dict):
        return None
    payload.update(updates)
    new_payload_str = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    suffix = "|" if has_pipe else ""
    return f"{header_str}||{new_payload_str}{suffix}"


def _make_diff(file_path: str, line_no: int, before: str, after: str) -> str:
    return (
        f"--- a/{Path(file_path).name}\n"
        f"+++ b/{Path(file_path).name}\n"
        f"@@ -{line_no},1 +{line_no},1 @@\n"
        f"-{before}\n"
        f"+{after}"
    )


def compute_fix_plan(
    finding: Finding,
    project: Eprj3Project,
    config: LintConfig,
) -> FixPlan | None:
    """为高确定性规则生成修复方案；需人工飞线/重布线的规则返回 None。"""
    if not finding.file_path or not finding.line_no:
        return None

    target_file = Path(finding.file_path)
    if not target_file.is_file():
        return None

    lines = _read_lines_lf(target_file)
    idx = finding.line_no - 1
    if idx < 0 or idx >= len(lines):
        return None
    before = lines[idx]

    # 1. PCB-TRACE-001: 仅自动修复线宽不足（异网络间距需人工重布线）
    if finding.rule_id == "PCB-TRACE-001" and "width_mil" in finding.metadata:
        target_w = round(float(config.min_trace_width_mil), 3)
        if target_w.is_integer():
            target_w_val: int | float = int(target_w)
        else:
            target_w_val = target_w
        after = _update_record_payload(before, {"width": target_w_val})
        if after and after != before:
            return FixPlan(
                rule_id=finding.rule_id,
                file_path=str(target_file),
                line_no=finding.line_no,
                description=f"将走线线宽自动加粗至 {target_w_val} mil",
                before_line=before,
                after_line=after,
                diff_text=_make_diff(str(target_file), finding.line_no, before, after),
            )
        return None

    # 2. PCB-SILK-001: 丝印文字压焊盘 -> 自动将丝印 Y 坐标移出焊盘外接框
    if finding.rule_id == "PCB-SILK-001" and finding.metadata.get("pad_id"):
        pad_id = str(finding.metadata["pad_id"])
        matched_pad = None
        matched_txt = None
        for pcb in project.pcbs:
            if str(pcb.file_path) != str(target_file):
                continue
            for p in pcb.pads:
                if p.id == pad_id:
                    matched_pad = p
                    break
            for t in pcb.texts:
                if t.id == finding.element_id:
                    matched_txt = t
                    break
        if matched_pad is not None and matched_txt is not None:
            _, ymin, _, _ = pad_axis_aligned_bbox_mil(matched_pad)
            text_half_h = max(matched_txt.font_size_mil * 0.45, 10.0)
            new_y = round(ymin - text_half_h - 15.0, 2)
            after = _update_record_payload(before, {"y": new_y})
            if after and after != before:
                return FixPlan(
                    rule_id=finding.rule_id,
                    file_path=str(target_file),
                    line_no=finding.line_no,
                    description=f"将丝印 `{matched_txt.text}` 移至焊盘上方安全位置 (y={new_y} mil)",
                    before_line=before,
                    after_line=after,
                    diff_text=_make_diff(str(target_file), finding.line_no, before, after),
                )
        return None

    # 3. SCH-CC-001: 已有接地电阻但阻值非 5.1k -> 自动修正 Value 属性为 5.1k
    if finding.rule_id == "SCH-CC-001" and "阻值不符合 5.1k" in finding.title:
        # finding.line_no 指向 COMPONENT 行，向下查找该元件的 ATTR(key="Value") 行
        comp_id = finding.element_id
        for sch in project.schematics:
            if str(sch.file_path) != str(target_file):
                continue
            for comp in sch.components:
                if comp.id == comp_id:
                    for attr in comp.raw_attrs_rows:
                        if attr.key == "Value" and attr.line_no:
                            a_idx = attr.line_no - 1
                            if 0 <= a_idx < len(lines):
                                a_before = lines[a_idx]
                                a_after = _update_record_payload(a_before, {"value": "5.1k"})
                                if a_after and a_after != a_before:
                                    return FixPlan(
                                        rule_id=finding.rule_id,
                                        file_path=str(target_file),
                                        line_no=attr.line_no,
                                        description=f"将 {comp.designator} 阻值从 `{attr.value}` 修正为 `5.1k`",
                                        before_line=a_before,
                                        after_line=a_after,
                                        diff_text=_make_diff(str(target_file), attr.line_no, a_before, a_after),
                                    )
        return None

    return None


def _backup_dir(project_root: Path) -> Path:
    return project_root / BACKUP_DIR_NAME


def list_backups(project_root: Path) -> list[Path]:
    bdir = _backup_dir(project_root)
    if not bdir.is_dir():
        return []
    return sorted(bdir.glob("backup_*.json"))


def create_backup(project_root: Path, files: list[Path]) -> Path:
    bdir = _backup_dir(project_root)
    bdir.mkdir(parents=True, exist_ok=True)
    existing = list_backups(project_root)
    next_idx = len(existing) + 1
    snap_path = bdir / f"backup_{next_idx:04d}_{int(time.time() * 1000)}.json"
    snapshot = {
        "created_at": time.time(),
        "files": {str(f.resolve()): f.read_text(encoding="utf-8-sig") for f in files},
    }
    snap_path.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2), encoding="utf-8")
    return snap_path


def apply_fix_plans(project_root: Path, plans: list[FixPlan]) -> dict[str, Any]:
    """备份受影响文件并应用一组 FixPlan。"""
    if not plans:
        return {"applied": 0, "backup_file": None}

    unique_files = sorted({Path(p.file_path).resolve() for p in plans})
    backup_file = create_backup(project_root, unique_files)

    by_file: dict[Path, list[FixPlan]] = {}
    for plan in plans:
        by_file.setdefault(Path(plan.file_path).resolve(), []).append(plan)

    applied = 0
    for fpath, file_plans in by_file.items():
        lines = _read_lines_lf(fpath)
        for plan in file_plans:
            idx = plan.line_no - 1
            if 0 <= idx < len(lines) and lines[idx] == plan.before_line:
                lines[idx] = plan.after_line
                applied += 1
        _write_lines_lf(fpath, lines)

    return {"applied": applied, "backup_file": str(backup_file)}


def undo_last_fix(project_root: Path) -> dict[str, Any]:
    """回滚最近一次自动修复备份。"""
    backups = list_backups(project_root)
    if not backups:
        return {"restored": 0, "message": "没有可撤销的修复备份"}

    latest = backups[-1]
    data = json.loads(latest.read_text(encoding="utf-8"))
    files_map: dict[str, str] = data.get("files") or {}
    restored = 0
    for fpath_str, content in files_map.items():
        fpath = Path(fpath_str)
        with fpath.open("w", encoding="utf-8", newline="\n") as fh:
            fh.write(content)
        restored += 1

    latest.unlink(missing_ok=True)
    return {"restored": restored, "backup_file": str(latest)}
