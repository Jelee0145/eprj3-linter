"""高确定性自动修复引擎：支持修改前自动备份、生成行级 Diff 预览与一键撤销。"""

from __future__ import annotations

import base64
import json
import threading
import time
from codecs import BOM_UTF8
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
from pathlib import Path, PureWindowsPath
from secrets import token_hex
from typing import Any, Iterator

from eprj3_linter.models import Eprj3Project, Finding, LintConfig
from eprj3_linter.rules.base import pad_axis_aligned_bbox_mil
from eprj3_linter.rules.pcb_silk_pad import _boxes_overlap, _estimate_text_bbox_mil, _pad_matches_silk_layer
from eprj3_linter.rules.sch_typec_cc import _RES_DES_RE

_TRANSACTION_LOCK = threading.RLock()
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
    before_sha256: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "rule_id": self.rule_id,
            "file_path": self.file_path,
            "line_no": self.line_no,
            "description": self.description,
            "before_line": self.before_line,
            "after_line": self.after_line,
            "diff_text": self.diff_text,
            "before_sha256": self.before_sha256,
        }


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

    raw = target_file.read_bytes()
    lines = raw.decode("utf-8-sig").splitlines()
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
                before_sha256=sha256(raw).hexdigest(),
                diff_text=_make_diff(str(target_file), finding.line_no, before, after),
            )
        return None

    # 2. PCB-SILK-001: 丝印文字压焊盘 -> 自动将丝印 Y 坐标移出焊盘外接框
    if finding.rule_id == "PCB-SILK-001" and finding.metadata.get("pad_id"):
        pad_id = str(finding.metadata["pad_id"])
        pcb = next((board for board in project.pcbs if Path(board.file_path) == target_file), None)
        if pcb is None or not any(p.id == pad_id for p in pcb.pads):
            return None
        matched_txt = next(
            (t for t in pcb.texts if t.id == finding.element_id and t.line_no == finding.line_no), None
        )
        if matched_txt is not None:
            xmin, ymin, xmax, ymax = _estimate_text_bbox_mil(matched_txt)
            half_h = (ymax - ymin) / 2
            margin = config.silk_pad_margin_mil
            new_y = matched_txt.y_mil
            # 按焊盘上边界扫描，移动后也不能压到相邻焊盘。
            boxes = [
                pad_axis_aligned_bbox_mil(p)
                for p in pcb.pads
                if _pad_matches_silk_layer(p, matched_txt.layer_id)
            ]
            for box in sorted(boxes, key=lambda b: b[1], reverse=True):
                if _boxes_overlap((xmin, new_y - half_h, xmax, new_y + half_h), box, margin):
                    new_y = round(box[1] - half_h - max(15.0, margin + 0.01), 2)
            after = _update_record_payload(before, {"y": new_y})
            if after and after != before:
                return FixPlan(
                    rule_id=finding.rule_id,
                    file_path=str(target_file),
                    line_no=finding.line_no,
                    description=f"将丝印 `{matched_txt.text}` 移至焊盘上方安全位置 (y={new_y} mil)",
                    before_line=before,
                    after_line=after,
                    before_sha256=sha256(raw).hexdigest(),
                    diff_text=_make_diff(str(target_file), finding.line_no, before, after),
                )
        return None

    # 3. SCH-CC-001: 已有接地电阻但阻值非 5.1k -> 自动修正 Value 属性为 5.1k
    if finding.rule_id == "SCH-CC-001":
        # finding.line_no 指向 COMPONENT 行，向下查找该元件的 ATTR(key="Value") 行
        comp_id = finding.element_id
        for sch in project.schematics:
            if str(sch.file_path) != str(target_file):
                continue
            for comp in sch.components:
                # 缺失下拉或共网的告警指向连接器，只有阻值告警指向电阻。
                if comp.id != comp_id or comp.line_no != finding.line_no:
                    continue
                if _RES_DES_RE.match(comp.designator.strip()) or "RES" in comp.device_name.upper():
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
                                        before_sha256=sha256(raw).hexdigest(),
                                        diff_text=_make_diff(str(target_file), attr.line_no, a_before, a_after),
                                    )
        return None

    return None


def _target(root: Path, path: Path) -> Path:
    resolved = path.resolve()
    if ".." in path.parts or not resolved.is_relative_to(root) or resolved == root:
        raise ValueError(f"\u8DEF\u5F84\u8D8A\u754C\uFF0C\u76EE\u6807\u4E0D\u5728\u5F53\u524D\u5DE5\u7A0B\u5185: {path}")
    if resolved.relative_to(root).parts[0].casefold() == BACKUP_DIR_NAME.casefold():
        raise ValueError(f"\u7981\u6B62\u5199\u5165\u5907\u4EFD\u76EE\u5F55: {path}")
    if not resolved.is_file():
        raise ValueError(f"\u6587\u4EF6\u51B2\u7A81\uFF0C\u76EE\u6807\u7F3A\u5931: {path}")
    if resolved.stat().st_nlink > 1:
        raise ValueError(f"\u62D2\u7EDD\u5199\u5165\u53EF\u80FD\u8DE8\u5DE5\u7A0B\u7684\u786C\u94FE\u63A5: {path}")
    return resolved


