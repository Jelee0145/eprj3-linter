"""规则 PCB-TRACE-001：PCB 最小线宽与异网络铜箔安全间距检查。"""

from __future__ import annotations

import math
from itertools import chain, combinations, product

from eprj3_linter.models import (
    COPPER_LAYER_IDS,
    LAYER_BOTTOM,
    LAYER_MULTI,
    LAYER_TOP,
    PCB_MIL_TO_MM,
    Eprj3Project,
    Finding,
    LintConfig,
    PcbPad,
    PcbVia,
    Severity,
)
from eprj3_linter.rules.base import (
    BaseRule,
    RuleMeta,
    point_to_pad_edge_distance_mil,
    point_to_segment_distance,
    segment_to_pad_edge_distance_mil,
    segment_to_segment_distance,
)


def _layer_label(layer_id: int) -> str:
    if layer_id == LAYER_TOP:
        return "Top"
    if layer_id == LAYER_BOTTOM:
        return "Bottom"
    if layer_id == LAYER_MULTI:
        return "Multi"
    return f"Layer{layer_id}"


def _pad_on_copper_layer(pad: PcbPad, layer_id: int) -> bool:
    return pad.layer_id == LAYER_MULTI or pad.layer_id == layer_id


_COPPER_STACK = [LAYER_TOP, *sorted(COPPER_LAYER_IDS - {LAYER_TOP, LAYER_BOTTOM}), LAYER_BOTTOM]
_LAYER_RANK = {layer: i for i, layer in enumerate(_COPPER_STACK)}


def _via_on_copper_layer(via: PcbVia, layer_id: int) -> bool:
    start = _LAYER_RANK.get(via.start_layer_id)
    end = _LAYER_RANK.get(via.end_layer_id)
    if start is None or end is None:
        return False
    return min(start, end) <= _LAYER_RANK.get(layer_id, -1) <= max(start, end)


def _different_active_nets(net_a: str, net_b: str) -> bool:
    a = net_a.strip()
    b = net_b.strip()
    if not a or not b:
        return False
    return a != b


