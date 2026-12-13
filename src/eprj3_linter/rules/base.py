"""审图规则基类、注册器与通用几何/电气解析辅助函数。"""

from __future__ import annotations

import math
import re
from abc import ABC, abstractmethod
from dataclasses import dataclass

from eprj3_linter.models import Eprj3Project, Finding, LintConfig, PcbPad, Severity

_RESISTANCE_RE = re.compile(
    r"^\s*([0-9]+(?:\.[0-9]+)?)\s*([kKmMgGrRΩ]?)\s*(?:([0-9]+))?\s*(?:ohm|ohms|Ω)?\s*$",
    re.IGNORECASE,
)

POWER_NET_PATTERNS = re.compile(
    r"^(?:\+?(?:1V2|1V5|1V8|2V5|3V3|3\.3V|5V|9V|12V|24V)|"
    r"(?:VCC|VDD|AVDD|DVDD|IOVDD|PVDD|CVDD|VIN|VOUT|VBUS|VBAT|VSYS|VREF|"
    r"GND|AGND|DGND|PGND|VSS|AVSS|DVSS|PWR).*)$",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class RuleMeta:
    """规则元数据描述。"""

    rule_id: str
    name: str
    category: str
    default_severity: Severity
    description: str


class BaseRule(ABC):
    """所有审图规则的抽象基类。"""

    meta: RuleMeta

    @abstractmethod
    def check(self, project: Eprj3Project, config: LintConfig) -> list[Finding]:
        """对已解析工程执行检查并返回违规列表。"""


def parse_resistance_ohms(raw: str | None) -> float | None:
    """解析常见电阻阻值写法，如 '5.1k'、'5K1'、'5100'、'4.7kΩ'、'10R'。"""
    if not raw:
        return None
    text = raw.strip().replace("Ω", "Ω").replace("ω", "Ω")
    if not text:
        return None

    # 处理 5K1 / 4R7 / 5k1Ω 这类缩写
    compact = re.match(r"^\s*(\d+)\s*([rRkKmM])\s*(\d+)\s*(?:ohm|ohms|Ω)?\s*$", text)
    if compact:
        whole = int(compact.group(1))
        unit = compact.group(2).upper()
        frac = compact.group(3)
        value = float(f"{whole}.{frac}")
        mult = {"R": 1.0, "K": 1_000.0, "M": 1_000_000.0}[unit]
        return value * mult

    match = _RESISTANCE_RE.match(text)
    if not match:
        return None
    base = float(match.group(1))
    unit = (match.group(2) or "").upper()
    if match.group(3) and unit:
        base = float(f"{int(base)}.{match.group(3)}")
    mult = {
        "": 1.0,
        "R": 1.0,
        "Ω": 1.0,
        "K": 1_000.0,
        "M": 1_000_000.0,
        "G": 1_000_000_000.0,
    }.get(unit, 1.0)
    return base * mult


def is_ground_net(net_name: str | None) -> bool:
    """判断网络名是否为地网络。"""
    if not net_name:
        return False
    norm = net_name.strip().upper()
    return bool(re.match(r"^(?:A|D|P|S|C)?(?:GND|VSS)(?:[0-9_].*)?$", norm)) or norm in {"0", "0V"}


def is_power_name(name: str | None) -> bool:
    """判断引脚名或网络名是否属于电源/地语义。"""
    if not name:
        return False
    return bool(POWER_NET_PATTERNS.match(name.strip()))


def point_to_segment_distance(
    px: float, py: float, x1: float, y1: float, x2: float, y2: float
) -> float:
    """点到线段的最小欧氏距离。"""
    dx = x2 - x1
    dy = y2 - y1
    len_sq = dx * dx + dy * dy
    if len_sq <= 1e-12:
        return math.hypot(px - x1, py - y1)
    t = ((px - x1) * dx + (py - y1) * dy) / len_sq
    t = max(0.0, min(1.0, t))
    proj_x = x1 + t * dx
    proj_y = y1 + t * dy
    return math.hypot(px - proj_x, py - proj_y)


def _orientation(ax: float, ay: float, bx: float, by: float, cx: float, cy: float) -> float:
    return (bx - ax) * (cy - ay) - (by - ay) * (cx - ax)


def _on_segment(ax: float, ay: float, bx: float, by: float, px: float, py: float) -> bool:
    return (
        min(ax, bx) - 1e-9 <= px <= max(ax, bx) + 1e-9
        and min(ay, by) - 1e-9 <= py <= max(ay, by) + 1e-9
    )


def segments_intersect(
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    x3: float,
    y3: float,
    x4: float,
    y4: float,
) -> bool:
    """判断两条闭线段是否相交。"""
    o1 = _orientation(x1, y1, x2, y2, x3, y3)
    o2 = _orientation(x1, y1, x2, y2, x4, y4)
    o3 = _orientation(x3, y3, x4, y4, x1, y1)
    o4 = _orientation(x3, y3, x4, y4, x2, y2)

    if (o1 > 0 and o2 < 0 or o1 < 0 and o2 > 0) and (o3 > 0 and o4 < 0 or o3 < 0 and o4 > 0):
        return True
    if abs(o1) <= 1e-9 and _on_segment(x1, y1, x2, y2, x3, y3):
        return True
    if abs(o2) <= 1e-9 and _on_segment(x1, y1, x2, y2, x4, y4):
        return True
    if abs(o3) <= 1e-9 and _on_segment(x3, y3, x4, y4, x1, y1):
        return True
    if abs(o4) <= 1e-9 and _on_segment(x3, y3, x4, y4, x2, y2):
        return True
    return False


def segment_to_segment_distance(
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    x3: float,
    y3: float,
    x4: float,
    y4: float,
) -> float:
    """两条线段间的最短欧氏距离。"""
    if segments_intersect(x1, y1, x2, y2, x3, y3, x4, y4):
        return 0.0
    return min(
        point_to_segment_distance(x1, y1, x3, y3, x4, y4),
        point_to_segment_distance(x2, y2, x3, y3, x4, y4),
        point_to_segment_distance(x3, y3, x1, y1, x2, y2),
        point_to_segment_distance(x4, y4, x1, y1, x2, y2),
    )


def pad_axis_aligned_bbox_mil(pad: PcbPad) -> tuple[float, float, float, float]:
    """计算焊盘（含旋转角度）的轴对齐外接矩形 (xmin, ymin, xmax, ymax)，单位 mil。"""
    w = max(pad.width_mil, pad.hole_width_mil, 0.0)
    h = max(pad.height_mil, pad.hole_height_mil, 0.0)
    rad = math.radians(pad.angle)
    cos_a = abs(math.cos(rad))
    sin_a = abs(math.sin(rad))
    half_x = 0.5 * (w * cos_a + h * sin_a)
    half_y = 0.5 * (w * sin_a + h * cos_a)
    return (
        pad.center_x_mil - half_x,
        pad.center_y_mil - half_y,
        pad.center_x_mil + half_x,
        pad.center_y_mil + half_y,
    )


def point_to_pad_edge_distance_mil(px: float, py: float, pad: PcbPad) -> float:
    """点 (px, py) 到焊盘外轮廓的最小距离（若在内部则为 0）。"""
    dx = px - pad.center_x_mil
    dy = py - pad.center_y_mil
    rad = math.radians(-pad.angle)
    lx = dx * math.cos(rad) - dy * math.sin(rad)
    ly = dx * math.sin(rad) + dy * math.cos(rad)

    w = max(pad.width_mil, pad.hole_width_mil, 0.0)
    h = max(pad.height_mil, pad.hole_height_mil, 0.0)
    if pad.pad_type.upper() in {"ELLIPSE", "CIRCLE", "ROUND"} and abs(w - h) <= 1e-6:
        r = w * 0.5
        return max(0.0, math.hypot(lx, ly) - r)

    hx = w * 0.5
    hy = h * 0.5
    qx = max(0.0, abs(lx) - hx)
    qy = max(0.0, abs(ly) - hy)
    return math.hypot(qx, qy)


def segment_to_pad_edge_distance_mil(
    x1: float, y1: float, x2: float, y2: float, pad: PcbPad
) -> float:
    """线段到焊盘外轮廓的最小距离（若线段进入焊盘内部则为 0）。"""
    # 旋转到焊盘局部坐标系
    rad = math.radians(-pad.angle)
    cos_a = math.cos(rad)
    sin_a = math.sin(rad)

    def to_local(x: float, y: float) -> tuple[float, float]:
        dx = x - pad.center_x_mil
        dy = y - pad.center_y_mil
        return dx * cos_a - dy * sin_a, dx * sin_a + dy * cos_a

    lx1, ly1 = to_local(x1, y1)
    lx2, ly2 = to_local(x2, y2)
    w = max(pad.width_mil, pad.hole_width_mil, 0.0)
    h = max(pad.height_mil, pad.hole_height_mil, 0.0)

    if pad.pad_type.upper() in {"ELLIPSE", "CIRCLE", "ROUND"} and abs(w - h) <= 1e-6:
        r = w * 0.5
        return max(0.0, point_to_segment_distance(0.0, 0.0, lx1, ly1, lx2, ly2) - r)

    hx = w * 0.5
    hy = h * 0.5

    # 判断局部线段是否穿过矩形 [-hx, hx] x [-hy, hy]
    rect_edges = [
        (-hx, -hy, hx, -hy),
        (hx, -hy, hx, hy),
        (hx, hy, -hx, hy),
        (-hx, hy, -hx, -hy),
    ]
    if (-hx <= lx1 <= hx and -hy <= ly1 <= hy) or (-hx <= lx2 <= hx and -hy <= ly2 <= hy):
        return 0.0
    for ex1, ey1, ex2, ey2 in rect_edges:
        if segments_intersect(lx1, ly1, lx2, ly2, ex1, ey1, ex2, ey2):
            return 0.0

    # 未相交时，最短距离是矩形四条边到该线段的最小距离
    return min(
        segment_to_segment_distance(lx1, ly1, lx2, ly2, ex1, ey1, ex2, ey2)
        for ex1, ey1, ex2, ey2 in rect_edges
    )