def _backup_dir(project_root: Path) -> Path:
    folder = project_root.resolve() / BACKUP_DIR_NAME
    if folder.resolve() != folder:
        raise ValueError(f"\u5907\u4EFD\u76EE\u5F55\u91CD\u5B9A\u5411: {folder}")
    return folder


def list_backups(project_root: Path) -> list[Path]:
    folder = _backup_dir(project_root)
    legacy = sorted(folder.glob("backup_*.json"))
    return legacy + sorted(folder.glob("backup_*/manifest.json"))


def _snapshot(root: Path, before: dict[Path, bytes], after: dict[Path, bytes]) -> Path:
    # \u6307\u7EB9\u4EC5\u8BB0\u5F55\u6765\u6E90\u3002\u5DE5\u7A0B\u590D\u5236\u540E\uFF0C\u6240\u6709\u76F8\u5BF9\u8DEF\u5F84\u90FD\u4EE5\u8C03\u7528\u8005\u4F20\u5165\u7684\u6839\u76EE\u5F55\u4E3A\u51C6\u3002
    data = {
        "version": 2,
        "created_at": time.time(),
        "root_sha256": sha256(root.as_posix().encode()).hexdigest(),
        "files": {
            path.relative_to(root).as_posix(): {
                "before_sha256": sha256(raw).hexdigest(),
                "after_sha256": sha256(after[path]).hexdigest(),
                "before_base64": base64.b64encode(raw).decode("ascii"),
            }
            for path, raw in before.items()
        },
    }
    folder = _backup_dir(root)
    folder.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    directory = folder / f"backup_{stamp}_{token_hex(6)}"
    directory.mkdir(exist_ok=False)
    pending = directory / "pending.json"
    try:
        pending.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    except BaseException:
        _discard(pending)
        raise
    return pending


def _discard(pending: Path) -> None:
    with suppress(OSError):
        pending.unlink(missing_ok=True)
        pending.parent.rmdir()


def create_backup(project_root: Path, files: list[Path]) -> Path:
    root = project_root.resolve()
    with _TRANSACTION_LOCK:
        targets = [_target(root, path) for path in files]
        before = {path: path.read_bytes() for path in targets}
        pending = _snapshot(root, before, before)
        return pending.rename(pending.with_name("manifest.json"))


@contextmanager
def _commit(root: Path, before: dict[Path, bytes], after: dict[Path, bytes]) -> Iterator[None]:
    # \u5FEB\u7167\u53D1\u5E03\u6216\u64A4\u9500\u8BB0\u5F55\u5220\u9664\u4E5F\u5C5E\u4E8E\u4E8B\u52A1\uFF0C\u5931\u8D25\u65F6\u540C\u6837\u56DE\u6EDA\u3002
    attempted = []
    try:
        for path, raw in after.items():
            if _target(root, path) != path or path.read_bytes() != before[path]:
                raise ValueError(f"\u63D0\u4EA4\u51B2\u7A81\uFF0C\u6587\u4EF6\u5DF2\u53D8\u5316: {path}")
            attempted.append(path)  # \u5199\u5165\u53EF\u80FD\u5148\u622A\u65AD\u6587\u4EF6\u518D\u629B\u9519
            if path.write_bytes(raw) != len(raw):
                raise OSError(f"\u5199\u5165\u4E0D\u5B8C\u6574: {path}")
        yield
    except BaseException as error:
        failed = []
        for path in reversed(attempted):
            try:
                if _target(root, path) != path:
                    raise ValueError(f"\u56DE\u6EDA\u8DEF\u5F84\u53D8\u5316: {path}")
                if path.read_bytes() != before[path]:
                    path.write_bytes(before[path])
                    if path.read_bytes() != before[path]:
                        raise OSError(f"\u56DE\u6EDA\u4E0D\u5B8C\u6574: {path}")
            except Exception as exc:
                failed.append(f"{path}: {exc}")
        if failed:
            raise _RollbackError("\u56DE\u6EDA\u5931\u8D25: " + ", ".join(failed)) from error
        raise


class _RollbackError(OSError):
    """\u4FDD\u7559\u672A\u53D1\u5E03\u5FEB\u7167\u4F9B\u4EBA\u5DE5\u6062\u590D\u3002"""