class TraceWidthAndClearanceRule(BaseRule):
    """检查铜层走线最小线宽，以及不同网络导线/焊盘/过孔之间的最小安全间距。"""

    meta = RuleMeta(
        rule_id="PCB-TRACE-001",
        name="线宽与安全间距检查",
        category="pcb",
        default_severity=Severity.ERROR,
        description=(
            "检查铜层走线宽度是否满足最小线宽制造要求（默认 6 mil / 0.1524 mm），"
            "并计算同层异网络走线、焊盘、过孔之间的二维边缘间距是否小于最小安全间距（默认 6 mil）。"
        ),
    )

    def check(self, project: Eprj3Project, config: LintConfig) -> list[Finding]:
        findings: list[Finding] = []
        min_w = config.min_trace_width_mil
        min_clr = config.min_clearance_mil

        for pcb in project.pcbs:
            copper_lines = [ln for ln in pcb.lines if ln.layer_id in COPPER_LAYER_IDS]

            # 1. 最小线宽检查
            for ln in copper_lines:
                if ln.width_mil < min_w:
                    findings.append(
                        Finding(
                            rule_id=self.meta.rule_id,
                            severity=self.meta.default_severity,
                            category=self.meta.category,
                            title="PCB 走线线宽低于最小阈值",
                            message=(
                                f"{_layer_label(ln.layer_id)} 走线（网络 `{ln.net_name or '无网络'}`）"
                                f"线宽为 {ln.width_mil:.2f} mil ({ln.width_mm:.3f} mm)，"
                                f"低于最小线宽要求 {min_w:.2f} mil ({min_w * PCB_MIL_TO_MM:.3f} mm)。"
                            ),
                            file_path=str(pcb.file_path),
                            line_no=ln.line_no,
                            element_id=ln.id,
                            location=f"{_layer_label(ln.layer_id)}:{ln.net_name or ln.id}",
                            suggestion=f"请将走线宽度加粗至 >= {min_w:.1f} mil ({min_w * PCB_MIL_TO_MM:.3f} mm)。",
                            metadata={"width_mil": ln.width_mil, "min_width_mil": min_w},
                        )
                    )

            # 2. 按铜层检查异网络间距
            # 两段重叠的过孔区间至少有一个端点在公共层内。
            active_layers = {ln.layer_id for ln in copper_lines}
            active_layers.update(p.layer_id for p in pcb.pads)
            for via in pcb.vias:
                active_layers.update((via.start_layer_id, via.end_layer_id))
            if LAYER_MULTI in active_layers:
                active_layers.update((LAYER_TOP, LAYER_BOTTOM))

            seen_pairs: set[tuple[str, str]] = set()
            for layer_id in _COPPER_STACK:
                if layer_id not in active_layers:
                    continue
                layer_name = _layer_label(layer_id)
                l_lines = [ln for ln in copper_lines if ln.layer_id == layer_id]
                l_pads = [p for p in pcb.pads if _pad_on_copper_layer(p, layer_id)]
                l_vias = [v for v in pcb.vias if _via_on_copper_layer(v, layer_id)]

                # 2a) 走线 - 走线间距
                for i in range(len(l_lines)):
                    a = l_lines[i]
                    for j in range(i + 1, len(l_lines)):
                        b = l_lines[j]
                        if not _different_active_nets(a.net_name, b.net_name):
                            continue
                        pair_key = tuple(sorted((a.id, b.id)))
                        if pair_key in seen_pairs:
                            continue
                        center_dist = segment_to_segment_distance(
                            a.start_x_mil,
                            a.start_y_mil,
                            a.end_x_mil,
                            a.end_y_mil,
                            b.start_x_mil,
                            b.start_y_mil,
                            b.end_x_mil,
                            b.end_y_mil,
                        )
                        edge_dist = center_dist - 0.5 * (a.width_mil + b.width_mil)
                        if edge_dist < min_clr:
                            seen_pairs.add(pair_key)
                            findings.append(
                                Finding(
                                    rule_id=self.meta.rule_id,
                                    severity=self.meta.default_severity,
                                    category=self.meta.category,
                                    title="异网络走线安全间距不足",
                                    message=(
                                        f"{layer_name} 层走线 `{a.net_name}` 与 `{b.net_name}` "
                                        f"净间距仅 {edge_dist:.2f} mil ({edge_dist * PCB_MIL_TO_MM:.3f} mm)，"
                                        f"小于最小安全间距 {min_clr:.2f} mil ({min_clr * PCB_MIL_TO_MM:.3f} mm)。"
                                    ),
                                    file_path=str(pcb.file_path),
                                    line_no=a.line_no,
                                    element_id=a.id,
                                    location=f"{layer_name}:{a.net_name}<->{b.net_name}",
                                    suggestion=f"请拉开两条异网络走线间距至 >= {min_clr:.1f} mil。",
                                    metadata={
                                        "clearance_mil": round(edge_dist, 3),
                                        "min_clearance_mil": min_clr,
                                        "other_id": b.id,
                                        "other_line_no": b.line_no,
                                    },
                                )
                            )

                # 2b) 走线 - 焊盘间距
                for ln in l_lines:
                    for pad in l_pads:
                        if not _different_active_nets(ln.net_name, pad.net_name):
                            continue
                        pair_key = tuple(sorted((ln.id, pad.id)))
                        if pair_key in seen_pairs:
                            continue
                        edge_dist = (
                            segment_to_pad_edge_distance_mil(
                                ln.start_x_mil,
                                ln.start_y_mil,
                                ln.end_x_mil,
                                ln.end_y_mil,
                                pad,
                            )
                            - 0.5 * ln.width_mil
                        )
                        if edge_dist < min_clr:
                            seen_pairs.add(pair_key)
                            findings.append(
                                Finding(
                                    rule_id=self.meta.rule_id,
                                    severity=self.meta.default_severity,
                                    category=self.meta.category,
                                    title="走线与异网络焊盘安全间距不足",
                                    message=(
                                        f"{layer_name} 层走线 `{ln.net_name}` 与焊盘 `{pad.num or pad.id}`"
                                        f"（网络 `{pad.net_name}`）净间距仅 {edge_dist:.2f} mil "
                                        f"({edge_dist * PCB_MIL_TO_MM:.3f} mm)，小于 {min_clr:.2f} mil。"
                                    ),
                                    file_path=str(pcb.file_path),
                                    line_no=ln.line_no,
                                    element_id=ln.id,
                                    location=f"{layer_name}:{ln.net_name}<->Pad({pad.num or pad.id})",
                                    suggestion=f"请调整走线路径，确保与异网络焊盘保持 >= {min_clr:.1f} mil 间距。",
                                    metadata={
                                        "clearance_mil": round(edge_dist, 3),
                                        "min_clearance_mil": min_clr,
                                        "other_id": pad.id,
                                    },
                                )
                            )

                # 2c) 走线 - 过孔间距
                for ln in l_lines:
                    for via in l_vias:
                        if not _different_active_nets(ln.net_name, via.net_name):
                            continue
                        pair_key = tuple(sorted((ln.id, via.id)))
                        if pair_key in seen_pairs:
                            continue
                        d = point_to_segment_distance(
                            via.x_mil,
                            via.y_mil,
                            ln.start_x_mil,
                            ln.start_y_mil,
                            ln.end_x_mil,
                            ln.end_y_mil,
                        )
                        edge_dist = d - 0.5 * (ln.width_mil + via.diameter_mil)
                        if edge_dist < min_clr:
                            seen_pairs.add(pair_key)
                            findings.append(
                                Finding(
                                    rule_id=self.meta.rule_id,
                                    severity=self.meta.default_severity,
                                    category=self.meta.category,
                                    title="走线与异网络过孔安全间距不足",
                                    message=(
                                        f"{layer_name} 层走线 `{ln.net_name}` 与过孔 `{via.net_name}` "
                                        f"净间距仅 {edge_dist:.2f} mil ({edge_dist * PCB_MIL_TO_MM:.3f} mm)，"
                                        f"小于 {min_clr:.2f} mil。"
                                    ),
                                    file_path=str(pcb.file_path),
                                    line_no=ln.line_no,
                                    element_id=ln.id,
                                    location=f"{layer_name}:{ln.net_name}<->Via({via.net_name})",
                                    suggestion=f"请拉开走线与过孔间距至 >= {min_clr:.1f} mil。",
                                    metadata={"clearance_mil": round(edge_dist, 3)},
                                )
                            )

                # 2d) 焊盘 - 焊盘间距
                for i in range(len(l_pads)):
                    pa = l_pads[i]
                    for j in range(i + 1, len(l_pads)):
                        pb = l_pads[j]
                        if not _different_active_nets(pa.net_name, pb.net_name):
                            continue
                        pair_key = tuple(sorted((pa.id, pb.id)))
                        if pair_key in seen_pairs:
                            continue
                        edge_dist = _pad_to_pad_edge_mil(pa, pb)
                        if edge_dist < min_clr:
                            seen_pairs.add(pair_key)
                            findings.append(
                                Finding(
                                    rule_id=self.meta.rule_id,
                                    severity=self.meta.default_severity,
                                    category=self.meta.category,
                                    title="异网络焊盘安全间距不足",
                                    message=(
                                        f"{layer_name} 层焊盘 `{pa.num or pa.id}`（`{pa.net_name}`）与"
                                        f"`{pb.num or pb.id}`（`{pb.net_name}`）净间距仅 {edge_dist:.2f} mil "
                                        f"({edge_dist * PCB_MIL_TO_MM:.3f} mm)，小于 {min_clr:.2f} mil。"
                                    ),
                                    file_path=str(pcb.file_path),
                                    line_no=pa.line_no,
                                    element_id=pa.id,
                                    location=f"{layer_name}:Pad({pa.num})<->Pad({pb.num})",
                                    suggestion=f"请调整焊盘/器件间距或封装焊盘尺寸，使间距 >= {min_clr:.1f} mil。",
                                    metadata={"clearance_mil": round(edge_dist, 3)},
                                )
                            )

                # 2e) 焊盘 - 过孔、过孔 - 过孔间距
                for obj, via in chain(product(l_pads, l_vias), combinations(l_vias, 2)):
                    if not _different_active_nets(obj.net_name, via.net_name):
                        continue
                    pair_key = tuple(sorted((obj.id, via.id)))
                    if pair_key in seen_pairs:
                        continue
                    if isinstance(obj, PcbPad):
                        kind = "焊盘"
                        distance = point_to_pad_edge_distance_mil(via.x_mil, via.y_mil, obj)
                    else:
                        kind = "过孔"
                        distance = math.hypot(obj.x_mil - via.x_mil, obj.y_mil - via.y_mil)
                        distance -= obj.diameter_mil / 2
                    edge_dist = max(0.0, distance - via.diameter_mil / 2)
                    if edge_dist < min_clr:
                        seen_pairs.add(pair_key)
                        findings.append(
                            Finding(
                                rule_id=self.meta.rule_id,
                                severity=self.meta.default_severity,
                                category=self.meta.category,
                                title=f"{kind}与异网络过孔安全间距不足",
                                message=(
                                    f"{layer_name} 层{kind} {obj.net_name} 与过孔 {via.net_name} "
                                    f"净间距仅 {edge_dist:.2f} mil，小于 {min_clr:.2f} mil。"
                                ),
                                file_path=str(pcb.file_path),
                                line_no=obj.line_no,
                                element_id=obj.id,
                                location=f"{layer_name}:{obj.id}<->{via.id}",
                                suggestion=f"请将间距增加至 >= {min_clr:.1f} mil。",
                                metadata={"clearance_mil": round(edge_dist, 3),
                                          "min_clearance_mil": min_clr, "other_id": via.id},
                            )
                        )

        return findings


