"""审图规则引擎与默认规则集管理。"""

from __future__ import annotations

from eprj3_linter.models import Eprj3Project, Finding, LintConfig, LintReport, Severity
from eprj3_linter.rules.base import BaseRule
from eprj3_linter.rules.pcb_silk_pad import SilkOverPadRule
from eprj3_linter.rules.pcb_trace_clearance import TraceWidthAndClearanceRule
from eprj3_linter.rules.sch_power_pin import FloatingPowerPinRule
from eprj3_linter.rules.sch_typec_cc import TypeCCCPulldownRule

_SEVERITY_ORDER = {
    Severity.ERROR: 0,
    Severity.WARNING: 1,
    Severity.INFO: 2,
}


def default_rules() -> list[BaseRule]:
    """返回默认启用的全部审图规则实例。"""
    return [
        TypeCCCPulldownRule(),
        FloatingPowerPinRule(),
        SilkOverPadRule(),
        TraceWidthAndClearanceRule(),
    ]


class LinterEngine:
    """规则驱动审图执行器。"""

    def __init__(self, rules: list[BaseRule] | None = None) -> None:
        self.rules: list[BaseRule] = list(rules) if rules is not None else default_rules()

    def register(self, rule: BaseRule) -> None:
        self.rules.append(rule)

    def active_rules(self, config: LintConfig) -> list[BaseRule]:
        known = {rule.meta.rule_id for rule in self.rules}
        unknown = (set(config.enabled_rules or ()) | set(config.disabled_rules)) - known
        if unknown:
            raise ValueError(f"未知规则 ID: {', '.join(sorted(unknown))}")

        result: list[BaseRule] = []
        for rule in self.rules:
            rid = rule.meta.rule_id
            if config.enabled_rules is not None and rid not in config.enabled_rules:
                continue
            if rid in config.disabled_rules:
                continue
            result.append(rule)
        return result

    def run(self, project: Eprj3Project, config: LintConfig | None = None) -> LintReport:
        cfg = config or LintConfig()
        findings: list[Finding] = []
        active = self.active_rules(cfg)
        for rule in active:
            findings.extend(rule.check(project, cfg))

        findings.sort(
            key=lambda f: (
                _SEVERITY_ORDER.get(f.severity, 9),
                f.rule_id,
                f.file_path,
                f.line_no or 0,
            )
        )

        stats = {
            "rules_executed": [r.meta.rule_id for r in active],
            "schematic_docs": len(project.schematics),
            "pcb_docs": len(project.pcbs),
            "sch_components": sum(len(s.components) for s in project.schematics),
            "sch_pins": sum(len(s.pins) for s in project.schematics),
            "sch_wires": sum(len(s.wires) for s in project.schematics),
            "pcb_components": sum(len(p.components) for p in project.pcbs),
            "pcb_pads": sum(len(p.pads) for p in project.pcbs),
            "pcb_lines": sum(len(p.lines) for p in project.pcbs),
        }

        return LintReport(
            project_name=project.index.name,
            project_dir=str(project.root_dir),
            findings=findings,
            parse_issues=list(project.parse_issues),
            stats=stats,
        )
