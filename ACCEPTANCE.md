# 量化验收标准 (Acceptance Criteria)

以下为验收目标。涉及写入的检查均在临时工程副本上执行，历史兼容性测试结果另见 [MCP_COMPATIBILITY.md](MCP_COMPATIBILITY.md)。

---

## 1. 解析器指标

| 指标项 | 目标要求 | 实测验证方式 |
| --- | --- | --- |
| 流格式解析正确率 | `cases/` 下 6 个工程共 12 份 `.esch2`/`.epcb2` 解析 `parse_issues == 0` | `tests/test_parser.py` & `tests/test_cases_and_cli.py` |
| 最终一致性语义 | 同 `(type, id)` 高 `ticket` 覆盖低 `ticket`；同 `ticket` 最小 `client` 胜出；`||""` 与 `DELETE_DOC` 正确删除 | `tests/test_parser.py` |
| 坐标与单位归一化 | 原理图 `yAxisDirection="up"` 正确翻转 Y；原理图 `0.01 inch -> 0.254 mm`，PCB `1 mil -> 0.0254 mm` | `tests/test_parser.py` |
| 索引与目录兼容 | 支持传入工程文件夹路径或 `.eprj3` 文件路径加载 | `tests/test_parser.py` |

## 2. 审图规则与案例指标

| 指标项 | 目标要求 | 对应案例 / 测试 |
| --- | --- | --- |
| 内置规则数量 | `>= 4` 条可独立启用/禁用的规则 | `SCH-CC-001`, `SCH-PWR-001`, `PCB-SILK-001`, `PCB-TRACE-001` |
| 规则正反例覆盖 | 每条规则至少 `1` 个正例（通过）与 `1` 个反例（检出） | `tests/test_rules.py` & 案例 01–06 |
| 案例 01 检出精度 | `cases/01_typec_wrong_cc_resistance` 仅触发 `SCH-CC-001`，退出码为 `1` | `tests/test_cases_and_cli.py` |
| 案例 02 检出精度 | `cases/02_pcb_silk_and_width_violations` 触发 `PCB-SILK-001` 与 `PCB-TRACE-001`，退出码为 `1` | `tests/test_cases_and_cli.py` |
| 案例 03 检出精度 | `cases/03_power_pin_floating` 仅触发 `SCH-PWR-001`，退出码为 `1` | `tests/test_cases_and_cli.py` |
| 案例 04 零误报率 | `cases/04_clean_reference_board` 在 `--fail-on warning` 下发现 `0` 条错误与 `0` 条警告，退出码为 `0` | `tests/test_cases_and_cli.py` |
| 案例 05 与 06 | Type-C + NE555 规则验证示例工程中，05 无错误或警告，06 命中 CC、丝印和线宽三类问题 | 对比两份 JSON 报告与预期规则 ID |

## 3. 本地 `lceda-pro` CLI 集成指标

| 指标项 | 目标要求 | 说明 |
| --- | --- | --- |
| 官方格式校验通过率 | `cases/` 下全部 12 份 `.esch2` / `.epcb2` 通过 `lceda-pro format validate`（`ok == true`, `error == 0`） | `EPRJ3_RUN_LCEDA_TESTS=1` 下由 `unittest` 自动执行 |
| 离线安全降级 | 当桌面客户端未连接（`doctor.connected == false`）时，Linter 与 `--lceda-validate` 均不阻塞且正常退出 | 实测 `lceda-pro 4.1.128.eafc08c8` |

## 4. 工程质量与性能指标

| 指标项 | 目标要求 | 备注 |
| --- | --- | --- |
| 单案例运行耗时 | `< 2.0 s / case`（不含外部 `lceda-pro` 子进程） | `tests/test_cases_and_cli.py` 内置计时断言 |
| 外部依赖数量 | `0` 第三方运行时依赖（仅 Python `>= 3.10` 标准库） | `pyproject.toml` `dependencies = []` |
| 自动化测试通过率 | `unittest` 全部用例 `100%` 通过（0 fail, 0 error） | `python -m unittest discover -s tests -v` |

---

## 5. 修复、交互和异常输入

| 验收项 | 操作与通过条件 |
| --- | --- |
| 解析完整度 | 对照索引、源文档和图元清单，逐工程确认原理图、PCB、关键器件、网络与焊盘均被解析。缺页、损坏或无法识别的关键数据应有诊断，不能仅凭零违规判定通过。 |
| 修复不引入新违规 | 用同一配置复检，对比规则、位置与违规对象，目标问题消失且无新增违规。加宽导致间距冲突等情况应拒绝应用。 |
| 失败回滚 | 在多文件写入中注入异常，核对每个文件与修复前逐字节相同，且无可误用的成功备份。 |
| 字节级 undo | 对含 BOM、CRLF 或无末尾换行的文件执行修复和撤销，对比原始字节及 SHA-256。 |
| Web 写入 | 空体、坏 JSON、非对象、缺失或非法 target 均返回 HTTP 400 JSON，工程与备份零变化。操作中禁用按钮，失败后提示并恢复。 |
| 预览同步 | 修复和撤销成功后分别重新请求 SCH、PCB 预览，过期响应不能覆盖新结果。打开失败清理临时目录，连续空白图不能写入缓存。 |
| MCP 异常输入 | 非对象返回 -32600，非法参数返回 -32602，无 id 通知静默。随后带 id 的 ping 正常应答。 |
| 数值与外部 CLI | 线宽、间距须为有限正数。超时后仍能解析 JSON 报告。网表或 BOM 缺失、未落盘均返回 ok=false。 |

## 已知规则启发式边界（透明声明）

- **`SCH-CC-001`** 使用启发式判断，结合器件属性、导线与网络标签、PCB 焊盘网络推断 CC 支路。附近端点或同名网络不能单独证明独立接地。缺少可靠接地拓扑或阻值时标注“证据不足”，交由人工核对，不据此修改阻值。
- **`PCB-SILK-001`**：丝印文本外接矩形按 `0.62 * fontSize * len(text)` × `0.90 * fontSize` 保守估算，实际字形轮廓可能随特定 TTF/矢量字体略有差异。
