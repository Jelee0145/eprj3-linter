"""eprj3-linter: 嘉立创 EDA 专业版 (.eprj3) 规则驱动审图引擎。"""

from eprj3_linter.models import (
    DocHead,
    Eprj3Project,
    Finding,
    LintConfig,
    LintReport,
    PcbComponent,
    PcbDocument,
    PcbLine,
    PcbPad,
    PcbText,
    PcbVia,
    ProjectIndex,
    SchAttribute,
    SchComponent,
    SchDocument,
    SchPin,
    SchWireGroup,
    SchWireSegment,
    Severity,
)
from eprj3_linter.parser import load_project, parse_record_stream
from eprj3_linter.rules.engine import LinterEngine

__version__ = "0.1.0"

__all__ = [
    "__version__",
    "DocHead",
    "Eprj3Project",
    "Finding",
    "LintConfig",
    "LintReport",
    "LinterEngine",
    "PcbComponent",
    "PcbDocument",
    "PcbLine",
    "PcbPad",
    "PcbText",
    "PcbVia",
    "ProjectIndex",
    "SchAttribute",
    "SchComponent",
    "SchDocument",
    "SchPin",
    "SchWireGroup",
    "SchWireSegment",
    "Severity",
    "load_project",
    "parse_record_stream",
]
