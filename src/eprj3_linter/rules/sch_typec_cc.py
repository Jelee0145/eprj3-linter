"""规则 SCH-CC-001：USB Type-C CC1/CC2 引脚 5.1kΩ 独立下拉电阻检查。"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from eprj3_linter.models import Eprj3Project, Finding, LintConfig, SchDocument, Severity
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
    cc1_unconnected: bool = False
    cc2_unconnected: bool = False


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
        resistors_by_des: dict[str, _ResistorInfo] = {}
        connectors: dict[str, _TypeCConnector] = {}

        # 1. 从原理图采集电阻阻值、器件信息、导线网络与引脚拓扑
        for sch in project.schematics:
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
                # 把引脚网络归属到最近的 Type-C 器件（或唯一 Type-C 器件）
                target_conn = _find_nearest_connector(connectors, pin.x, pin.y, sch)
                if target_conn is not None:
                    if pname == "CC1":
                        if matched_nets:
                            target_conn.cc1_nets.update(matched_nets)
                        else:
                            target_conn.cc1_unconnected = True
                    else:
                        if matched_nets:
                            target_conn.cc2_nets.update(matched_nets)
                        else:
                            target_conn.cc2_unconnected = True

            # 如果存在 Type-C 连接器但原理图没有显式 PIN（常规独立符号库场景），
            # 收集本页中显式命名的 CC1/CC2 导线网络作为辅助映射
            if connectors:
                all_sch_nets = set(wire_nets.values())
                for lbl in sch.components:
                    if lbl.net_label and not lbl.attrs.get("Designator"):
                        all_sch_nets.add(lbl.net_label.strip())
                if len(connectors) == 1:
                    only_conn = next(iter(connectors.values()))
                    if not only_conn.cc1_nets and not only_conn.cc1_unconnected:
                        only_conn.cc1_nets.update(n for n in all_sch_nets if _CC1_NET_RE.search(n))
                    if not only_conn.cc2_nets and not only_conn.cc2_unconnected:
                        only_conn.cc2_nets.update(n for n in all_sch_nets if _CC2_NET_RE.search(n))

        # 2. 从 PCB 补全器件焊盘网络与 Type-C 连接器
        for pcb in project.pcbs:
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
                    for pad in comp_pads:
                        if pad.net_name:
                            info.nets.add(pad.net_name.strip())

                has_both_cc_pads = any(
                    _CC1_NET_RE.search(p.net_name) for p in comp_pads if p.net_name
                ) and any(
                    _CC2_NET_RE.search(p.net_name) for p in comp_pads if p.net_name
                )
                if not is_res and (_TYPEC_RE.search(desc_text) or has_both_cc_pads):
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
                        if not n:
                            continue
                        pnum = pad.num.strip().upper()
                        if _CC1_NET_RE.search(n) or pnum in {"A5", "CC1"}:
                            conn.cc1_nets.add(n)
                        if _CC2_NET_RE.search(n) or pnum in {"B5", "CC2"}:
                            conn.cc2_nets.add(n)

        if not connectors:
            return findings

        # 3. 逐个 Type-C 连接器评估 CC1 / CC2 下拉合规性
        low_ohm = config.cc_target_ohms * (1.0 - config.cc_tolerance_ratio)
        high_ohm = config.cc_target_ohms * (1.0 + config.cc_tolerance_ratio)
        all_resistors = list(resistors_by_des.values())

        for conn in connectors.values():
            if conn.cc1_nets and conn.cc2_nets and conn.cc1_nets == conn.cc2_nets:
                shared = ", ".join(sorted(conn.cc1_nets))
                findings.append(
                    Finding(
                        rule_id=self.meta.rule_id,
                        severity=self.meta.default_severity,
                        category=self.meta.category,
                        title="Type-C CC1 与 CC2 短接共用同一网络",
                        message=(
                            f"Type-C 连接器 {conn.designator} 的 CC1 与 CC2 共用网络 `{shared}`。"
                            "USB Type-C 规范禁止 CC1/CC2 短接共用单颗下拉电阻，否则带 E-Marker 线缆将无法识别。"
                        ),
                        file_path=conn.file_path,
                        line_no=conn.line_no,
                        element_id=conn.element_id,
                        location=conn.designator,
                        suggestion="请将 CC1 与 CC2 拆分为独立网络，并各自通过一颗 5.1kΩ (±1%) 电阻下拉到 GND。",
                    )
                )
                continue

            for ch_name, ch_nets, ch_unconnected in (
                ("CC1", conn.cc1_nets, conn.cc1_unconnected),
                ("CC2", conn.cc2_nets, conn.cc2_unconnected),
            ):
                if ch_unconnected or not ch_nets:
                    findings.append(
                        Finding(
                            rule_id=self.meta.rule_id,
                            severity=self.meta.default_severity,
                            category=self.meta.category,
                            title=f"Type-C {ch_name} 引脚缺少 5.1kΩ 下拉网络",
                            message=(
                                f"Type-C 连接器 {conn.designator} 的 {ch_name} 引脚未连接到有效的 CC 下拉网络"
                                "（可能悬空或未标注网络名称）。"
                            ),
                            file_path=conn.file_path,
                            line_no=conn.line_no,
                            element_id=conn.element_id,
                            location=f"{conn.designator}.{ch_name}",
                            suggestion=f"请为 {conn.designator} 的 {ch_name} 引脚连接一颗 5.1kΩ 下拉电阻到 GND。",
                        )
                    )
                    continue

                pulldown_resistors = [
                    r
                    for r in all_resistors
                    if (r.nets & ch_nets) and any(is_ground_net(n) for n in r.nets)
                ]
                if not pulldown_resistors:
                    nets_str = ", ".join(sorted(ch_nets))
                    findings.append(
                        Finding(
                            rule_id=self.meta.rule_id,
                            severity=self.meta.default_severity,
                            category=self.meta.category,
                            title=f"Type-C {ch_name} 缺少接地 5.1kΩ 下拉电阻",
                            message=(
                                f"Type-C 连接器 {conn.designator} 的 {ch_name} 网络（`{nets_str}`）"
                                "未找到同时连接该网络与 GND 的下拉电阻。"
                            ),
                            file_path=conn.file_path,
                            line_no=conn.line_no,
                            element_id=conn.element_id,
                            location=f"{conn.designator}.{ch_name}",
                            suggestion=f"请在 `{nets_str}` 与 GND 之间添加一颗 5.1kΩ 电阻。",
                        )
                    )
                    continue

                valid_5k1 = [
                    r
                    for r in pulldown_resistors
                    if r.ohms is not None and low_ohm <= r.ohms <= high_ohm
                ]
                if not valid_5k1:
                    found_desc = ", ".join(
                        f"{r.designator}={r.value_raw or '?'}" for r in pulldown_resistors
                    )
                    nets_str = ", ".join(sorted(ch_nets))
                    findings.append(
                        Finding(
                            rule_id=self.meta.rule_id,
                            severity=self.meta.default_severity,
                            category=self.meta.category,
                            title=f"Type-C {ch_name} 下拉电阻阻值不符合 5.1kΩ 规范",
                            message=(
                                f"Type-C 连接器 {conn.designator} 的 {ch_name} 网络（`{nets_str}`）"
                                f"已连接接地电阻 [{found_desc}]，但不在 5.1kΩ ±{int(config.cc_tolerance_ratio * 100)}% 范围内。"
                            ),
                            file_path=pulldown_resistors[0].file_path or conn.file_path,
                            line_no=pulldown_resistors[0].line_no or conn.line_no,
                            element_id=pulldown_resistors[0].element_id,
                            location=f"{conn.designator}.{ch_name}",
                            suggestion="请将下拉电阻更换为 5.1kΩ (1%)。",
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
