"""规则 SCH-CC-001：USB Type-C CC1/CC2 引脚 5.1kΩ 独立下拉电阻检查。"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from eprj3_linter.models import Eprj3Project, Finding, LintConfig, PcbDocument, SchDocument, Severity
from eprj3_linter.rules.base import (
    BaseRule,
    RuleMeta,
    is_ground_net,
    parse_resistance_ohms,
    point_to_segment_distance,
)

_TYPEC_RE = re.compile(r"(?:TYPE[-_ ]?C|USBC|USB[-_ ]?C)", re.IGNORECASE)
_CC1_NET_RE = re.compile(r"(?:^|[_\-/])CC1(?:$|[_\-/])", re.IGNORECASE)
_CC2_NET_RE = re.compile(r"(?:^|[_\-/])CC2(?:$|[_\-/])", re.IGNORECASE)
_RES_DES_RE = re.compile(r"^R\d+$", re.IGNORECASE)


@dataclass
class _ResistorInfo:
    designator: str
    value_raw: str
    ohms: float | None
    nets: set[str] = field(default_factory=set)
    incomplete_pads: bool = False
    file_path: str = ""
    line_no: int | None = None
    element_id: str | None = None


@dataclass
class _TypeCConnector:
    designator: str
    file_path: str
    line_no: int | None
    element_id: str | None
    cc1_nets: set[str] = field(default_factory=set)
    cc2_nets: set[str] = field(default_factory=set)
    pcb_cc1_nets: set[str] = field(default_factory=set)
    pcb_cc2_nets: set[str] = field(default_factory=set)
    pcb_cc_pads: set[str] = field(default_factory=set)


def _board_id(project: Eprj3Project, doc: SchDocument | PcbDocument) -> str:
    index = project.index
    uuid = doc.doc_head.uuid if doc.doc_head else ""
    if isinstance(doc, SchDocument):
        sheet = index.sheets.get(uuid, {})
        key = doc.schematic_uuid or sheet.get("schematic_uuid", "")
        return index.schematics.get(key, {}).get("board", "")
    return index.pcbs.get(uuid, {}).get("board", "")


def _resolve_sch_wire_nets(sch: SchDocument) -> dict[str, str]:
    """结合 WIRE 自带 NET 属性与挂在导线上的网络标签，补全每条 WIRE 的网络名。"""
    wire_nets: dict[str, str] = {}
    label_comps = [
        c
        for c in sch.components
        if c.net_label and not c.attrs.get("Designator") and not c.attrs.get("FootprintName")
    ]
    for wire in sch.wires:
        net = wire.net_name.strip()
        if not net:
            for lbl in label_comps:
                for seg in wire.segments:
                    if (
                        point_to_segment_distance(
                            lbl.x, lbl.y, seg.start_x, seg.start_y, seg.end_x, seg.end_y
                        )
                        <= 0.5
                    ):
                        net = lbl.net_label.strip()
                        break
                if net:
                    break
        if net:
            wire_nets[wire.id] = net
    return wire_nets


class TypeCCCPulldownRule(BaseRule):
    """检查 USB Type-C 接口 CC1/CC2 是否分别接入约 5.1kΩ 下拉电阻到 GND。"""

    meta = RuleMeta(
        rule_id="SCH-CC-001",
        name="Type-C CC 引脚 5.1k 下拉检查",
        category="schematic",
        default_severity=Severity.ERROR,
        description=(
            "检查 USB Type-C 连接器（Sink/UFP 模式）的 CC1 与 CC2 引脚是否各自独立通过 "
            "5.1kΩ (±10%) 电阻下拉至 GND，防止供电协商失败或线缆正反插失效。"
        ),
    )

    def check(self, project: Eprj3Project, config: LintConfig) -> list[Finding]:
        findings: list[Finding] = []
        sheets = project.schematics
        matched = set()
        for pcb in project.pcbs:
            board = _board_id(project, pcb)
            related = [sch for sch in sheets if board and _board_id(project, sch) == board]
            if not related and len(project.pcbs) == len(sheets) == 1:
                if not board or not _board_id(project, sheets[0]):
                    related = sheets
            # 同板多页若重复使用位号，不能凭位号唯一对应 PCB。歧义页单独检查。
            if len(related) > 1:
                seen: set[str] = set()
                ambiguous: set[str] = set()
                page_designators = []
                for sch in related:
                    names = {c.designator.strip() for c in sch.components if c.attrs.get("Designator")}
                    ambiguous.update(names & seen)
                    seen.update(names)
                    page_designators.append((sch, names))
                related = [sch for sch, names in page_designators if not names & ambiguous]
            matched.update(id(sch) for sch in related)
            findings.extend(self._check_scope(related, pcb, config))
        for sch in sheets:
            if id(sch) not in matched:
                findings.extend(self._check_scope([sch], None, config))
        return findings

    def _check_scope(
        self, sheets: list[SchDocument], pcb: PcbDocument | None, config: LintConfig
    ) -> list[Finding]:
        findings: list[Finding] = []
        resistors_by_des: dict[str, _ResistorInfo] = {}
        board_connectors: dict[str, _TypeCConnector] = {}

        # 1. 从原理图采集电阻阻值、器件信息、导线网络与引脚拓扑
        for sch in sheets:
            connectors: dict[str, _TypeCConnector] = {}
            wire_nets = _resolve_sch_wire_nets(sch)

            for comp in sch.components:
                des = comp.designator.strip()
                desc_text = " ".join(
                    [
                        comp.device_name,
                        comp.footprint_name,
                        comp.attrs.get("Name", ""),
                        comp.attrs.get("Value", ""),
                    ]
                )

                is_res = bool(_RES_DES_RE.match(des)) or "RES" in comp.device_name.upper()
                if is_res:
                    val_str = comp.value or comp.attrs.get("Name", "")
                    ohms = parse_resistance_ohms(val_str)
                    info = resistors_by_des.setdefault(
                        des,
                        _ResistorInfo(
                            designator=des,
                            value_raw=val_str,
                            ohms=ohms,
                            file_path=str(sch.file_path),
                            line_no=comp.line_no,
                            element_id=comp.id,
                        ),
                    )
                    if info.ohms is None and ohms is not None:
                        info.ohms = ohms
                        info.value_raw = val_str

                    # 若原理图导线端点落在电阻引脚典型半径内（<= 3.5 个原理图单位），收集所连网络
                    for wire in sch.wires:
                        wnet = wire_nets.get(wire.id, "")
                        if not wnet:
                            continue
                        for seg in wire.segments:
                            d_start = ((seg.start_x - comp.x) ** 2 + (seg.start_y - comp.y) ** 2) ** 0.5
                            d_end = ((seg.end_x - comp.x) ** 2 + (seg.end_y - comp.y) ** 2) ** 0.5
                            if min(d_start, d_end) <= 3.5:
                                info.nets.add(wnet)
                                break

                if _TYPEC_RE.search(desc_text):
                    connectors.setdefault(
                        des,
                        _TypeCConnector(
                            designator=des,
                            file_path=str(sch.file_path),
                            line_no=comp.line_no,
                            element_id=comp.id,
                        ),
                    )

            # 若原理图内存在显式 PIN（例如内嵌符号/测试原理图），尝试把 CC1/CC2 引脚与导线关联
            for pin in sch.pins:
                pname = pin.pin_name.strip().upper()
                if pname not in {"CC1", "CC2"}:
                    continue
                px, py = pin.x, pin.y
                tx, ty = pin.tip_xy()
                matched_nets: set[str] = set()
                for wire in sch.wires:
                    wnet = wire_nets.get(wire.id, "")
                    if not wnet:
                        continue
                    for seg in wire.segments:
                        if (
                            point_to_segment_distance(
                                px, py, seg.start_x, seg.start_y, seg.end_x, seg.end_y
                            )
                            <= 0.5
                            or point_to_segment_distance(
                                tx, ty, seg.start_x, seg.start_y, seg.end_x, seg.end_y
                            )
                            <= 0.5
                        ):
                            matched_nets.add(wnet)
                            break
                if pin.parent_component_id:
                    target_conn = next(
                        (c for c in connectors.values() if c.element_id == pin.parent_component_id),
                        None,
                    )
                else:
                    target_conn = _find_nearest_connector(connectors, pin.x, pin.y, sch)
                if target_conn is not None:
                    nets = target_conn.cc1_nets if pname == "CC1" else target_conn.cc2_nets
                    nets.update(matched_nets)

            # 如果存在 Type-C 连接器但原理图没有显式 PIN（常规独立符号库场景），
            # 收集本页中显式命名的 CC1/CC2 导线网络作为辅助映射
            if connectors:
                all_sch_nets = set(wire_nets.values())
                for lbl in sch.components:
                    if lbl.net_label and not lbl.attrs.get("Designator"):
                        all_sch_nets.add(lbl.net_label.strip())
                if len(connectors) == 1:
                    only_conn = next(iter(connectors.values()))
                    if not only_conn.cc1_nets:
                        only_conn.cc1_nets.update(n for n in all_sch_nets if _CC1_NET_RE.search(n))
                    if not only_conn.cc2_nets:
                        only_conn.cc2_nets.update(n for n in all_sch_nets if _CC2_NET_RE.search(n))

            board_connectors.update(connectors)

        # 2. 从 PCB 补全器件焊盘网络与 Type-C 连接器
        connectors = board_connectors
        if pcb is not None:
            comp_by_id = {c.id: c for c in pcb.components}
            pads_by_comp: dict[str, list] = {}
            for pad in pcb.pads:
                if pad.parent_component_id:
                    pads_by_comp.setdefault(pad.parent_component_id, []).append(pad)

            for cid, comp in comp_by_id.items():
                des = comp.designator.strip()
                comp_pads = pads_by_comp.get(cid, [])
                desc_text = " ".join(
                    [
                        comp.attrs.get("DeviceName", ""),
                        comp.attrs.get("Footprints", ""),
                        comp.attrs.get("FootprintName", ""),
                        comp.attrs.get("Name", ""),
                        comp.attrs.get("Value", ""),
                    ]
                )

                is_res = bool(_RES_DES_RE.match(des)) or "RES" in desc_text.upper()
                if is_res:
                    val_str = comp.attrs.get("Value") or comp.attrs.get("Name") or ""
                    info = resistors_by_des.setdefault(
                        des,
                        _ResistorInfo(
                            designator=des,
                            value_raw=val_str,
                            ohms=parse_resistance_ohms(val_str),
                            file_path=str(pcb.file_path),
                            line_no=comp.line_no,
                            element_id=comp.id,
                        ),
                    )
                    if info.ohms is None and val_str:
                        info.ohms = parse_resistance_ohms(val_str)
                        info.value_raw = val_str
                    # 不将原理图的一端与 PCB 的另一端拼成接地通路。
                    info.incomplete_pads = sum(bool(p.net_name.strip()) for p in comp_pads) < 2
                    if comp_pads:
                        info.nets = {p.net_name.strip() for p in comp_pads if p.net_name.strip()}

                has_both_cc_pads = any(
                    _CC1_NET_RE.search(p.net_name) for p in comp_pads if p.net_name
                ) and any(
                    _CC2_NET_RE.search(p.net_name) for p in comp_pads if p.net_name
                )
                if not is_res and (_TYPEC_RE.search(desc_text) or has_both_cc_pads or des in connectors):
                    conn = connectors.setdefault(
                        des,
                        _TypeCConnector(
                            designator=des,
                            file_path=str(pcb.file_path),
                            line_no=comp.line_no,
                            element_id=comp.id,
                        ),
                    )
                    for pad in comp_pads:
                        n = pad.net_name.strip()
                        pnum = pad.num.strip().upper()
                        if pnum in {"A5", "CC1"}:
                            channel = "CC1"
                        elif pnum in {"B5", "CC2"}:
                            channel = "CC2"
                        elif _CC1_NET_RE.search(n):
                            channel = "CC1"
                        elif _CC2_NET_RE.search(n):
                            channel = "CC2"
                        else:
                            continue
                        conn.pcb_cc_pads.add(channel)
                        if n:
                            nets = conn.pcb_cc1_nets if channel == "CC1" else conn.pcb_cc2_nets
                            nets.add(n)

        if not connectors:
            return findings

        # 3. 逐个 Type-C 连接器评估 CC1 / CC2 下拉合规性
        low_ohm = config.cc_target_ohms * (1.0 - config.cc_tolerance_ratio)
        high_ohm = config.cc_target_ohms * (1.0 + config.cc_tolerance_ratio)
        for conn in connectors.values():
            sch1, sch2 = conn.cc1_nets, conn.cc2_nets
            pcb1, pcb2 = conn.pcb_cc1_nets, conn.pcb_cc2_nets
            channels = (("CC1", sch1, pcb1), ("CC2", sch2, pcb2))
            conflict = any(s and p and s != p for _, s, p in channels)
            if (sch1 & sch2) or (pcb1 & pcb2) or (sch1 & pcb2) or (sch2 & pcb1) or conflict:
                details = "，".join(
                    f"{name} 原理图 {sorted(s)} / PCB {sorted(p)}" for name, s, p in channels
                )
                findings.append(
                    Finding(
                        rule_id=self.meta.rule_id,
                        severity=self.meta.default_severity,
                        category=self.meta.category,
                        title="Type-C CC1 与 CC2 短接或网络归属冲突",
                        message=f"Type-C 连接器 {conn.designator} 的 CC 网络异常。{details}。",
                        file_path=conn.file_path,
                        line_no=conn.line_no,
                        element_id=conn.element_id,
                        location=conn.designator,
                        suggestion="请核对两侧网络，确保 CC1 与 CC2 独立下拉至 GND。",
                    )
                )
                continue

            for name, sch_nets, pcb_nets in channels:
                nets = pcb_nets if name in conn.pcb_cc_pads else sch_nets
                grounded = [
                    r for r in resistors_by_des.values()
                    if r.nets & nets and any(is_ground_net(n) for n in r.nets - nets)
                ]
                location = f"{conn.designator}.{name}"
                source: _TypeCConnector | _ResistorInfo = conn
                severity = self.meta.default_severity
                suggestion = "请核对该支路的连接及下拉电阻阻值。"
                incomplete = any(
                    r.incomplete_pads and (not r.nets or r.nets & nets)
                    for r in resistors_by_des.values()
                )
                if not grounded and name in conn.pcb_cc_pads and not incomplete:
                    title = f"Type-C {name} 缺少接地 5.1kΩ 下拉电阻"
                    message = f"{location} 的 PCB 网络 {sorted(nets)} 未找到接至 GND 的下拉电阻。"
                elif not grounded or any(r.ohms is None for r in grounded):
                    severity = Severity.WARNING
                    title = f"Type-C {name} 下拉证据不足"
                    message = f"{location} 缺少可靠的接地拓扑或阻值证据，无法确定下拉是否合规。"
                else:
                    values = [r.ohms for r in grounded if r.ohms is not None]
                    equivalent = min(values)
                    if len(values) > 1 and equivalent > 0:
                        equivalent = 1 / sum(1 / v for v in values)
                    if low_ohm <= equivalent <= high_ohm:
                        continue
                    # 并联异常定位到连接器，避免自动修复误改其中一颗电阻。
                    if len(grounded) == 1:
                        source = grounded[0]
                        title = f"Type-C {name} 下拉电阻阻值不符合 5.1kΩ 规范"
                    else:
                        title = f"Type-C {name} 并联下拉等效阻值异常"
                    parts = ", ".join(f"{r.designator}={r.value_raw}" for r in grounded)
                    message = (
                        f"{location} 接地电阻 [{parts}] 等效阻值为 {equivalent:g}Ω，"
                        f"超出 {low_ohm:g}–{high_ohm:g}Ω 范围。"
                    )
                findings.append(
                    Finding(
                        rule_id=self.meta.rule_id,
                        severity=severity,
                        category=self.meta.category,
                        title=title,
                        message=message,
                        file_path=source.file_path,
                        line_no=source.line_no,
                        element_id=source.element_id,
                        location=location,
                        suggestion=suggestion,
                    )
                )
        return findings


def _find_nearest_connector(
    connectors: dict[str, _TypeCConnector],
    pin_x: float,
    pin_y: float,
    sch: SchDocument,
) -> _TypeCConnector | None:
    if not connectors:
        return None
    if len(connectors) == 1:
        return next(iter(connectors.values()))
    best: _TypeCConnector | None = None
    best_dist = float("inf")
    for comp in sch.components:
        des = comp.designator.strip()
        if des in connectors:
            d = ((comp.x - pin_x) ** 2 + (comp.y - pin_y) ** 2) ** 0.5
            if d < best_dist:
                best_dist = d
                best = connectors[des]
    return best
