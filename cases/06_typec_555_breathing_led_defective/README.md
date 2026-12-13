# 案例 06：Type-C 供电 NE555 呼吸灯小板（典型缺陷版）

## 工程说明

- **工程名称**：`06_typec_555_breathing_led_defective`
- **电路功能**：与案例 05 相同的 Type-C + NE555 呼吸灯小板，故意引入 3 类典型工程缺陷：
  1. `SCH-CC-001`：Type-C `CC2` 下拉电阻 `R2` 误用 `10kΩ`（规范要求 `5.1kΩ ±10%`）。
  2. `PCB-SILK-001`：`D1` 顶层丝印位号直接压在 `D1.1` 焊盘 `(1620, 950) mil` 上。
  3. `PCB-TRACE-001`：`VBUS` 电源走线宽度仅 `4.00 mil`（低于 `6.00 mil` 最小线宽阈值）。
- **预期审图结果**：3 个错误 + 1 个警告，退出码 `1`。

## 1. `lceda-pro` CLI 格式校验

已通过 `D:\LCEDA-Pro\lceda-pro.exe format validate`（v4.1.128.eafc08c8）实测：
- `sch/Main/Sheet1.esch2`：`[PASS]`（`error: 0`）
- `pcb/Board1.epcb2`：`[PASS]`（`error: 0`）

## 2. `eprj3-linter` 实测审图报告

```text
=== eprj3-linter 审图报告: 06_typec_555_breathing_led_defective ===
工程路径: C:\Users\35992\Documents\Alma\2026-12-07\alma\eprj3-linter\cases\06_typec_555_breathing_led_defective
统计: 原理图 1 页 | PCB 1 份 | 错误 3 | 警告 1 | 提示 0

[审图发现]
  1. [ERROR] PCB-TRACE-001 - PCB 走线线宽低于最小阈值
     位置: Top:VBUS (C:\Users\35992\Documents\Alma\2026-12-07\alma\eprj3-linter\cases\06_typec_555_breathing_led_defective\pcb\Board1.epcb2:36)
     说明: Top 走线（网络 `VBUS`）线宽为 4.00 mil (0.102 mm)，低于最小线宽要求 6.00 mil (0.152 mm)。
     建议: 请将走线宽度加粗至 >= 6.0 mil (0.152 mm)。
  2. [ERROR] PCB-TRACE-001 - PCB 走线线宽低于最小阈值
     位置: Top:VBUS (C:\Users\35992\Documents\Alma\2026-12-07\alma\eprj3-linter\cases\06_typec_555_breathing_led_defective\pcb\Board1.epcb2:37)
     说明: Top 走线（网络 `VBUS`）线宽为 4.00 mil (0.102 mm)，低于最小线宽要求 6.00 mil (0.152 mm)。
     建议: 请将走线宽度加粗至 >= 6.0 mil (0.152 mm)。
  3. [ERROR] SCH-CC-001 - Type-C CC2 下拉电阻阻值不符合 5.1kΩ 规范
     位置: J1.CC2 (C:\Users\35992\Documents\Alma\2026-12-07\alma\eprj3-linter\cases\06_typec_555_breathing_led_defective\sch\Main\Sheet1.esch2:8)
     说明: Type-C 连接器 J1 的 CC2 网络（`CC2`）已连接接地电阻 [R2=10k]，但不在 5.1kΩ ±10% 范围内。
     建议: 请将下拉电阻更换为 5.1kΩ (1%)。
  4. [WARNING] PCB-SILK-001 - 丝印文字压焊盘
     位置: TopSilk:D1 -> D1.1 (C:\Users\35992\Documents\Alma\2026-12-07\alma\eprj3-linter\cases\06_typec_555_breathing_led_defective\pcb\Board1.epcb2:28)
     说明: TopSilk 丝印 `D1` (1620.0, 950.0 mil / 41.15, 24.13 mm) 与焊盘 D1.1 (1620.0, 950.0 mil) 重叠。
     建议: 请移动或缩小丝印文字，使其与焊盘铜皮及阻焊开窗边缘保持安全距离。

[lceda-pro CLI 格式校验]
  - [PASS] C:\Users\35992\Documents\Alma\2026-12-07\alma\eprj3-linter\cases\06_typec_555_breathing_led_defective\pcb\Board1.epcb2
  - [PASS] C:\Users\35992\Documents\Alma\2026-12-07\alma\eprj3-linter\cases\06_typec_555_breathing_led_defective\sch\Main\Sheet1.esch2
```
