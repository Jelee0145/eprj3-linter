# 审图规则目录说明 (Rule Catalog)

本目录用于存放 `eprj3-linter` 的规则规范与阈值说明文档，对应实现位于 `src/eprj3_linter/rules/`。

| 规则 ID | 名称 | 类别 | 默认级别 | 判定依据与默认阈值 |
| --- | --- | --- | --- | --- |
| `SCH-CC-001` | Type-C CC 引脚 5.1k 下拉检查 | 原理图 / 跨文档 | `error` | 检测 Type-C 连接器的 CC1 / CC2 是否各自独立经 `5.1kΩ ±10%` 电阻下拉到 GND（禁止 CC1/CC2 短接共用单颗电阻、禁止悬空或阻值错配） |
| `SCH-PWR-001` | 电源引脚悬空检查 | 原理图 / PCB | `error` | 检查原理图 `Pin Type == Power` 或常见电源/地命名的 `PIN` 是否未连导线/网络标签且未标记 `NO_CONNECT`；并辅助检查已分配网表 PCB 中带电源命名的空网络焊盘 |
| `PCB-SILK-001` | 丝印压焊盘检查 | PCB | `warning` | 检查顶层丝印 (`TopSilk=3`) / 底层丝印 (`BottomSilk=4`) 的 `STRING`、可见 `ATTR` 与丝印线段是否与同面焊盘或通孔焊盘 (`Multi=12`) 几何重叠 |
| `PCB-TRACE-001` | 线宽与安全间距检查 | PCB | `error` | 检查铜层走线最小线宽（默认 `>= 6 mil / 0.1524 mm`）及同层异网络走线/焊盘/过孔间最小边缘间距（默认 `>= 6 mil / 0.1524 mm`） |
