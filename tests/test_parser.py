"""解析器单元测试：流格式、最终一致性、删除语义、Y轴翻转与索引加载。"""

from __future__ import annotations

import json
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

    def test_flat_cases_keep_pad_counts_and_report_missing_pins(self) -> None:
        cases = Path(__file__).resolve().parents[1] / "cases"
        for case_no, count in enumerate((7, 2, 3, 8, 13, 13), 1):
            with self.subTest(case=case_no):
                project = load_project(next(cases.glob(f"{case_no:02d}_*")))
                board, = project.pcbs
                self.assertEqual(len(board.pads), count)
                self.assertEqual(project.parse_issues, [])
                self.assertIn("未还原任何引脚", " ".join(project.parse_warnings))

    def test_empty_payload_without_trailing_pipe(self) -> None:
        stream = "\n".join(
            [
                '{"type":"DOCHEAD","ticket":1}||{"docType":"SCH_PAGE","uuid":"s1","client":"c1"}|',
                '{"type":"ATTR","ticket":2,"id":"a1"}||{"parentId":"u1","key":"Name","val":"R1"}|',
                '{"type":"ATTR","ticket":3,"id":"a2"}||',
                '{"type":"ATTR","ticket":4,"id":"a3"}|||',
            ]
        )
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "empty_payload.esch2"
            p.write_text(stream + "\n", encoding="utf-8")
            doc_head, records, issues = parse_record_stream(p)
        self.assertEqual(issues, [])
        self.assertIsNotNone(doc_head)
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0].record_id, "a1")

    def test_dochead_scope_isolation_and_wire_line_group(self) -> None:
        from eprj3_linter.parser import _build_sch_document

        stream = "\n".join(
            [
                '{"type":"DOCHEAD","ticket":1}||{"docType":"SYMBOL","uuid":"sym1","client":"c1"}|',
                '{"type":"PIN","ticket":2,"id":"e4"}||{"partId":"sym1","x":0,"y":0}|',
                '{"type":"DOCHEAD","ticket":3}||{"docType":"SCH_PAGE","uuid":"page1","client":"c1"}|',
                '{"type":"COMPONENT","ticket":4,"id":"e4"}||{"partId":"sym1","x":100,"y":200,"yAxisDirection":"up"}|',
                '{"type":"WIRE","ticket":5,"id":"w1"}||{"zIndex":1}|',
                '{"type":"LINE","ticket":6,"id":"l1"}||{"startX":250,"startY":745,"endX":315,"endY":745,"lineGroup":"w1","yAxisDirection":"up"}|',
            ]
        )
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "scoped.esch2"
            p.write_text(stream + "\n", encoding="utf-8")
            doc_head, records, issues = parse_record_stream(p)
            doc = _build_sch_document(p, doc_head, records)
        self.assertEqual(issues, [])
        self.assertEqual(len(doc.pins), 0)
        self.assertEqual(len(doc.components), 1)
        self.assertEqual(doc.components[0].id, "e4")
        self.assertEqual(len(doc.wires), 1)
        self.assertEqual(len(doc.wires[0].segments), 1)
        self.assertAlmostEqual(doc.wires[0].segments[0].start_y, -745.0)

    def test_decode_cli_output_utf8_and_gbk(self) -> None:
        from eprj3_linter.lceda_cli import _decode_cli_output

        text = '{"ok":false,"message":"中文校验提示"}'
        self.assertEqual(_decode_cli_output(text.encode("utf-8")), text)
        self.assertEqual(_decode_cli_output(text.encode("gbk")), text)

    def test_page_before_symbol_and_child_deletion(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "page.esch2"
            for deleted in (False, True):
                with self.subTest(deleted=deleted):
                    stream = [
                        '{"type":"DOCHEAD"}||{"docType":"SCH_PAGE","uuid":"page"}|',
                        '{"type":"WIRE","id":"w1"}||{}|',
                        '{"type":"DOCHEAD"}||{"docType":"SYMBOL","uuid":"s1"}|',
                        '{"type":"PIN","id":"e1"}||{"x":10}|',
                    ]
                    if deleted:
                        stream.append('{"type":"DELETE_DOC"}|||')
                    path.write_text("\n".join(stream), encoding="utf-8")
                    head, records, issues = parse_record_stream(path)
                    self.assertEqual(issues, [])
                    self.assertEqual(head.uuid, "page")
                    self.assertEqual([r.record_id for r in records], ["w1"])

    def test_standalone_library_only_instantiates_referenced_symbols(self) -> None:
        from eprj3_linter.models import LintConfig
        from eprj3_linter.rules.engine import LinterEngine

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "test.eprj3").write_text("{}", encoding="utf-8")
            (root / "sch").mkdir()
            (root / "sch/lib.esym").write_text(
                '{"type":"DOCHEAD"}||{"docType":"SYMBOL","uuid":"s1"}|\n'
                '{"type":"PIN","id":"pin"}||{"x":5,"y":6}|\n'
                '{"type":"ATTR","id":"name"}||{"parentId":"pin","key":"Pin Name","value":"VCC"}|',
                encoding="utf-8",
            )
            page = root / "sch/page.esch2"
            page.write_text('{"type":"LINE","id":"l"}||{"startX":1,"endX":2}|', encoding="utf-8")
            project = load_project(root)
            self.assertEqual(len(project.schematics), 1)
            self.assertEqual(project.schematics[0].pins, [])
            report = LinterEngine().run(project, LintConfig())
            self.assertNotIn("SCH-PWR-001", [f.rule_id for f in report.findings])
            page.write_text('{"type":"COMPONENT","id":"c1"}||{"symbolUuid":"s1","x":20}|', encoding="utf-8")
            pin, = load_project(root).schematics[0].pins
            self.assertEqual((pin.pin_name, pin.x, pin.y), ("VCC", 25, 6))

    def test_device_instances_and_pad_net_variants(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "test.eprj3").write_text("{}", encoding="utf-8")
            (root / "sch").mkdir()
            (root / "pcb").mkdir()
            (root / "sch/page.esch2").write_text(
                '{"type":"DOCHEAD"}||{"docType":"SCH_PAGE","uuid":"page"}|\n'
                '{"type":"COMPONENT","id":"c1"}||{"partId":"A","x":100,"y":200,"rotation":90,'
                '"isMirror":true,"scale":2,"offsetX":3,"offsetY":4,"attrs":{"Device":"D"}}|\n'
                '{"type":"DOCHEAD"}||{"docType":"SYMBOL","uuid":"S"}|\n'
                '{"type":"PIN","id":"e1"}||{"partId":"A","x":5,"y":2,"length":3}|\n'
                '{"type":"ATTR","id":"a"}||{"parentId":"e1","key":"Pin Name","value":"IN"}|\n'
                '{"type":"PIN","id":"e2"}||{"partId":"B","x":10,"y":20}|\n'
                '{"type":"DOCHEAD"}||{"docType":"DEVICE","uuid":"D"}|\n'
                '{"type":"META","id":"META"}||{"attributes":{"Symbol":"S","Footprint":"F"}}|',
                encoding="utf-8",
            )
            rows = [
                '{"type":"DOCHEAD"}||{"docType":"PCB","uuid":"pcb"}|',
                '{"type":"COMPONENT","id":"e123"}||{"deviceId":"D","x":50,"y":60,"angle":90,'
                '"isMirror":true,"scale":2,"offsetX":3,"offsetY":4}',
                '{"type":"ATTR","id":"a"}||{"parentId":"e123","key":"Designator","value":"U5"}|',
                '{"type":"PAD","id":"flat"}||{"parentId":"e123","num":"5","centerX":888}|',
            ]
            for key, net in [("e123.1", "A"), (["e123", 2], "B"), ("U5-3", "C"),
                             ('["PAD_NET","e123","4","p4"]', "D"), ("(e123,5)", "E")]:
                rows.append(json.dumps({"type": "PAD_NET", "id": key}) + "||" + json.dumps({"padNet": net}) + "|")
            rows.append('{"type":"DOCHEAD"}||{"docType":"FOOTPRINT","uuid":"F"}|')
            for i in range(1, 6):
                rows.append(json.dumps({"type": "PAD", "id": f"p{i}"}) + "||" + json.dumps({
                    "num": i, "centerX": i, "centerY": 3, "defaultPad": {"width": 10, "height": 4},
                }) + "|")
            (root / "pcb/board.epcb2").write_text("\n".join(rows), encoding="utf-8")
            project = load_project(root)
            self.assertEqual(project.parse_warnings, [])
            pin, = project.schematics[0].pins
            self.assertEqual((pin.pin_name, pin.parent_component_id, pin.length), ("IN", "c1", 6))
            self.assertEqual((pin.x, pin.y, pin.rotation), (99, 194, 270))
            self.assertAlmostEqual(pin.y_mm, 194 * SCH_UNIT_TO_MM)
            pads = sorted(project.pcbs[0].pads, key=lambda pad: pad.num)
            self.assertEqual([pad.net_name for pad in pads], list("ABCDE"))
            self.assertEqual((pads[0].center_x_mil, pads[0].center_y_mil, pads[0].angle), (47, 62, 270))
            self.assertEqual((pads[0].width_mil, pads[0].height_mil), (20, 8))
            self.assertEqual(pads[-1].center_x_mil, 888)

    def test_external_footprint_repeated_numbers_and_orphan_net(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "test.eprj3").write_text("{}", encoding="utf-8")
            (root / "pcb").mkdir()
            (root / "pcb/board.epcb2").write_text(
                '{"type":"COMPONENT","id":"c"}||{"footprintUuid":"F","x":10}|\n'
                '{"type":"PAD_NET","id":["PAD_NET","c","1","p1"]}||{"padNet":"A"}|\n'
                '{"type":"PAD_NET","id":["PAD_NET","c","1","p2"]}||{"padNet":"B"}|\n'
                '{"type":"PAD_NET","id":["PAD_NET","c","v","v"]}||{"padNet":"GND"}|\n'
                '{"type":"PAD_NET","id":"missing.1"}||{"padNet":"OTHER"}|', encoding="utf-8",
            )
            (root / "parts.efoo").write_text(
                '{"type":"DOCHEAD","id":"F"}||{"docType":"FOOTPRINT"}|\n'
                '{"type":"PAD","id":"p1"}||{"num":"1","centerX":1}|\n'
                '{"type":"PAD","id":"p2"}||{"num":"1","centerX":2}|\n'
                '{"type":"VIA","id":"v"}||{"x":3}|', encoding="utf-8",
            )
            project = load_project(root)
            board, = project.pcbs
            self.assertEqual([(p.center_x_mil, p.net_name) for p in board.pads], [(11, "A"), (12, "B")])
            via, = board.vias
            self.assertEqual((via.x_mil, via.net_name), (13, "GND"))
            self.assertIn("1 条 PAD_NET", " ".join(project.parse_warnings))

    def test_empty_corrupt_and_unresolved_project_warnings(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            warnings = " ".join(load_project(root).parse_warnings)
            self.assertIn("空工程", warnings)
            self.assertIn("缺失", warnings)
            (root / "test.eprj3").write_bytes(b"\xff")
            (root / "pcb").mkdir()
            (root / "sch").mkdir()
            (root / "pcb/a.epcb2").write_bytes(b"\xff")
            (root / "sch/a.esch2").write_text('{"type":"PIN"}||bad|', encoding="utf-8")
            warnings = " ".join(load_project(root).parse_warnings)
            for message in ("索引解析失败", "文档读取失败", "载荷 JSON 解析失败", "有效对象为零"):
                self.assertIn(message, warnings)
            (root / "test.eprj3").write_text("{}", encoding="utf-8")
            for path in (root / "pcb/a.epcb2", root / "sch/a.esch2"):
                path.write_text('{"type":"COMPONENT","id":"e1"}||{"deviceId":"missing"}|', encoding="utf-8")
            warnings = " ".join(load_project(root).parse_warnings)
            self.assertIn("未还原任何引脚", warnings)
            self.assertIn("未还原任何焊盘", warnings)

    def test_real_sample_stm32_ruler_instances(self) -> None:
        from eprj3_linter.models import LintConfig
        from eprj3_linter.rules.engine import LinterEngine

        sample_dir = Path(__file__).resolve().parents[1] / "cases" / "real_samples" / "STM32Ruler_Demo.eprj3"
        if not sample_dir.exists():
            self.skipTest("real_samples/STM32Ruler_Demo.eprj3 not present")
        proj = load_project(sample_dir)
        self.assertEqual(proj.parse_warnings, [])
        page, = proj.schematics
        board, = proj.pcbs
        self.assertEqual(len(page.pins), 213)
        self.assertEqual(len(board.pads), 181)
        self.assertEqual(sum(bool(p.net_name) for p in board.pads), 170)
        u1 = next(c for c in page.components if c.designator == "U1")
        pins = [pin for pin in page.pins if pin.parent_component_id == u1.id]
        self.assertEqual(len(pins), 48)
        vbat = next(pin for pin in pins if pin.pin_name == "VBAT")
        self.assertEqual((vbat.x, vbat.y), (485, -455))
        h3 = next(c for c in board.components if c.designator == "H3")
        pad = next(p for p in board.pads if p.parent_component_id == h3.id and p.num == "2")
        self.assertEqual(pad.net_name, "+5V")
        self.assertAlmostEqual(pad.center_x_mil, 1102.7559)
        report = LinterEngine().run(proj, LintConfig())
        self.assertNotIn("SCH-PWR-001", [f.rule_id for f in report.findings])


if __name__ == "__main__":
    unittest.main()