def _render(path: Path, raw: bytes, plans: list[FixPlan]) -> bytes:
    lines = raw.decode("utf-8-sig").splitlines(keepends=True)
    digest = sha256(raw).hexdigest()
    changes: dict[int, str] = {}
    for plan in plans:
        idx = plan.line_no - 1
        if not 0 <= idx < len(lines) or (plan.before_sha256 is not None and plan.before_sha256 != digest):
            raise ValueError(f"\u4FEE\u590D\u51B2\u7A81\uFF0C\u65B9\u6848\u5DF2\u8FC7\u671F\u6216\u884C\u53F7\u65E0\u6548: {path}:{plan.line_no}")
        line = lines[idx].rstrip("\r\n")
        if line != plan.before_line or idx in changes or any(c in plan.after_line for c in "\r\n"):
            raise ValueError(f"\u4FEE\u590D\u51B2\u7A81\uFF0C\u539F\u59CB\u884C\u5DF2\u53D8\u5316\u6216\u65B9\u6848\u91CD\u53E0: {path}:{plan.line_no}")
        changes[idx] = plan.after_line + lines[idx][len(line):]
    for idx, replacement in changes.items():
        lines[idx] = replacement
    return (BOM_UTF8 if raw.startswith(BOM_UTF8) else b"") + "".join(lines).encode("utf-8")


def apply_fix_plans(project_root: Path, plans: list[FixPlan]) -> dict[str, Any]:
    """\u5168\u90E8\u65B9\u6848\u901A\u8FC7\u6821\u9A8C\u540E\u624D\u5907\u4EFD\u3001\u63D0\u4EA4\u3002"""
    if not plans:
        return {"applied": 0, "backup_file": None}
    root = project_root.resolve()
    with _TRANSACTION_LOCK:
        grouped: dict[Path, list[FixPlan]] = {}
        for plan in plans:
            path = _target(root, Path(plan.file_path))
            grouped.setdefault(path, []).append(plan)
        before = {path: path.read_bytes() for path in grouped}
        after = {path: _render(path, before[path], group) for path, group in grouped.items()}
        pending = _snapshot(root, before, after)
        try:
            with _commit(root, before, after):
                backup = pending.rename(pending.with_name("manifest.json"))
        except _RollbackError:
            raise
        except BaseException:
            _discard(pending)
            raise
        return {"applied": len(plans), "backup_file": str(backup)}


def undo_last_fix(project_root: Path) -> dict[str, Any]:
    """\u9010\u9879\u9A8C\u8BC1\u5F52\u5C5E\u3001\u5907\u4EFD\u5B8C\u6574\u6027\u548C\u4FEE\u590D\u540E\u6458\u8981\uFF0C\u518D\u7EDF\u4E00\u64A4\u9500\u3002"""
    root = project_root.resolve()
    with _TRANSACTION_LOCK:
        backups = list_backups(root)
        if not backups:
            return {"restored": 0, "message": "\u6CA1\u6709\u53EF\u64A4\u9500\u7684\u4FEE\u590D\u5907\u4EFD"}
        latest = backups[-1]
        if latest.resolve() != latest:
            raise ValueError(f"\u5907\u4EFD\u8DEF\u5F84\u91CD\u5B9A\u5411: {latest}")
        data = json.loads(latest.read_text(encoding="utf-8"))
        legacy = latest.parent == _backup_dir(root)
        if not legacy and data.get("version") != 2:
            raise ValueError("\u4E0D\u652F\u6301\u7684\u5907\u4EFD\u7248\u672C")
        current: dict[Path, bytes] = {}
        originals: dict[Path, bytes] = {}
        for name, entry in data["files"].items():
            if legacy:
                if not Path(name).is_absolute() or not isinstance(entry, str):
                    raise ValueError(f"\u65E7\u7248\u5907\u4EFD\u683C\u5F0F\u9519\u8BEF: {name}")
                path = _target(root, Path(name))
                original = entry.encode("utf-8")
            else:
                if PureWindowsPath(name).anchor or "\\" in name or ":" in name:
                    raise ValueError(f"\u975E\u6CD5\u5907\u4EFD\u76F8\u5BF9\u8DEF\u5F84: {name}")
                path = _target(root, root / name)
                original = base64.b64decode(entry["before_base64"], validate=True)
                if sha256(original).hexdigest() != entry["before_sha256"]:
                    raise ValueError(f"\u5907\u4EFD\u6458\u8981\u4E0D\u5339\u914D: {name}")
            if path in current:
                raise ValueError(f"\u5907\u4EFD\u76EE\u6807\u91CD\u590D: {name}")
            current[path] = path.read_bytes()
            if not legacy and sha256(current[path]).hexdigest() != entry["after_sha256"]:
                raise ValueError(f"\u64A4\u9500\u51B2\u7A81\uFF0C\u4FEE\u590D\u540E\u6587\u4EF6\u5DF2\u4FEE\u6539: {name}")
            originals[path] = original
        with _commit(root, current, originals):
            latest.unlink()
        if not legacy:
            with suppress(OSError):
                latest.parent.rmdir()
        return {"restored": len(originals), "backup_file": str(latest)}
