# eprj3-linter

面向 **嘉立创 EDA 专业版 (JLCEDA Pro / EasyEDA Pro)** `.eprj3` 工程的规则驱动审图（Linter）工具（Python 实现）。

#嘉立创EDA AI生态热身赛

---

## 核心特性

1. **原生解析 `.eprj3` 工程文件夹**
   - 读取工程根目录 `<ProjectName>.eprj3` JSON 索引，并扫描 `sch/**/*.esch2`（含 `.esym`）与 `pcb/**/*.epcb2`。
   - 原生解析 V3 逐行日志流中的常用图元，复杂实例的解析仍在持续完善（`{"type":...,"ticket":...,"id":...}||{...}|`）：
     - `DOCHEAD` 文档头提取
     - **最终一致性归并**：同 `(type, id)` 取最高 `ticket`；`ticket` 相同时取最小 `client`
     - **删除语义**：正确跳过 `||""` 删除记录与 `DELETE_DOC` 文档删除标记
     - **坐标系与单位归一化**：依据 `TYAxisDirection` 规范处理原理图 `yAxisDirection: "up"` Y 轴翻转；原理图 `0.01 inch -> 0.254 mm`、PCB `mil -> 0.0254 mm`
2. **可扩展的规则驱动审图引擎**
   - `SCH-CC-001`：**Type-C CC 引脚 5.1k 下拉检查**（校验 CC1/CC2 是否分别接入 5.1kΩ ±10% 独立接地电阻，防止漏接、阻值错误或 CC1/CC2 短接共用）
   - `SCH-PWR-001`：**电源引脚悬空检查**（检查原理图 `Power` 类型或电源命名的 `PIN` 是否未连导线/网络标签且未标记 `NO_CONNECT`；辅助检查已布网 PCB 中带电源命名的空网络焊盘）
   - `PCB-SILK-001`：**丝印压焊盘检查**（检查 `TopSilk` / `BottomSilk` 文本 `STRING`、可见 `ATTR` 位号及丝印线段与同面/通孔焊盘的几何重叠）
   - `PCB-TRACE-001`：**线宽与安全间距检查**（检查铜层最小线宽默认 `6 mil` 及同层异网络走线/焊盘/过孔最小边缘间距默认 `6 mil`）
3. **结合本地 `lceda-pro` CLI 做辅助校验**
   - 通过 `LCEDA_PRO_BIN`、`PATH` 或常见安装目录探测客户端。
   - 支持 `--lceda-validate` 调用 `lceda-pro format validate --file ...` 对 `.esch2` / `.epcb2` 进行官方 Schema 与跨图元引用辅助校验。
   - 支持 `doctor` 和 `mode query`。网表/BOM 接口仅探测数据是否可用，尚未实现文件导出。

---

## 目录结构

```text
eprj3-linter/
├── src/
│   └── eprj3_linter/
│       ├── __init__.py
│       ├── __main__.py
│       ├── autofix.py            # 修复方案、备份与撤销
│       ├── server.py             # 本地 Web 工作台及 HTTP API
│       ├── preview.py            # 预览导出与缓存
│       ├── mcp_server.py         # stdio JSON-RPC 工具
│       ├── cli.py                # 命令行入口
│       ├── lceda_cli.py          # lceda-pro CLI 辅助校验与网表/BOM 探测
│       ├── models.py             # 工程、图元与审图报告数据模型
│       ├── parser.py             # .eprj3 索引与 .esch2/.epcb2 流解析器
│       └── rules/
│           ├── __init__.py
│           ├── base.py           # 规则基类与几何/阻值计算工具
│           ├── engine.py         # 规则执行引擎
│           ├── pcb_silk_pad.py   # PCB-SILK-001 丝印压焊盘
│           ├── pcb_trace_clearance.py  # PCB-TRACE-001 线宽与安全间距
│           ├── sch_power_pin.py  # SCH-PWR-001 电源引脚悬空
│           └── sch_typec_cc.py   # SCH-CC-001 Type-C CC 5.1k 下拉
├── rules/
│   └── rules_catalog.md          # 规则目录与判定标准说明
├── cases/
│   ├── 01_typec_wrong_cc_resistance/         # 反例：Type-C CC2 下拉电阻阻值错误 (10k)
│   ├── 02_pcb_silk_and_width_violations/     # 反例：丝印压焊盘 + 4mil 细线 + 3mil 间距不足
│   ├── 03_power_pin_floating/                # 反例：LDO VIN 电源引脚/焊盘悬空
│   ├── 04_clean_reference_board/             # 正例：当前规则下通过的参考工程（0 错误 0 警告）
│   ├── 05_typec_555_breathing_led_clean/     # 正例：Type-C + NE555 规则验证示例工程（0 错误 0 警告）
│   └── 06_typec_555_breathing_led_defective/ # 反例：Type-C + NE555 规则验证示例工程（3 类典型缺陷）
├── tests/
│   ├── test_autofix_and_server.py
│   ├── test_parser.py
│   ├── test_rules.py
│   └── test_cases_and_cli.py
├── ACCEPTANCE.md                 # 量化验收标准
├── MCP_COMPATIBILITY.md         # Claude Code 三模型验证记录
├── README.md
├── pyproject.toml
└── uv.lock
```

---

## 快速开始

### 环境要求

- Python `>= 3.10`（纯标准库实现，无需额外第三方依赖）
- 可选：本地安装嘉立创 EDA 专业版 `v4.1.70+`（已验证版本 `4.1.128.eafc08c8`）

### 安装或直接运行

```bash
# 方式一：本地可编辑安装（推荐）
pip install -e .
eprj3-linter cases/01_typec_wrong_cc_resistance

# 方式二：免安装直接运行
PYTHONPATH=src python -m eprj3_linter cases/01_typec_wrong_cc_resistance
```