def _pad_to_pad_edge_mil(pa: PcbPad, pb: PcbPad) -> float:
    """圆形和旋转矩形焊盘的最小净距，包含或相交时为零。"""
    for pad, other in ((pa, pb), (pb, pa)):
        w = max(pad.width_mil, pad.hole_width_mil, 0.0)
        h = max(pad.height_mil, pad.hole_height_mil, 0.0)
        if pad.pad_type.upper() in {"ELLIPSE", "CIRCLE", "ROUND"} and abs(w - h) <= 1e-6:
            d = point_to_pad_edge_distance_mil(pad.center_x_mil, pad.center_y_mil, other)
            return max(0.0, d - w / 2)

    # pa 完全包住 pb 时，pa 的边不会穿过 pb。
    if point_to_pad_edge_distance_mil(pb.center_x_mil, pb.center_y_mil, pa) == 0:
        return 0.0
    hx = max(pa.width_mil, pa.hole_width_mil, 0.0) / 2
    hy = max(pa.height_mil, pa.hole_height_mil, 0.0) / 2
    rad = math.radians(pa.angle)
    ca, sa = math.cos(rad), math.sin(rad)
    corners = [
        (pa.center_x_mil + x * ca - y * sa, pa.center_y_mil + x * sa + y * ca)
        for x, y in ((-hx, -hy), (hx, -hy), (hx, hy), (-hx, hy))
    ]
    return min(
        segment_to_pad_edge_distance_mil(*corners[i - 1], *corner, pb)
        for i, corner in enumerate(corners)
    )
