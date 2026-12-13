"""规则 PCB-SILK-001：丝印压焊盘检查。"""

from __future__ import annotations

import math

from eprj3_linter.models import (
    LAYER_BOTTOM,
    LAYER_BOTTOM_SILK,
    LAYER_MULTI,
    LAYER_TOP,
    LAYER_TOP_SILK,
    PCB_MIL_TO_MM,
    Eprj3Project,
    Finding,
    LintConfig,
    PcbPad,
    PcbText,
    Severity,
)
from eprj3_linter.rules.base import (
    BaseRule,
    RuleMeta,
    pad_axis_aligned_bbox_mil,
    segment_to_pad_edge_distance_mil,
)


def _estimate_text_bbox_mil(txt: PcbText) -> tuple[float, float, float, float]:
    """估算 PCB 文本的轴对齐外接矩形 (xmin, ymin, xmax, ymax)，单位 mil。

    嘉立创 EDA `.epcb2` 不直接落盘文字轮廓矩形，因此按常见矢量字体比例估算：
    单字符平均宽度约 0.62 * fontSize，字高约 0.90 * fontSize，并按 angle 旋转。
    """
    char_count = max(1, len(txt.text.strip()))
    w = max(txt.font_size_mil * 0.62 * char_count, txt.stroke_width_mil)
    h = max(txt.font_size_mil * 0.90, txt.stroke_width_mil)

    # 默认按文本定位点与常见居中/左对齐范围取保守局部框
    rad = math.radians(txt.angle)
    cos_a = abs(math.cos(rad))
    sin_a = abs(math.sin(rad))
    half_x = 0.5 * (w * cos_a + h * sin_a)
    half_y = 0.5 * (w * sin_a + h * cos_a)
    return (
        txt.x_mil - half_x,
        txt.y_mil - half_y,
        txt.x_mil + half_x,
        txt.y_mil + half_y,
    )


def _boxes_overlap(
    a: tuple[float, float, float, float],
    b: tuple[float, float, float, float],
    margin: float = 0.0,
) -> bool:
    return not (
        a[2] + margin <= b[0]
        or b[2] + margin <= a[0]
        or a[3] + margin <= b[1]
        or b[3] + margin <= a[1]
    )


def _pad_matches_silk_layer(pad: PcbPad, silk_layer: int) -> bool:
    if pad.layer_id == LAYER_MULTI:
        return True
    if silk_layer == LAYER_TOP_SILK:
        return pad.layer_id == LAYER_TOP
    if silk_layer == LAYER_BOTTOM_SILK:
        return pad.layer_id == LAYER_BOTTOM
    return False


class SilkOverPadRule(BaseRule):
    """检查 PCB 丝印文字/线条是否压盖同面铜焊盘。"""

    meta = RuleMeta(
        rule_id="PCB-SILK-001",
        name="丝印压焊盘检查",
        category="pcb",
        default_severity=Severity.WARNING,
        description=(
            "检查顶层/底层丝印文字（STRING 及可见丝印 ATTR 如位号）与丝印线条是否覆盖同面焊盘或通孔焊盘，"
            "避免阻焊开窗露铜导致丝印被刷掉或影响贴片焊接辨识。"
        ),
    )

    def check(self, project: Eprj3Project, config: LintConfig) -> list[Finding]:
        findings: list[Finding] = []
        margin = config.silk_pad_margin_mil

        for pcb in project.pcbs:
            comp_by_id = {c.id: c for c in pcb.components}

            # 1. 丝印文本压焊盘检查
            for txt in pcb.texts:
                if txt.layer_id not in {LAYER_TOP_SILK, LAYER_BOTTOM_SILK}:
                    continue
                if not txt.text.strip():
                    continue
                tbox = _estimate_text_bbox_mil(txt)
                layer_name = "TopSilk" if txt.layer_id == LAYER_TOP_SILK else "BottomSilk"

                for pad in pcb.pads:
                    if not _pad_matches_silk_layer(pad, txt.layer_id):
                        continue
                    pbox = pad_axis_aligned_bbox_mil(pad)
                    if _boxes_overlap(tbox, pbox, margin=margin):
                        pad_owner = comp_by_id.get(pad.parent_component_id)
                        pad_label = (
                            f"{pad_owner.designator}.{pad.num}"
                            if pad_owner
                            else f"Pad({pad.num or pad.id})"
                        )
                        findings.append(
                            Finding(
                                rule_id=self.meta.rule_id,
                                severity=self.meta.default_severity,
                                category=self.meta.category,
                                title="丝印文字压焊盘",
                                message=(
                                    f"{layer_name} 丝印 `{txt.text}` "
                                    f"({txt.x_mil:.1f}, {txt.y_mil:.1f} mil / "
                                    f"{txt.x_mil * PCB_MIL_TO_MM:.2f}, {txt.y_mil * PCB_MIL_TO_MM:.2f} mm) "
                                    f"与焊盘 {pad_label} ({pad.center_x_mil:.1f}, {pad.center_y_mil:.1f} mil) 重叠。"
                                ),
                                file_path=str(pcb.file_path),
                                line_no=txt.line_no,
                                element_id=txt.id,
                                location=f"{layer_name}:{txt.text} -> {pad_label}",
                                suggestion="请移动或缩小丝印文字，使其与焊盘铜皮及阻焊开窗边缘保持安全距离。",
                                metadata={
                                    "layer_id": txt.layer_id,
                                    "pad_id": pad.id,
                                    "text": txt.text,
                                },
                            )
                        )
                        break  # 每条丝印文字最多报一次主冲突，避免一字压多脚刷屏

            # 2. 丝印线段直接穿过焊盘铜区检查
            for line in pcb.lines:
                if line.layer_id not in {LAYER_TOP_SILK, LAYER_BOTTOM_SILK}:
                    continue
                layer_name = "TopSilk" if line.layer_id == LAYER_TOP_SILK else "BottomSilk"
                half_w = max(line.width_mil * 0.5, 0.0)
                for pad in pcb.pads:
                    if not _pad_matches_silk_layer(pad, line.layer_id):
                        continue
                    dist = segment_to_pad_edge_distance_mil(
                        line.start_x_mil,
                        line.start_y_mil,
                        line.end_x_mil,
                        line.end_y_mil,
                        pad,
                    )
                    if dist <= half_w + margin:
                        pad_owner = comp_by_id.get(pad.parent_component_id)
                        pad_label = (
                            f"{pad_owner.designator}.{pad.num}"
                            if pad_owner
                            else f"Pad({pad.num or pad.id})"
                        )
                        findings.append(
                            Finding(
                                rule_id=self.meta.rule_id,
                                severity=self.meta.default_severity,
                                category=self.meta.category,
                                title="丝印线条压焊盘",
                                message=(
                                    f"{layer_name} 丝印线段 ({line.start_x_mil:.1f}, {line.start_y_mil:.1f})->"
                                    f"({line.end_x_mil:.1f}, {line.end_y_mil:.1f}) mil 与焊盘 {pad_label} 发生干涉。"
                                ),
                                file_path=str(pcb.file_path),
                                line_no=line.line_no,
                                element_id=line.id,
                                location=f"{layer_name}:Line -> {pad_label}",
                                suggestion="请修剪或偏移丝印外框线以避让焊盘开窗区域。",
                                metadata={"layer_id": line.layer_id, "pad_id": pad.id},
                            )
                        )
                        break

        return findings
