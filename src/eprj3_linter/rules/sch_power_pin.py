"""规则 SCH-PWR-001：电源引脚悬空检查。"""

from __future__ import annotations

from eprj3_linter.models import Eprj3Project, Finding, LintConfig, SchComponent, SchDocument, Severity
from eprj3_linter.rules.base import (
    BaseRule,
    RuleMeta,
    is_power_name,
    point_to_segment_distance,
)


def _component_by_part_or_proximity(
    sch: SchDocument, part_id: str, x: float, y: float
) -> SchComponent | None:
    if part_id:
        for comp in sch.components:
            if comp.part_id == part_id and comp.attrs.get("Designator"):
                return comp
    best: SchComponent | None = None
    best_dist = float("inf")
    for comp in sch.components:
        if not comp.attrs.get("Designator"):
            continue
        d = ((comp.x - x) ** 2 + (comp.y - y) ** 2) ** 0.5
        if d < best_dist:
            best_dist = d
            best = comp
    return best if best_dist <= 20.0 else None


class FloatingPowerPinRule(BaseRule):
    """检查原理图电源引脚或 PCB 电源焊盘是否悬空未连接网络。"""

    meta = RuleMeta(
        rule_id="SCH-PWR-001",
        name="电源引脚悬空检查",
        category="schematic",
        default_severity=Severity.ERROR,
        description=(
            "检查原理图中 Pin Type 为 Power 或引脚名属于常见电源/地轨（VCC/VDD/VIN/VOUT/VBUS/3V3/5V/GND 等）"
            "的引脚是否未连接任何导线/网络标签且未显式标记 NO_CONNECT；同时检查 PCB 中带电源命名的未连接焊盘。"
        ),
    )

    def check(self, project: Eprj3Project, config: LintConfig) -> list[Finding]:
        findings: list[Finding] = []

        # 1. 原理图 PIN 连通性检查
        for sch in project.schematics:
            label_comps = [
                c
                for c in sch.components
                if c.net_label and not c.attrs.get("Designator") and not c.attrs.get("FootprintName")
            ]

            for pin in sch.pins:
                if pin.no_connect:
                    continue

                is_pwr = pin.pin_type.strip().lower() in {"power", "power_in", "power_out", "pwr"}
                if not is_pwr and not is_power_name(pin.pin_name):
                    continue

                if pin.attrs.get("NET", "").strip():
                    continue

                px, py = pin.x, pin.y
                tx, ty = pin.tip_xy()

                connected = False
                for wire in sch.wires:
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
                            connected = True
                            break
                    if connected:
                        break

                if not connected:
                    for lbl in label_comps:
                        if (
                            ((lbl.x - px) ** 2 + (lbl.y - py) ** 2) ** 0.5 <= 0.5
                            or ((lbl.x - tx) ** 2 + (lbl.y - ty) ** 2) ** 0.5 <= 0.5
                        ):
                            connected = True
                            break

                if not connected:
                    owner = _component_by_part_or_proximity(sch, pin.part_id, px, py)
                    owner_label = owner.designator if owner else sch.title
                    pin_label = pin.pin_name or pin.pin_number or pin.id
                    findings.append(
                        Finding(
                            rule_id=self.meta.rule_id,
                            severity=self.meta.default_severity,
                            category=self.meta.category,
                            title="原理图电源引脚悬空",
                            message=(
                                f"器件 {owner_label} 的电源引脚 `{pin_label}`"
                                f"（Pin {pin.pin_number or '?'}，类型 {pin.pin_type or 'Power-Name'}）"
                                "未连接任何导线或网络标签，且未标记 NO_CONNECT。"
                            ),
                            file_path=str(sch.file_path),
                            line_no=pin.line_no,
                            element_id=pin.id,
                            location=f"{owner_label}.{pin_label}",
                            suggestion="请将该电源引脚接入对应电源/地网络，或若确认无需使用请放置非连接标识 (NC)。",
                        )
                    )

        # 2. PCB 侧辅助检查：若 PCB 已分配网络，检查具有电源名称但 netName 为空的焊盘
        for pcb in project.pcbs:
            has_any_net = any(bool(p.net_name.strip()) for p in pcb.pads) or bool(pcb.nets)
            if not has_any_net:
                continue
            comp_by_id = {c.id: c for c in pcb.components}
            for pad in pcb.pads:
                if pad.net_name.strip():
                    continue
                if not is_power_name(pad.num):
                    continue
                comp = comp_by_id.get(pad.parent_component_id)
                owner_label = comp.designator if comp else pcb.title
                findings.append(
                    Finding(
                        rule_id=self.meta.rule_id,
                        severity=self.meta.default_severity,
                        category="pcb",
                        title="PCB 电源焊盘未分配网络（疑似悬空）",
                        message=(
                            f"PCB 器件 {owner_label} 的电源焊盘 `{pad.num}` 未关联任何网络（netName 为空）。"
                        ),
                        file_path=str(pcb.file_path),
                        line_no=pad.line_no,
                        element_id=pad.id,
                        location=f"{owner_label}.{pad.num}",
                        suggestion="请回到原理图核查该电源引脚连线并重新导入/更新 PCB 网表。",
                    )
                )

        return findings
