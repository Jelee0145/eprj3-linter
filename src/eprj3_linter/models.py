"""eprj3 工程解析与审图结果数据模型。"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any

# 单位换算常量（来自嘉立创 EDA 专业版 doc format 规范）：
# - 原理图/符号坐标单位：0.01 inch = 10 mil = 0.254 mm
# - PCB/封装坐标单位：1 mil = 0.0254 mm
SCH_UNIT_TO_MM = 0.254
SCH_UNIT_TO_MIL = 10.0
PCB_MIL_TO_MM = 0.0254

# 常用 PCB 层编号（来自 ELayerCode）
LAYER_TOP = 1
LAYER_BOTTOM = 2
LAYER_TOP_SILK = 3
LAYER_BOTTOM_SILK = 4
LAYER_TOP_SOLDER = 5
LAYER_BOTTOM_SOLDER = 6
LAYER_OUTLINE = 11
LAYER_MULTI = 12
COPPER_LAYER_IDS = frozenset({LAYER_TOP, LAYER_BOTTOM, *range(15, 45)})
SILK_LAYER_IDS = frozenset({LAYER_TOP_SILK, LAYER_BOTTOM_SILK})


class Severity(str, Enum):
    """规则告警级别。"""

    ERROR = "error"
    WARNING = "warning"
    INFO = "info"


@dataclass(slots=True)
class ParseIssue:
    """解析过程中的非致命警告或格式问题。"""

    file_path: str
    line_no: int
    message: str


@dataclass(slots=True)
class RawRecord:
    """逐行 JSON 流中的单条原始记录（已完成最终一致性合并后）。"""

    record_type: str
    record_id: str | None
    ticket: int
    client: str
    payload: dict[str, Any]
    line_no: int
    file_path: str


@dataclass(slots=True)
class DocHead:
    """文档头（DOCHEAD）元数据。"""

    doc_type: str
    uuid: str
    client: str
    ticket: int = 0
    update_time: int | None = None
    version: str | None = None
    edit_version: str | None = None


@dataclass(slots=True)
class SchAttribute:
    """原理图属性行（ATTR）。"""

    id: str
    parent_id: str
    key: str
    value: str
    x: float | None = None
    y: float | None = None
    x_mm: float | None = None
    y_mm: float | None = None
    key_visible: bool = False
    value_visible: bool = False
    line_no: int = 0


@dataclass(slots=True)
class SchPin:
    """原理图/符号引脚（PIN）。"""

    id: str
    part_id: str
    x: float
    y: float
    x_mm: float
    y_mm: float
    length: float
    rotation: float
    pin_name: str = ""
    pin_number: str = ""
    pin_type: str = ""
    no_connect: bool = False
    attrs: dict[str, str] = field(default_factory=dict)
    line_no: int = 0
    parent_component_id: str = ""

    def tip_xy(self) -> tuple[float, float]:
        """返回引脚连线端（外端）的原理图坐标（0.01 inch）。

        在嘉立创 EDA 原理图引脚定义中，x/y 为引脚根部或连接点位置；
        同时提供连接点与延伸端点，供导线拓扑匹配。
        """
        import math

        rad = math.radians(self.rotation)
        return (
            round(self.x + self.length * math.cos(rad), 4),
            round(self.y + self.length * math.sin(rad), 4),
        )


@dataclass(slots=True)
class SchWireSegment:
    """原理图导线线段（LINE 挂在 WIRE 上）。"""

    id: str
    line_group: str
    start_x: float
    start_y: float
    end_x: float
    end_y: float
    start_x_mm: float
    start_y_mm: float
    end_x_mm: float
    end_y_mm: float
    line_no: int = 0


@dataclass(slots=True)
class SchWireGroup:
    """原理图导线组（WIRE）及其所属网络名与线段集合。"""

    id: str
    net_name: str = ""
    segments: list[SchWireSegment] = field(default_factory=list)
    attrs: dict[str, str] = field(default_factory=dict)
    line_no: int = 0


@dataclass(slots=True)
class SchComponent:
    """原理图器件或网络标志（COMPONENT）。"""

    id: str
    part_id: str
    x: float
    y: float
    x_mm: float
    y_mm: float
    rotation: float
    is_mirror: bool
    attrs: dict[str, str] = field(default_factory=dict)
    raw_attrs_rows: list[SchAttribute] = field(default_factory=list)
    line_no: int = 0

    @property
    def designator(self) -> str:
        return self.attrs.get("Designator") or self.attrs.get("Name") or self.id

    @property
    def value(self) -> str:
        return self.attrs.get("Value", "")

    @property
    def device_name(self) -> str:
        return self.attrs.get("DeviceName") or self.attrs.get("Name") or ""

    @property
    def footprint_name(self) -> str:
        return self.attrs.get("FootprintName") or self.attrs.get("Footprint") or ""

    @property
    def net_label(self) -> str:
        """若该 COMPONENT 为网络标签/网络端口/电源符号，返回其网络名。"""
        return self.attrs.get("Global Net Name") or self.attrs.get("Name") or ""


@dataclass(slots=True)
class SchDocument:
    """单个原理图文档（.esch2 / .esym）。"""

    file_path: Path
    title: str
    doc_head: DocHead | None
    schematic_uuid: str = ""
    components: list[SchComponent] = field(default_factory=list)
    pins: list[SchPin] = field(default_factory=list)
    wires: list[SchWireGroup] = field(default_factory=list)
    attributes: list[SchAttribute] = field(default_factory=list)
    raw_records: list[RawRecord] = field(default_factory=list)


@dataclass(slots=True)
class PcbPad:
    """PCB 焊盘（PAD）。坐标与尺寸单位同时保留 mil 与 mm。"""

    id: str
    layer_id: int
    net_name: str
    num: str
    center_x_mil: float
    center_y_mil: float
    width_mil: float
    height_mil: float
    pad_type: str
    angle: float = 0.0
    hole_width_mil: float = 0.0
    hole_height_mil: float = 0.0
    plated: bool = True
    parent_component_id: str = ""
    line_no: int = 0

    @property
    def center_x_mm(self) -> float:
        return self.center_x_mil * PCB_MIL_TO_MM

    @property
    def center_y_mm(self) -> float:
        return self.center_y_mil * PCB_MIL_TO_MM

    @property
    def width_mm(self) -> float:
        return self.width_mil * PCB_MIL_TO_MM

    @property
    def height_mm(self) -> float:
        return self.height_mil * PCB_MIL_TO_MM


@dataclass(slots=True)
class PcbVia:
    """PCB 过孔（VIA）。"""

    id: str
    net_name: str
    x_mil: float
    y_mil: float
    diameter_mil: float
    hole_diameter_mil: float
    start_layer_id: int = LAYER_TOP
    end_layer_id: int = LAYER_BOTTOM
    line_no: int = 0


@dataclass(slots=True)
class PcbLine:
    """PCB 直线/走线（LINE）。"""

    id: str
    layer_id: int
    net_name: str
    start_x_mil: float
    start_y_mil: float
    end_x_mil: float
    end_y_mil: float
    width_mil: float
    line_no: int = 0

    @property
    def width_mm(self) -> float:
        return self.width_mil * PCB_MIL_TO_MM


@dataclass(slots=True)
class PcbText:
    """PCB 文本（STRING 或可见的 ATTR）。"""

    id: str
    layer_id: int
    text: str
    x_mil: float
    y_mil: float
    font_size_mil: float
    stroke_width_mil: float
    angle: float = 0.0
    parent_id: str = ""
    attr_key: str = ""
    source_type: str = "STRING"
    line_no: int = 0


@dataclass(slots=True)
class PcbComponent:
    """PCB 器件实例（COMPONENT）。"""

    id: str
    layer_id: int
    x_mil: float
    y_mil: float
    angle: float
    attrs: dict[str, str] = field(default_factory=dict)
    line_no: int = 0

    @property
    def designator(self) -> str:
        return self.attrs.get("Designator") or self.attrs.get("Name") or self.id


@dataclass(slots=True)
class PcbNet:
    """PCB 网络定义（NET）。"""

    name: str
    net_type: str | None = None
    differential_name: str | None = None


@dataclass(slots=True)
class PcbDocument:
    """单个 PCB 文档（.epcb2）。"""

    file_path: Path
    title: str
    doc_head: DocHead | None
    components: list[PcbComponent] = field(default_factory=list)
    pads: list[PcbPad] = field(default_factory=list)
    vias: list[PcbVia] = field(default_factory=list)
    lines: list[PcbLine] = field(default_factory=list)
    texts: list[PcbText] = field(default_factory=list)
    nets: dict[str, PcbNet] = field(default_factory=dict)
    raw_records: list[RawRecord] = field(default_factory=list)


@dataclass(slots=True)
class ProjectIndex:
    """工程根目录 `<name>.eprj3` JSON 索引信息。"""

    file_path: Path | None
    name: str
    format: str = "folder"
    boards: dict[str, Any] = field(default_factory=dict)
    schematics: dict[str, Any] = field(default_factory=dict)
    sheets: dict[str, Any] = field(default_factory=dict)
    pcbs: dict[str, Any] = field(default_factory=dict)
    panels: dict[str, Any] = field(default_factory=dict)
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class Eprj3Project:
    """完整加载后的 .eprj3 工程模型。"""

    root_dir: Path
    index: ProjectIndex
    schematics: list[SchDocument] = field(default_factory=list)
    pcbs: list[PcbDocument] = field(default_factory=list)
    parse_issues: list[ParseIssue] = field(default_factory=list)
    # 汇总格式问题与还原完整性提示，保留 parse_issues 的原有格式诊断语义。
    parse_warnings: list[str] = field(default_factory=list)


@dataclass(slots=True)
class LintConfig:
    """审图规则参数配置（PCB 默认采用通用 6 mil 制程基线）。"""

    min_trace_width_mil: float = 6.0
    min_clearance_mil: float = 6.0
    silk_pad_margin_mil: float = 0.0
    cc_target_ohms: float = 5100.0
    cc_tolerance_ratio: float = 0.10
    enabled_rules: set[str] | None = None
    disabled_rules: set[str] = field(default_factory=set)


@dataclass(slots=True)
class Finding:
    """单条审图违规/提示结果。"""

    rule_id: str
    severity: Severity
    category: str
    title: str
    message: str
    file_path: str
    line_no: int | None = None
    element_id: str | None = None
    location: str | None = None
    suggestion: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "rule_id": self.rule_id,
            "severity": self.severity.value,
            "category": self.category,
            "title": self.title,
            "message": self.message,
            "file_path": self.file_path,
            "line_no": self.line_no,
            "element_id": self.element_id,
            "location": self.location,
            "suggestion": self.suggestion,
            "metadata": self.metadata,
        }


@dataclass(slots=True)
class LintReport:
    """完整工程审图报告。"""

    project_name: str
    project_dir: str
    findings: list[Finding] = field(default_factory=list)
    parse_issues: list[ParseIssue] = field(default_factory=list)
    cli_validation: list[dict[str, Any]] = field(default_factory=list)
    stats: dict[str, Any] = field(default_factory=dict)

    @property
    def error_count(self) -> int:
        return sum(1 for f in self.findings if f.severity == Severity.ERROR)

    @property
    def warning_count(self) -> int:
        return sum(1 for f in self.findings if f.severity == Severity.WARNING)

    @property
    def info_count(self) -> int:
        return sum(1 for f in self.findings if f.severity == Severity.INFO)

    def to_dict(self) -> dict[str, Any]:
        return {
            "project_name": self.project_name,
            "project_dir": self.project_dir,
            "summary": {
                "total": len(self.findings),
                "errors": self.error_count,
                "warnings": self.warning_count,
                "info": self.info_count,
                "parse_issues": len(self.parse_issues),
            },
            "stats": self.stats,
            "findings": [f.to_dict() for f in self.findings],
            "parse_issues": [
                {
                    "file_path": p.file_path,
                    "line_no": p.line_no,
                    "message": p.message,
                }
                for p in self.parse_issues
            ],
            "cli_validation": self.cli_validation,
        }
