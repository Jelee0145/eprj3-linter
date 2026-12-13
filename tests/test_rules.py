"""核心审图规则（正例/反例）单元测试。"""

from __future__ import annotations

import unittest
from pathlib import Path

from eprj3_linter.models import (
    LAYER_BOTTOM_SILK,
    LAYER_TOP,
    LAYER_TOP_SILK,
    Eprj3Project,
    LintConfig,
    PcbComponent,
    PcbDocument,
    PcbLine,
    PcbNet,
    PcbPad,
    PcbText,
    ProjectIndex,
    SchComponent,
    SchDocument,
    SchPin,
    SchWireGroup,
    SchWireSegment,
)
from eprj3_linter.rules.engine import LinterEngine


def _empty_project(name: str = "unit") -> Eprj3Project:
    return Eprj3Project(root_dir=Path("."), index=ProjectIndex(file_path=None, name=name))


class RuleTests(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = LinterEngine()

    def test_typec_cc_shorted_together_fails(self) -> None:
        proj = _empty_project("cc_short")
        pcb = PcbDocument(file_path=Path("Board1.epcb2"), title="Board1", doc_head=None)
        pcb.components = [
            PcbComponent(id="j1", layer_id=LAYER_TOP, x_mil=0, y_mil=0, angle=0, attrs={"Designator": "J1", "DeviceName": "TYPE-C-16P"}),
            PcbComponent(id="r1", layer_id=LAYER_TOP, x_mil=100, y_mil=0, angle=0, attrs={"Designator": "R1", "Value": "5.1k"}),
        ]
        pcb.pads = [
            PcbPad(id="j1p1", layer_id=LAYER_TOP, net_name="CC1", num="A5", center_x_mil=0, center_y_mil=0, width_mil=20, height_mil=40, pad_type="RECT", parent_component_id="j1"),
            PcbPad(id="j1p2", layer_id=LAYER_TOP, net_name="CC1", num="B5", center_x_mil=40, center_y_mil=0, width_mil=20, height_mil=40, pad_type="RECT", parent_component_id="j1"),
            PcbPad(id="r1p1", layer_id=LAYER_TOP, net_name="CC1", num="1", center_x_mil=100, center_y_mil=0, width_mil=20, height_mil=20, pad_type="RECT", parent_component_id="r1"),
            PcbPad(id="r1p2", layer_id=LAYER_TOP, net_name="GND", num="2", center_x_mil=150, center_y_mil=0, width_mil=20, height_mil=20, pad_type="RECT", parent_component_id="r1"),
        ]
        proj.pcbs = [pcb]
        report = self.engine.run(proj, LintConfig(enabled_rules={"SCH-CC-001"}))
        self.assertEqual(len(report.findings), 1)
        self.assertEqual(report.findings[0].rule_id, "SCH-CC-001")
        self.assertIn("短接", report.findings[0].title)

    def test_typec_cc_5k1_notation_passes(self) -> None:
        proj = _empty_project("cc_ok")
        pcb = PcbDocument(file_path=Path("Board1.epcb2"), title="Board1", doc_head=None)
        pcb.components = [
            PcbComponent(id="j1", layer_id=LAYER_TOP, x_mil=0, y_mil=0, angle=0, attrs={"Designator": "J1", "DeviceName": "USB-C"}),
            PcbComponent(id="r1", layer_id=LAYER_TOP, x_mil=100, y_mil=0, angle=0, attrs={"Designator": "R1", "Value": "5K1"}),
            PcbComponent(id="r2", layer_id=LAYER_TOP, x_mil=200, y_mil=0, angle=0, attrs={"Designator": "R2", "Value": "5100"}),
        ]
        pcb.pads = [
            PcbPad(id="j1p1", layer_id=LAYER_TOP, net_name="CC1", num="A5", center_x_mil=0, center_y_mil=0, width_mil=20, height_mil=40, pad_type="RECT", parent_component_id="j1"),
            PcbPad(id="j1p2", layer_id=LAYER_TOP, net_name="CC2", num="B5", center_x_mil=40, center_y_mil=0, width_mil=20, height_mil=40, pad_type="RECT", parent_component_id="j1"),
            PcbPad(id="r1p1", layer_id=LAYER_TOP, net_name="CC1", num="1", center_x_mil=100, center_y_mil=0, width_mil=20, height_mil=20, pad_type="RECT", parent_component_id="r1"),
            PcbPad(id="r1p2", layer_id=LAYER_TOP, net_name="GND", num="2", center_x_mil=150, center_y_mil=0, width_mil=20, height_mil=20, pad_type="RECT", parent_component_id="r1"),
            PcbPad(id="r2p1", layer_id=LAYER_TOP, net_name="CC2", num="1", center_x_mil=200, center_y_mil=0, width_mil=20, height_mil=20, pad_type="RECT", parent_component_id="r2"),
            PcbPad(id="r2p2", layer_id=LAYER_TOP, net_name="GND", num="2", center_x_mil=250, center_y_mil=0, width_mil=20, height_mil=20, pad_type="RECT", parent_component_id="r2"),
        ]
        proj.pcbs = [pcb]
        report = self.engine.run(proj, LintConfig(enabled_rules={"SCH-CC-001"}))
        self.assertEqual(report.findings, [])

    def test_floating_power_pin_sch_pin_positive_and_negative(self) -> None:
        proj = _empty_project("pwr_pins")
        sch = SchDocument(file_path=Path("Sheet1.esch2"), title="Sheet1", doc_head=None)
        sch.components = [
            SchComponent(id="u1", part_id="p1", x=100, y=100, x_mm=25.4, y_mm=25.4, rotation=0, is_mirror=False, attrs={"Designator": "U1"})
        ]
        sch.pins = [
            SchPin(id="pin_vin", part_id="p1", x=90, y=100, x_mm=22.86, y_mm=25.4, length=4, rotation=180, pin_name="VIN", pin_number="1", pin_type="Power"),
            SchPin(id="pin_vout", part_id="p1", x=110, y=100, x_mm=27.94, y_mm=25.4, length=4, rotation=0, pin_name="VOUT", pin_number="2", pin_type="Power"),
            SchPin(id="pin_nc", part_id="p1", x=100, y=110, x_mm=25.4, y_mm=27.94, length=4, rotation=90, pin_name="VDD", pin_number="3", pin_type="Power", no_connect=True),
        ]
        sch.wires = [
            SchWireGroup(
                id="w1",
                net_name="3V3",
                segments=[SchWireSegment(id="s1", line_group="w1", start_x=114, start_y=100, end_x=140, end_y=100, start_x_mm=0, start_y_mm=0, end_x_mm=0, end_y_mm=0)],
            )
        ]
        proj.schematics = [sch]
        report = self.engine.run(proj, LintConfig(enabled_rules={"SCH-PWR-001"}))
        self.assertEqual(len(report.findings), 1)
        self.assertEqual(report.findings[0].location, "U1.VIN")

    def test_silk_over_pad_layer_isolation(self) -> None:
        proj = _empty_project("silk")
        pcb = PcbDocument(file_path=Path("Board1.epcb2"), title="Board1", doc_head=None)
        pcb.pads = [
            PcbPad(id="p1", layer_id=LAYER_TOP, net_name="VCC", num="1", center_x_mil=500, center_y_mil=500, width_mil=40, height_mil=40, pad_type="RECT")
        ]
        # 底层丝印与顶层贴片焊盘在不同面，不应误报
        pcb.texts = [
            PcbText(id="t_bot", layer_id=LAYER_BOTTOM_SILK, text="U1", x_mil=500, y_mil=500, font_size_mil=40, stroke_width_mil=6),
            PcbText(id="t_top_far", layer_id=LAYER_TOP_SILK, text="U1", x_mil=600, y_mil=500, font_size_mil=40, stroke_width_mil=6),
        ]
        proj.pcbs = [pcb]
        report = self.engine.run(proj, LintConfig(enabled_rules={"PCB-SILK-001"}))
        self.assertEqual(report.findings, [])

        # 顶层丝印移至焊盘上，应准确告警
        pcb.texts.append(
            PcbText(id="t_top_hit", layer_id=LAYER_TOP_SILK, text="U1", x_mil=500, y_mil=500, font_size_mil=40, stroke_width_mil=6)
        )
        report2 = self.engine.run(proj, LintConfig(enabled_rules={"PCB-SILK-001"}))
        self.assertEqual(len(report2.findings), 1)
        self.assertEqual(report2.findings[0].rule_id, "PCB-SILK-001")

    def test_trace_width_and_clearance_same_net_ignored(self) -> None:
        proj = _empty_project("trace")
        pcb = PcbDocument(file_path=Path("Board1.epcb2"), title="Board1", doc_head=None)
        pcb.nets = {"VCC": PcbNet(name="VCC")}
        # 同网络平行走线即便距离很近也不应报安全间距违规
        pcb.lines = [
            PcbLine(id="l1", layer_id=LAYER_TOP, net_name="VCC", start_x_mil=0, start_y_mil=0, end_x_mil=100, end_y_mil=0, width_mil=8),
            PcbLine(id="l2", layer_id=LAYER_TOP, net_name="VCC", start_x_mil=0, start_y_mil=10, end_x_mil=100, end_y_mil=10, width_mil=8),
        ]
        proj.pcbs = [pcb]
        report = self.engine.run(proj, LintConfig(enabled_rules={"PCB-TRACE-001"}))
        self.assertEqual(report.findings, [])


if __name__ == "__main__":
    unittest.main()
