# 案例 05：Type-C 供电 NE555 呼吸灯小板（规范基线版）

## 工程说明

- **工程名称**：`05_typec_555_breathing_led_clean`
- **电路功能**：USB Type-C (`J1`) 5V `VBUS` 供电，CC1 (`R1=5.1k`) 与 CC2 (`R2=5.1k`) 各自独立下拉至 `GND`，驱动 `NE555DR` (`U1`) 产生 `PWM_OUT` 信号点亮蓝光 LED (`D1`)。
- **预期审图结果**：0 错误、0 警告，退出码 `0`。

## 1. `lceda-pro` CLI 格式校验

已通过 `D:\LCEDA-Pro\lceda-pro.exe format validate`（v4.1.128.eafc08c8）实测：
- `sch/Main/Sheet1.esch2`：`[PASS]`（`error: 0`）
- `pcb/Board1.epcb2`：`[PASS]`（`error: 0`）

## 2. `eprj3-linter` 实测审图报告

```text
=== eprj3-linter 审图报告: 05_typec_555_breathing_led_clean ===
工程路径: C:\Users\35992\Documents\Alma\2026-12-07\alma\eprj3-linter\cases\05_typec_555_breathing_led_clean
统计: 原理图 1 页 | PCB 1 份 | 错误 0 | 警告 0 | 提示 0

[审图发现]
  未发现违规项，全部启用规则通过。

[lceda-pro CLI 格式校验]
  - [PASS] C:\Users\35992\Documents\Alma\2026-12-07\alma\eprj3-linter\cases\05_typec_555_breathing_led_clean\pcb\Board1.epcb2
  - [PASS] C:\Users\35992\Documents\Alma\2026-12-07\alma\eprj3-linter\cases\05_typec_555_breathing_led_clean\sch\Main\Sheet1.esch2
```
