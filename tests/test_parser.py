"""解析器单元测试：流格式、最终一致性、删除语义、Y轴翻转与索引加载。"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from eprj3_linter.models import PCB_MIL_TO_MM, SCH_UNIT_TO_MM
from eprj3_linter.parser import load_project, parse_record_stream


class ParserTests(unittest.TestCase):
    def test_eventual_consistency_ticket_and_client_tiebreak_and_delete(self) -> None:
        stream = "\n".join(
            [
                '{"type":"DOCHEAD","ticket":1}||{"docType":"SCH_PAGE","uuid":"u1","client":"c_b","ticket":1}|',
                '{"type":"COMPONENT","ticket":2,"id":"comp1"}||{"zIndex":1,"yAxisDirection":"up","partId":"p1","x":10,"y":-20,"rotation":0,"isMirror":false,"attrs":{"DeviceName":"OLD","Devices":"","FootprintName":"","Footprints":"","SymbolName":"","Symbols":""}}|',
                '{"type":"COMPONENT","ticket":5,"id":"comp1"}||{"zIndex":1,"yAxisDirection":"up","partId":"p1","x":30,"y":-40,"rotation":0,"isMirror":false,"attrs":{"DeviceName":"NEW","Devices":"","FootprintName":"","Footprints":"","SymbolName":"","Symbols":""}}|',
                '{"type":"COMPONENT","ticket":3,"id":"comp1"}||{"zIndex":1,"yAxisDirection":"up","partId":"p1","x":99,"y":-99,"rotation":0,"isMirror":false,"attrs":{"DeviceName":"STALE","Devices":"","FootprintName":"","Footprints":"","SymbolName":"","Symbols":""}}|',
                '{"type":"ATTR","ticket":4,"id":"attr_del","client":"z"}||{"parentId":"comp1","key":"Temp","value":"1"}|',
                '{"type":"ATTR","ticket":6,"id":"attr_del","client":"z"}||""|',
                '{"type":"ATTR","ticket":7,"id":"attr_tie","client":"client_b"}||{"parentId":"comp1","key":"Tie","value":"B"}|',
                '{"type":"ATTR","ticket":7,"id":"attr_tie","client":"client_a"}||{"parentId":"comp1","key":"Tie","value":"A"}|',
            ]
        )
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "test.esch2"
            p.write_text(stream + "\n", encoding="utf-8")
            doc_head, records, issues = parse_record_stream(p)

        self.assertEqual(issues, [])
        self.assertIsNotNone(doc_head)
        assert doc_head is not None
        self.assertEqual(doc_head.doc_type, "SCH_PAGE")
        by_id = {r.record_id: r for r in records}
        self.assertIn("comp1", by_id)
        self.assertEqual(by_id["comp1"].payload["attrs"]["DeviceName"], "NEW")
        self.assertNotIn("attr_del", by_id)
        self.assertEqual(by_id["attr_tie"].payload["value"], "A")

    def test_delete_doc_empties_records(self) -> None:
        stream = "\n".join(
            [
                '{"type":"DOCHEAD","ticket":1}||{"docType":"PCB","uuid":"p1","client":"c1","ticket":1}|',
                '{"type":"LINE","ticket":2,"id":"ln1"}||{"layerId":1,"netName":"VCC","startX":0,"startY":0,"endX":100,"endY":0,"width":10}|',
                '{"type":"DELETE_DOC","ticket":3}||""|',
            ]
        )
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "deleted.epcb2"
            p.write_text(stream + "\n", encoding="utf-8")
            _, records, issues = parse_record_stream(p)
        self.assertEqual(issues, [])
        self.assertEqual(records, [])

    def test_load_project_by_dir_and_eprj3_file_and_units(self) -> None:
        case_dir = Path(__file__).resolve().parents[1] / "cases" / "04_clean_reference_board"
        proj_from_dir = load_project(case_dir)
        proj_from_file = load_project(case_dir / "04_clean_reference_board.eprj3")

        self.assertEqual(proj_from_dir.index.name, "04_clean_reference_board")
        self.assertEqual(len(proj_from_dir.schematics), 1)
        self.assertEqual(len(proj_from_dir.pcbs), 1)
        self.assertEqual(len(proj_from_file.schematics), 1)
        self.assertEqual(proj_from_dir.parse_issues, [])

        # 验证 Y 轴归一化（yAxisDirection="up" 时 y=-100 翻转后为 +100）及单位换算
        j1 = next(c for c in proj_from_dir.schematics[0].components if c.designator == "J1")
        self.assertAlmostEqual(j1.y, 100.0)
        self.assertAlmostEqual(j1.x_mm, 100.0 * SCH_UNIT_TO_MM)

        # 验证 PCB 单位（1 mil = 0.0254 mm）与复合/前缀焊盘归属
        pcb = proj_from_dir.pcbs[0]
        self.assertIn("CC1", pcb.nets)
        pad_a5 = next(p for p in pcb.pads if p.num == "A5")
        self.assertAlmostEqual(pad_a5.center_x_mm, 960.0 * PCB_MIL_TO_MM)
        self.assertTrue(bool(pad_a5.parent_component_id))


if __name__ == "__main__":
    unittest.main()
