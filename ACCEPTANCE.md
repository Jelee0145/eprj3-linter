# 量化验收标准 (Acceptance Criteria)

本文档定义 `eprj3-linter` 第一阶段（基础骨架、核心解析器、第一批规则、本地 CLI 集成与测试案例）的量化验收指标。

---

## 1. 解析器指标

| 指标项 | 目标要求 | 实测验证方式 |
| --- | --- | --- |
| 流格式解析正确率 | `cases/` 下 4 个工程共 8 份 `.esch2`/`.epcb2` 解析 `parse_issues == 0` | `tests/test_parser.py` & `tests/test_cases_and_cli.py` |
| 最终一致性语义 | 同 `(type, id)` 高 `ticket` 覆盖低 `ticket`；同 `ticket` 最小 `client` 胜出；`||""` 与 `DELETE_DOC` 正确删除 | `tests/test_parser.py` |
| 坐标与单位归一化 | 原理图 `yAxisDirection="up"` 正确翻转 Y；原理图 `0.01 inch -> 0.254 mm`，PCB `1 mil -> 0.0254 mm` | `tests/test_parser.py` |
| 索引与目录兼容 | 支持传入工程文件夹路径或 `.eprj3` 文件路径加载 | `tests/test_parser.py` |

## 2. 审图规则与案例指标

| 指标项 | 目标要求 | 对应案例 / 测试 |
| --- | --- | --- |
| 内置规则数量 | `>= 4` 条可独立启用/禁用的规则 | `SCH-CC-001`, `SCH-PWR-001`, `PCB-SILK-001`, `PCB-TRACE-001` |
| 规则正反例覆盖 | 每条规则至少 `1` 个正例（通过）与 `1` 个反例（检出） | `tests/test_rules.py` & `cases/01`–`04` |
| 案例 01 检出精度 | `cases/01_typec_wrong_cc_resistance` 仅触发 `SCH-CC-001`，退出码为 `1` | `tests/test_cases_and_cli.py` |
| 案例 02 检出精度 | `cases/02_pcb_silk_and_width_violations` 触发 `PCB-SILK-001` 与 `PCB-TRACE-001`，退出码为 `1` | `tests/test_cases_and_cli.py` |
| 案例 03 检出精度 | `cases/03_power_pin_floating` 仅触发 `SCH-PWR-001`，退出码为 `1` | `tests/test_cases_and_cli.py` |
| 案例 04 零误报率 | `cases/04_clean_reference_board` 在 `--fail-on warning` 下发现 `0` 条错误与 `0` 条警告，退出码为 `0` | `tests/test_cases_and_cli.py` |

## 3. 本地 `lceda-pro` CLI 集成指标

| 指标项 | 目标要求 | 说明 |
| --- | --- | --- |
| 官方格式校验通过率 | `cases/` 下全部 8 份 `.esch2` / `.epcb2` 通过 `lceda-pro format validate`（`ok == true`, `error == 0`） | `EPRJ3_RUN_LCEDA_TESTS=1` 下由 `unittest` 自动执行 |
| 离线安全降级 | 当桌面客户端未连接（`doctor.connected == false`）时，Linter 与 `--lceda-validate` 均不阻塞且正常退出 | 实测 `lceda-pro 4.1.128.eafc08c8` |

## 4. 工程质量与性能指标

| 指标项 | 目标要求 | 备注 |
| --- | --- | --- |
| 单案例运行耗时 | `< 2.0 s / case`（不含外部 `lceda-pro` 子进程） | `tests/test_cases_and_cli.py` 内置计时断言 |
| 外部依赖数量 | `0` 第三方运行时依赖（仅 Python `>= 3.10` 标准库） | `pyproject.toml` `dependencies = []` |
| 自动化测试通过率 | `unittest` 全部用例 `100%` 通过（0 fail, 0 error） | `python -m unittest discover -s tests -v` |

---

## 已知规则启发式边界（透明声明）

- **`SCH-CC-001`**：当工程包含独立 `.esch2` 而缺少外部符号库 `.esym` 时，通过原理图元件 `Value` + 导线/网络标签与 PCB `PAD.netName` 联合建立电阻与 CC1/CC2 网络映射；若工程既无原理图 `PIN`/靠近电阻的导线端点也无 PCB 焊盘网络，则仅检查显式命名的 CC 网络存在性。
- **`PCB-SILK-001`**：丝印文本外接矩形按 `0.62 * fontSize * len(text)` × `0.90 * fontSize` 保守估算，实际字形轮廓可能随特定 TTF/矢量字体略有差异。
