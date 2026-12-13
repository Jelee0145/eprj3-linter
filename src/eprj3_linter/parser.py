"""嘉立创 EDA 专业版 (.eprj3) 工程文件夹与逐行 JSON 流解析器。"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

from eprj3_linter.models import (
    LAYER_BOTTOM,
    LAYER_TOP,
    PCB_MIL_TO_MM,
    SCH_UNIT_TO_MM,
    DocHead,
    Eprj3Project,
    ParseIssue,
    PcbComponent,
    PcbDocument,
    PcbLine,
    PcbNet,
    PcbPad,
    PcbText,
    PcbVia,
    ProjectIndex,
    RawRecord,
    SchAttribute,
    SchComponent,
    SchDocument,
    SchPin,
    SchWireGroup,
    SchWireSegment,
)


def _as_bool(value: Any, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes"}
    return default


def _as_float(value: Any, default: float = 0.0) -> float:
    if value is None:
        return default
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _as_int(value: Any, default: int = 0) -> int:
    if value is None:
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _parse_keyed_id(raw_id: Any) -> list[Any] | None:
    if isinstance(raw_id, list):
        return raw_id
    if isinstance(raw_id, str) and raw_id.startswith("["):
        try:
            parsed = json.loads(raw_id)
            if isinstance(parsed, list):
                return parsed
        except json.JSONDecodeError:
            return None
    return None


def parse_record_stream(
    file_path: Path,
) -> tuple[DocHead | None, list[RawRecord], list[ParseIssue]]:
    """解析单个 `.esch2` / `.epcb2` / `.esym` 逐行 JSON 流文件。

    格式规范：
    - 每条记录占一行，形如 `{"type":...,"ticket":...,"id":...}||{...}|`
    - 载荷为空字符串 (`||""` 或 `DELETE_DOC`) 表示删除标记
    - 同 `(type, id)` 遵循最终一致性：取 `ticket` 更大者；`ticket` 相同时取 `client` 更小者
    """
    issues: list[ParseIssue] = []
    doc_deleted = False

    # 按 DOCHEAD 划分子文档作用域：内嵌 SYMBOL / FOOTPRINT / DEVICE / BLOB 与主文档 (SCH_PAGE / PCB) 隔离
    # scopes[scope_idx] = (doc_head, merged_dict, anonymous_list)
    scopes: list[
        tuple[
            DocHead | None,
            dict[tuple[str, str], tuple[int, str, bool, RawRecord | None]],
            list[RawRecord],
        ]
    ] = [(None, {}, [])]
    current_scope = 0

    text = file_path.read_text(encoding="utf-8-sig")
    for line_no, raw_line in enumerate(text.splitlines(), start=1):
        line = raw_line.strip()
        if not line:
            continue

        if "||" not in line:
            issues.append(
                ParseIssue(
                    file_path=str(file_path),
                    line_no=line_no,
                    message="记录行缺少 '||' 外壳/载荷分隔符",
                )
            )
            continue

        header_str, payload_str = line.split("||", 1)
        if payload_str.endswith("|"):
            payload_str = payload_str[:-1]
        try:
            header = json.loads(header_str)
        except json.JSONDecodeError as exc:
            issues.append(
                ParseIssue(
                    file_path=str(file_path),
                    line_no=line_no,
                    message=f"外壳 JSON 解析失败: {exc}",
                )
            )
            continue

        if not isinstance(header, dict):
            issues.append(
                ParseIssue(
                    file_path=str(file_path),
                    line_no=line_no,
                    message="外壳不是 JSON 对象",
                )
            )
            continue

        rec_type = str(header.get("type", "")).strip()
        if not rec_type:
            issues.append(
                ParseIssue(
                    file_path=str(file_path),
                    line_no=line_no,
                    message="外壳缺少 type 字段",
                )
            )
            continue

        ticket = _as_int(header.get("ticket"), 0)
        rec_id_raw = header.get("id")
        rec_id = str(rec_id_raw) if rec_id_raw is not None else None
        cur_doc_head, merged, anonymous_records = scopes[current_scope]
        header_client = str(header.get("client") or (cur_doc_head.client if cur_doc_head else ""))

        if rec_type == "DELETE_DOC":
            doc_deleted = True
            continue

        try:
            payload = json.loads(payload_str) if payload_str else ""
        except json.JSONDecodeError as exc:
            issues.append(
                ParseIssue(
                    file_path=str(file_path),
                    line_no=line_no,
                    message=f"载荷 JSON 解析失败: {exc}",
                )
            )
            continue

        if rec_type == "DOCHEAD":
            if not isinstance(payload, dict):
                issues.append(
                    ParseIssue(
                        file_path=str(file_path),
                        line_no=line_no,
                        message="DOCHEAD 载荷不是 JSON 对象",
                    )
                )
                continue
            new_doc_head = DocHead(
                doc_type=str(payload.get("docType", "")),
                uuid=str(payload.get("uuid", "")),
                client=str(payload.get("client", "")),
                ticket=_as_int(payload.get("ticket"), ticket),
                update_time=payload.get("updateTime"),
                version=payload.get("version"),
                edit_version=payload.get("editVersion"),
            )
            if cur_doc_head is None and not merged and not anonymous_records:
                scopes[current_scope] = (new_doc_head, merged, anonymous_records)
            else:
                scopes.append((new_doc_head, {}, []))
                current_scope = len(scopes) - 1
            continue

        is_deleted = payload == "" or payload is None
        if not is_deleted and not isinstance(payload, dict):
            issues.append(
                ParseIssue(
                    file_path=str(file_path),
                    line_no=line_no,
                    message=f"记录 {rec_type} 的载荷既非对象也非删除空串",
                )
            )
            continue

        record = (
            None
            if is_deleted
            else RawRecord(
                record_type=rec_type,
                record_id=rec_id,
                ticket=ticket,
                client=header_client,
                payload=payload,
                line_no=line_no,
                file_path=str(file_path),
            )
        )

        if rec_id is None:
            if record is not None:
                anonymous_records.append(record)
            continue

        key = (rec_type, rec_id)
        existing = merged.get(key)
        if existing is None:
            merged[key] = (ticket, header_client, is_deleted, record)
        else:
            old_ticket, old_client, _, _ = existing
            if ticket > old_ticket or (ticket == old_ticket and header_client < old_client):
                merged[key] = (ticket, header_client, is_deleted, record)

    # 选取主文档作用域：优先 SCH_PAGE / PCB / SHEET，否则取最后一个带 DOCHEAD 的作用域
    main_idx = 0
    for idx, (dh, _, _) in enumerate(scopes):
        if dh is not None and dh.doc_type.upper() in {"SCH_PAGE", "PCB", "SHEET"}:
            main_idx = idx
    if main_idx == 0:
        for idx, (dh, _, _) in enumerate(scopes):
            if dh is not None:
                main_idx = idx

    main_doc_head, main_merged, main_anonymous = scopes[main_idx]

    if doc_deleted:
        return main_doc_head, [], issues

    records = [entry[3] for entry in main_merged.values() if not entry[2] and entry[3] is not None]
    records.extend(main_anonymous)
    records.sort(key=lambda r: r.line_no)
    return main_doc_head, records, issues


def _norm_sch_y(value: float, y_axis_direction: str | None) -> float:
    """按 TYAxisDirection 规范将原理图局部 Y 轴归一化到屏幕坐标系（Y 向下）。"""
    if y_axis_direction == "up":
        return -value
    return value


def _build_sch_document(
    file_path: Path,
    doc_head: DocHead | None,
    records: list[RawRecord],
) -> SchDocument:
    title = file_path.stem
    schematic_uuid = ""
    components_by_id: dict[str, SchComponent] = {}
    pins_by_id: dict[str, SchPin] = {}
    wires_by_id: dict[str, SchWireGroup] = {}
    wire_lines: list[SchWireSegment] = []
    attributes: list[SchAttribute] = []

    for rec in records:
        p = rec.payload
        rec_id = rec.record_id or ""
        y_dir = p.get("yAxisDirection")

        if rec.record_type == "META":
            if p.get("title"):
                title = str(p["title"])
            if p.get("schematic"):
                schematic_uuid = str(p["schematic"])

        elif rec.record_type == "COMPONENT":
            x = _as_float(p.get("x"))
            y = _norm_sch_y(_as_float(p.get("y")), y_dir)
            raw_attrs = p.get("attrs")
            attrs_dict: dict[str, str] = {}
            if isinstance(raw_attrs, dict):
                attrs_dict = {str(k): str(v) for k, v in raw_attrs.items() if v is not None}
            components_by_id[rec_id] = SchComponent(
                id=rec_id,
                part_id=str(p.get("partId", "")),
                x=x,
                y=y,
                x_mm=x * SCH_UNIT_TO_MM,
                y_mm=y * SCH_UNIT_TO_MM,
                rotation=_as_float(p.get("rotation")),
                is_mirror=_as_bool(p.get("isMirror")),
                attrs=attrs_dict,
                line_no=rec.line_no,
            )

        elif rec.record_type == "PIN":
            x = _as_float(p.get("x"))
            y = _norm_sch_y(_as_float(p.get("y")), y_dir)
            pins_by_id[rec_id] = SchPin(
                id=rec_id,
                part_id=str(p.get("partId", "")),
                x=x,
                y=y,
                x_mm=x * SCH_UNIT_TO_MM,
                y_mm=y * SCH_UNIT_TO_MM,
                length=_as_float(p.get("length"), 2.0),
                rotation=_as_float(p.get("rotation")),
                line_no=rec.line_no,
            )

        elif rec.record_type == "WIRE":
            wires_by_id[rec_id] = SchWireGroup(
                id=rec_id,
                line_no=rec.line_no,
            )

        elif rec.record_type == "LINE":
            line_group = str(p.get("lineGroup", ""))
            sx = _as_float(p.get("startX"))
            sy = _norm_sch_y(_as_float(p.get("startY")), y_dir)
            ex = _as_float(p.get("endX"))
            ey = _norm_sch_y(_as_float(p.get("endY")), y_dir)
            wire_lines.append(
                SchWireSegment(
                    id=rec_id,
                    line_group=line_group,
                    start_x=sx,
                    start_y=sy,
                    end_x=ex,
                    end_y=ey,
                    start_x_mm=sx * SCH_UNIT_TO_MM,
                    start_y_mm=sy * SCH_UNIT_TO_MM,
                    end_x_mm=ex * SCH_UNIT_TO_MM,
                    end_y_mm=ey * SCH_UNIT_TO_MM,
                    line_no=rec.line_no,
                )
            )

        elif rec.record_type == "ATTR":
            parent_id = str(p.get("parentId", ""))
            key = str(p.get("key", ""))
            value = str(p.get("value", ""))
            x_raw = p.get("x")
            y_raw = p.get("y")
            x_val = _as_float(x_raw) if x_raw is not None else None
            y_val = _norm_sch_y(_as_float(y_raw), y_dir) if y_raw is not None else None
            attributes.append(
                SchAttribute(
                    id=rec_id,
                    parent_id=parent_id,
                    key=key,
                    value=value,
                    x=x_val,
                    y=y_val,
                    x_mm=x_val * SCH_UNIT_TO_MM if x_val is not None else None,
                    y_mm=y_val * SCH_UNIT_TO_MM if y_val is not None else None,
                    key_visible=_as_bool(p.get("keyVisible")),
                    value_visible=_as_bool(p.get("valueVisible")),
                    line_no=rec.line_no,
                )
            )

    # 关联导线线段到 WIRE 组
    for seg in wire_lines:
        wire = wires_by_id.get(seg.line_group)
        if wire is None:
            wire = SchWireGroup(id=seg.line_group, line_no=seg.line_no)
            wires_by_id[seg.line_group] = wire
        wire.segments.append(seg)

    # 关联 ATTR 到宿主元件 / 引脚 / 导线组
    for attr in attributes:
        if attr.parent_id in components_by_id:
            comp = components_by_id[attr.parent_id]
            comp.attrs[attr.key] = attr.value
            comp.raw_attrs_rows.append(attr)
        elif attr.parent_id in pins_by_id:
            pin = pins_by_id[attr.parent_id]
            pin.attrs[attr.key] = attr.value
            if attr.key == "Pin Name":
                pin.pin_name = attr.value
            elif attr.key == "Pin Number":
                pin.pin_number = attr.value
            elif attr.key == "Pin Type":
                pin.pin_type = attr.value
            elif attr.key == "NO_CONNECT":
                pin.no_connect = attr.value.strip().lower() in {"yes", "1", "true"}
        elif attr.parent_id in wires_by_id:
            wire = wires_by_id[attr.parent_id]
            wire.attrs[attr.key] = attr.value
            if attr.key == "NET":
                wire.net_name = attr.value

    return SchDocument(
        file_path=file_path,
        title=title,
        doc_head=doc_head,
        schematic_uuid=schematic_uuid,
        components=list(components_by_id.values()),
        pins=list(pins_by_id.values()),
        wires=list(wires_by_id.values()),
        attributes=attributes,
        raw_records=records,
    )


def _extract_pad_dimensions(pad_def: Any) -> tuple[float, float, str]:
    if not isinstance(pad_def, dict):
        return 0.0, 0.0, "UNKNOWN"
    pad_type = str(pad_def.get("padType") or pad_def.get("shape") or "RECT")
    # 常见字段：width / height，或 diameter / radius（圆焊盘有时只写 diameter 或 width=height）
    width = _as_float(pad_def.get("width"))
    height = _as_float(pad_def.get("height"))
    if width <= 0 and height <= 0:
        diameter = _as_float(pad_def.get("diameter"))
        if diameter > 0:
            width = diameter
            height = diameter
        else:
            radius = _as_float(pad_def.get("radius"))
            if radius > 0:
                width = radius * 2.0
                height = radius * 2.0
    if pad_type.upper() in {"ELLIPSE", "CIRCLE", "ROUND"} and height <= 0 and width > 0:
        height = width
    return width, height, pad_type


def _build_pcb_document(
    file_path: Path,
    doc_head: DocHead | None,
    records: list[RawRecord],
) -> PcbDocument:
    title = file_path.stem
    components_by_id: dict[str, PcbComponent] = {}
    pads_by_id: dict[str, PcbPad] = {}
    pad_nets_override: dict[str, str] = {}
    vias: list[PcbVia] = []
    lines: list[PcbLine] = []
    texts: list[PcbText] = []
    nets: dict[str, PcbNet] = {}
    pcb_attrs: list[tuple[str, dict[str, Any], int]] = []

    for rec in records:
        p = rec.payload
        rec_id = rec.record_id or ""

        if rec.record_type == "META":
            if p.get("title"):
                title = str(p["title"])

        elif rec.record_type == "NET":
            keyed = _parse_keyed_id(rec_id)
            net_name = str(keyed[1]) if keyed and len(keyed) >= 2 else rec_id
            nets[net_name] = PcbNet(
                name=net_name,
                net_type=p.get("netType"),
                differential_name=p.get("differentialName"),
            )

        elif rec.record_type == "COMPONENT":
            raw_attrs = p.get("attrs")
            attrs_dict: dict[str, str] = {}
            if isinstance(raw_attrs, dict):
                attrs_dict = {str(k): str(v) for k, v in raw_attrs.items() if v is not None}
            components_by_id[rec_id] = PcbComponent(
                id=rec_id,
                layer_id=_as_int(p.get("layerId"), LAYER_TOP),
                x_mil=_as_float(p.get("x")),
                y_mil=_as_float(p.get("y")),
                angle=_as_float(p.get("angle")),
                attrs=attrs_dict,
                line_no=rec.line_no,
            )

        elif rec.record_type == "PAD":
            w_mil, h_mil, pad_type = _extract_pad_dimensions(p.get("defaultPad"))
            hole = p.get("hole")
            hole_w = _as_float(hole.get("width")) if isinstance(hole, dict) else 0.0
            hole_h = _as_float(hole.get("height")) if isinstance(hole, dict) else 0.0
            pads_by_id[rec_id] = PcbPad(
                id=rec_id,
                layer_id=_as_int(p.get("layerId"), LAYER_TOP),
                net_name=str(p.get("netName") or ""),
                num=str(p.get("num") or ""),
                center_x_mil=_as_float(p.get("centerX")),
                center_y_mil=_as_float(p.get("centerY")),
                width_mil=w_mil,
                height_mil=h_mil,
                pad_type=pad_type,
                angle=_as_float(p.get("padAngle")),
                hole_width_mil=hole_w,
                hole_height_mil=hole_h,
                plated=_as_bool(p.get("plated"), True),
                line_no=rec.line_no,
            )

        elif rec.record_type == "PAD_NET":
            pad_net_val = p.get("padNet")
            if pad_net_val is not None:
                pad_nets_override[rec_id] = str(pad_net_val)

        elif rec.record_type == "VIA":
            diameter = _as_float(p.get("diameter") or p.get("viaDiameter"), 24.0)
            hole_dia = _as_float(p.get("holeDiameter") or p.get("holeSize"), 12.0)
            vias.append(
                PcbVia(
                    id=rec_id,
                    net_name=str(p.get("netName") or ""),
                    x_mil=_as_float(p.get("x")),
                    y_mil=_as_float(p.get("y")),
                    diameter_mil=diameter,
                    hole_diameter_mil=hole_dia,
                    start_layer_id=_as_int(p.get("startLayerId"), LAYER_TOP),
                    end_layer_id=_as_int(p.get("endLayerId"), LAYER_BOTTOM),
                    line_no=rec.line_no,
                )
            )

        elif rec.record_type == "LINE":
            lines.append(
                PcbLine(
                    id=rec_id,
                    layer_id=_as_int(p.get("layerId"), LAYER_TOP),
                    net_name=str(p.get("netName") or ""),
                    start_x_mil=_as_float(p.get("startX")),
                    start_y_mil=_as_float(p.get("startY")),
                    end_x_mil=_as_float(p.get("endX")),
                    end_y_mil=_as_float(p.get("endY")),
                    width_mil=_as_float(p.get("width")),
                    line_no=rec.line_no,
                )
            )

        elif rec.record_type == "STRING":
            texts.append(
                PcbText(
                    id=rec_id,
                    layer_id=_as_int(p.get("layerId"), 3),
                    text=str(p.get("text") or ""),
                    x_mil=_as_float(p.get("x")),
                    y_mil=_as_float(p.get("y")),
                    font_size_mil=_as_float(p.get("fontSize"), 40.0),
                    stroke_width_mil=_as_float(p.get("strokeWidth"), 6.0),
                    angle=_as_float(p.get("angle")),
                    source_type="STRING",
                    line_no=rec.line_no,
                )
            )

        elif rec.record_type == "ATTR":
            pcb_attrs.append((rec_id, p, rec.line_no))

    # 关联 PCB ATTR 到元件，并将可见文本属性纳入 PcbText（例如丝印位号）
    for rec_id, p, line_no in pcb_attrs:
        parent_id = str(p.get("parentId") or "")
        key = str(p.get("key") or "")
        value = str(p.get("value") or "")
        if parent_id in components_by_id:
            components_by_id[parent_id].attrs[key] = value
        x_raw = p.get("x")
        y_raw = p.get("y")
        value_visible = _as_bool(p.get("valueVisible"))
        key_visible = _as_bool(p.get("keyVisible"))
        if (value_visible or key_visible) and x_raw is not None and y_raw is not None:
            shown = value if value_visible else key
            if shown:
                texts.append(
                    PcbText(
                        id=rec_id,
                        layer_id=_as_int(p.get("layerId"), 3),
                        text=shown,
                        x_mil=_as_float(x_raw),
                        y_mil=_as_float(y_raw),
                        font_size_mil=_as_float(p.get("fontSize"), 40.0),
                        stroke_width_mil=_as_float(p.get("strokeWidth"), 6.0),
                        angle=_as_float(p.get("angle")),
                        parent_id=parent_id,
                        attr_key=key,
                        source_type="ATTR",
                        line_no=line_no,
                    )
                )

    # 通过复合 ID 前缀关联焊盘所属器件，并应用 PAD_NET 覆盖
    comp_ids = sorted(components_by_id.keys(), key=len, reverse=True)
    for pad_id, pad in pads_by_id.items():
        if not pad.net_name and pad_id in pad_nets_override:
            pad.net_name = pad_nets_override[pad_id]
        for cid in comp_ids:
            if cid and pad_id.startswith(cid):
                pad.parent_component_id = cid
                break

    return PcbDocument(
        file_path=file_path,
        title=title,
        doc_head=doc_head,
        components=list(components_by_id.values()),
        pads=list(pads_by_id.values()),
        vias=vias,
        lines=lines,
        texts=texts,
        nets=nets,
        raw_records=records,
    )


def _load_project_index(root_dir: Path, explicit_index: Path | None = None) -> tuple[ProjectIndex, list[ParseIssue]]:
    issues: list[ParseIssue] = []
    index_file = explicit_index
    if index_file is None:
        preferred = root_dir / f"{root_dir.name}.eprj3"
        if preferred.is_file():
            index_file = preferred
        else:
            candidates = sorted(root_dir.glob("*.eprj3"))
            if candidates:
                index_file = candidates[0]

    if index_file is None or not index_file.is_file():
        return ProjectIndex(file_path=None, name=root_dir.name), issues

    try:
        raw = json.loads(index_file.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        issues.append(ParseIssue(file_path=str(index_file), line_no=1, message=f".eprj3 索引解析失败: {exc}"))
        return ProjectIndex(file_path=index_file, name=root_dir.name), issues

    if not isinstance(raw, dict):
        issues.append(ParseIssue(file_path=str(index_file), line_no=1, message=".eprj3 索引根节点不是 JSON 对象"))
        return ProjectIndex(file_path=index_file, name=root_dir.name), issues

    profile = raw.get("profile") if isinstance(raw.get("profile"), dict) else {}
    return (
        ProjectIndex(
            file_path=index_file,
            name=str(raw.get("name") or index_file.stem),
            format=str(raw.get("format") or "folder"),
            boards=dict(profile.get("boards") or {}),
            schematics=dict(profile.get("schematics") or {}),
            sheets=dict(profile.get("sheets") or {}),
            pcbs=dict(profile.get("pcbs") or {}),
            panels=dict(profile.get("panels") or {}),
            raw=raw,
        ),
        issues,
    )


def load_project(target_path: str | Path) -> Eprj3Project:
    """加载嘉立创 `.eprj3` 工程文件夹（支持传入目录路径或 `.eprj3` 索引文件路径）。"""
    path = Path(target_path).resolve()
    if not path.exists():
        raise FileNotFoundError(f"工程路径不存在: {path}")

    if path.is_file():
        if path.suffix.lower() != ".eprj3":
            raise ValueError(f"期望 .eprj3 文件或工程目录，实际收到: {path}")
        root_dir = path.parent
        index, issues = _load_project_index(root_dir, explicit_index=path)
    else:
        root_dir = path
        index, issues = _load_project_index(root_dir)

    schematics: list[SchDocument] = []
    pcbs: list[PcbDocument] = []

    sch_dir = root_dir / "sch"
    if sch_dir.is_dir():
        sch_files = sorted(
            p
            for p in sch_dir.rglob("*")
            if p.is_file() and p.suffix.lower() in {".esch2", ".esym"}
        )
        for sch_file in sch_files:
            doc_head, records, file_issues = parse_record_stream(sch_file)
            issues.extend(file_issues)
            schematics.append(_build_sch_document(sch_file, doc_head, records))

    pcb_dir = root_dir / "pcb"
    if pcb_dir.is_dir():
        pcb_files = sorted(
            p
            for p in pcb_dir.rglob("*")
            if p.is_file() and p.suffix.lower() == ".epcb2"
        )
        for pcb_file in pcb_files:
            doc_head, records, file_issues = parse_record_stream(pcb_file)
            issues.extend(file_issues)
            pcbs.append(_build_pcb_document(pcb_file, doc_head, records))

    return Eprj3Project(
        root_dir=root_dir,
        index=index,
        schematics=schematics,
        pcbs=pcbs,
        parse_issues=issues,
    )


def sch_units_to_mm(val: float) -> float:
    return val * SCH_UNIT_TO_MM


def pcb_mil_to_mm(val: float) -> float:
    return val * PCB_MIL_TO_MM


def distance_points(x1: float, y1: float, x2: float, y2: float) -> float:
    return math.hypot(x2 - x1, y2 - y1)