### Windows PowerShell + uv

在仓库根目录运行。以下示例将反例复制到独立临时目录，便于预览、修复与撤销。

```powershell
uv run eprj3-linter --list-rules
uv run eprj3-linter .\cases\05_typec_555_breathing_led_clean --json
uv run --with pytest pytest tests/test_cases_and_cli.py -q
$demo = Join-Path $env:TEMP ([guid]::NewGuid().ToString())
New-Item -ItemType Directory -Path $demo | Out-Null
Copy-Item -Recurse .\cases\06_typec_555_breathing_led_defective $demo
uv run eprj3-linter serve (Join-Path $demo '06_typec_555_breathing_led_defective')
```

### 测试案例与预期结果

仓库内置 6 个可独立运行的 `.eprj3` 测试案例（覆盖正例与反例）：

| 案例目录 | 类型 | 预期结果 | 退出码 |
| --- | --- | --- | --- |
| `cases/01_typec_wrong_cc_resistance` | 反例 | 仅触发 `SCH-CC-001`（CC2 下拉电阻 10k 错误） | `1` |
| `cases/02_pcb_silk_and_width_violations` | 反例 | 触发 `PCB-SILK-001` 与 `PCB-TRACE-001`（丝印压焊盘、线宽/间距不足） | `1` |
| `cases/03_power_pin_floating` | 反例 | 仅触发 `SCH-PWR-001`（LDO VIN 电源引脚/焊盘悬空） | `1` |
| `cases/04_clean_reference_board` | 正例 | `--fail-on warning` 下 `0` 错误 `0` 警告 | `0` |
| `cases/05_typec_555_breathing_led_clean` | 正例 | `0` 错误 `0` 警告 | `0` |
| `cases/06_typec_555_breathing_led_defective` | 反例 | `3` 错误 `1` 警告（`SCH-CC-001`、`PCB-TRACE-001` ×2、`PCB-SILK-001`） | `1` |

### 常用命令示例

```bash
# 列出内置规则
PYTHONPATH=src python -m eprj3_linter --list-rules

# 对案例执行审图 + 调用本地 lceda-pro format validate 联合校验
PYTHONPATH=src python -m eprj3_linter cases/02_pcb_silk_and_width_violations --lceda-validate

# 输出 JSON 报告并用自定义制程阈值（如 8 mil 线宽/间距）
PYTHONPATH=src python -m eprj3_linter cases/04_clean_reference_board --min-width-mil 8 --min-clearance-mil 8 --json

# 启动 PR Review 风格本地 Web UI（支持 差异预览、确认应用与撤销）
PYTHONPATH=src python -m eprj3_linter serve "<工程副本路径>"

# 启动 stdio 模式 MCP Server（供 Claude Code / Cursor / Alma 等 AI 客户端接入）
PYTHONPATH=src python -m eprj3_linter mcp
```

### PR Review 审图工作台 & 自动修复引擎

- **`eprj3-linter serve <project> [--port 8765] [--no-browser]`**：零前端构建启动本地 HTTP 服务，以类 PR Review 界面展示每条 Issue 的定位行号、修复前后行级 Diff，并提供：
  - **生成方案 → 差异预览 → 确认应用 → 复检**。可生成的方案包括加宽走线、移动丝印和修正已有 CC 接地电阻的 `Value`。先核对每条 Diff，再点击单条或全部修复按钮确认写入。修复和撤销后工作台自动刷新报告及预览。
  - **自动备份与一键撤销**：每次修复前自动保存快照至 `.eprj3_linter_backups/`，支持界面与 MCP 一键回滚。
  - **人工建议项隔离**：如 `SCH-PWR-001`（电源引脚悬空）或异网络布线间距冲突等需人工飞线/重布线的问题，仅提供修复建议，不提供自动修改。

### MCP Server（stdio 模式）

`eprj3-linter mcp` 基于同一套规则与修复引擎提供标准 JSON-RPC 2.0 工具：
- `list_rules`：列出内置规则及是否支持自动修复
- `lint`：对指定 `.eprj3` 工程执行审图并返回结构化报告与修复 Diff
- `fix`：核对 `lint` 差异后显式传入 `target`（从 0 开始的整数索引或 `"all"`），应用方案并复检。`fix` 使用默认阈值，索引以默认配置报告为准
- `undo`：撤销最近一次修复备份

多模型 MCP 兼容性实测（Claude Code + DeepSeek / GPT / Gemini）：见 [MCP_COMPATIBILITY.md](MCP_COMPATIBILITY.md)。

### 运行测试

```bash
# 运行全部单元测试与案例回归测试
PYTHONPATH=src python -m unittest discover -s tests -v

# 开启 lceda-pro 官方 format validate 集成校验测试
EPRJ3_RUN_LCEDA_TESTS=1 PYTHONPATH=src python -m unittest discover -s tests -v
```

---

## 已知边界与演进方向

1. **原理图网络连通性**依赖可用的引脚、导线、网络标签与 PCB 焊盘数据。CC 支路采用启发式判断，证据不足时需要人工核对。复杂符号实例可能存在解析缺口。案例 05/06 仅用于规则验证，零违规不能证明电路功能或可制造性。
2. **丝印文本框估算**：`.epcb2` 不直接存储文字矢量包围盒，`PCB-SILK-001` 按字体高度与字符数做保守矩形估算，并在 `ACCEPTANCE.md` 中说明误差边界。
3. **网表/BOM 导出状态**。`export_netlist_with_cli()` 仅探测客户端能否提供数据。即使两个对象都存在，当前也不会写出文件，返回 `ok=False` 并说明原因。离线格式校验与预览图导出独立运行。
