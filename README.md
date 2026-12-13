# eprj3-linter

面向 **嘉立创 EDA 专业版 (JLCEDA Pro / EasyEDA Pro)** `.eprj3` 工程的规则驱动审图（Linter）工具（嘉立创 EDA AI 生态热身赛 Python 实现）。

---

## 核心特性

1. **原生解析 `.eprj3` 工程文件夹**
   - 读取工程根目录 `<ProjectName>.eprj3` JSON 索引，并扫描 `sch/**/*.esch2`（含 `.esym`）与 `pcb/**/*.epcb2`。
   - 完整实现 V3 逐行日志流格式解析（`{"type":...,"ticket":...,"id":...}||{...}|`）：
     - `DOCHEAD` 文档头提取
     - **最终一致性归并**：同 `(type, id)` 取最高 `ticket`；`ticket` 相同时取最小 `client`
     - **删除语义**：正确跳过 `||""` 删除记录与 `DELETE_DOC` 文档删除标记
     - **坐标系与单位归一化**：依据 `TYAxisDirection` 规范处理原理图 `yAxisDirection: "up"` Y 轴翻转；原理图 `0.01 inch -> 0.254 mm`、PCB `mil -> 0.0254 mm`
2. **可扩展的规则驱动审图引擎**
   - `SCH-CC-001`：**Type-C CC 引脚 5.1k 下拉检查**（校验 CC1/CC2 是否分别接入 5.1kΩ ±10% 独立接地电阻，防止漏接、阻值错误或 CC1/CC2 短接共用）
   - `SCH-PWR-001`：**电源引脚悬空检查**（检查原理图 `Power` 类型或电源命名的 `PIN` 是否未连导线/网络标签且未标记 `NO_CONNECT`；辅助检查已布网 PCB 中带电源命名的空网络焊盘）
   - `PCB-SILK-001`：**丝印压焊盘检查**（检查 `TopSilk` / `BottomSilk` 文本 `STRING`、可见 `ATTR` 位号及丝印线段与同面/通孔焊盘的几何重叠）
   - `PCB-TRACE-001`：**线宽与安全间距检查**（检查铜层最小线宽默认 `6 mil` 及同层异网络走线/焊盘/过孔最小边缘间距默认 `6 mil`）
3. **结合本地 `lceda-pro` CLI 做辅助校验与导出**
   - 自动探测本地安装的 `D:\LCEDA-Pro\lceda-pro.exe`（或 `LCEDA_PRO_BIN` / `PATH`）。
   - 支持 `--lceda-validate` 调用 `lceda-pro format validate --file ...` 对 `.esch2` / `.epcb2` 进行官方 Schema 与跨图元引用辅助校验。
   - 封装 `doctor`、`mode query` 及 `open --headless` + `invoke` 网表/BOM 导出接口（当未开启编辑器会话时自动安全降级）。

---

## 目录结构

```text
eprj3-linter/
├── src/
│   └── eprj3_linter/
│       ├── __init__.py
│       ├── __main__.py
│       ├── cli.py                # 命令行入口
│       ├── lceda_cli.py          # lceda-pro CLI 辅助校验与导出封装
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
│   ├── 01_typec_wrong_cc_resistance/      # 反例：Type-C CC2 下拉电阻阻值错误 (10k)
│   ├── 02_pcb_silk_and_width_violations/  # 反例：丝印压焊盘 + 4mil 细线 + 3mil 间距不足
│   ├── 03_power_pin_floating/             # 反例：LDO VIN 电源引脚/焊盘悬空
│   └── 04_clean_reference_board/          # 正例：符合规范的参考工程（0 错误 0 警告）
├── tests/
│   ├── test_parser.py
│   ├── test_rules.py
│   └── test_cases_and_cli.py
├── ACCEPTANCE.md                 # 量化验收标准
└── pyproject.toml
```

---

## 快速开始

### 环境要求

- Python `>= 3.10`（纯标准库实现，无需额外第三方依赖）
- 可选：本地安装嘉立创 EDA 专业版 `v4.1.70+`（本机已验证 `D:\LCEDA-Pro\lceda-pro.exe` `4.1.128.eafc08c8`）

### 安装或直接运行

```bash
# 方式一：本地可编辑安装（推荐）
pip install -e .
eprj3-linter cases/01_typec_wrong_cc_resistance

# 方式二：免安装直接运行
PYTHONPATH=src python -m eprj3_linter cases/01_typec_wrong_cc_resistance
```

### 常用命令示例

```bash
# 列出内置规则
PYTHONPATH=src python -m eprj3_linter --list-rules

# 对案例执行审图 + 调用本地 lceda-pro format validate 联合校验
PYTHONPATH=src python -m eprj3_linter cases/02_pcb_silk_and_width_violations --lceda-validate

# 输出 JSON 报告并用自定义制程阈值（如 8 mil 线宽/间距）
PYTHONPATH=src python -m eprj3_linter cases/04_clean_reference_board --min-width-mil 8 --min-clearance-mil 8 --json
```

### 运行测试

```bash
# 运行全部单元测试与案例回归测试
PYTHONPATH=src python -m unittest discover -s tests -v

# 开启 lceda-pro 官方 format validate 集成校验测试
EPRJ3_RUN_LCEDA_TESTS=1 PYTHONPATH=src python -m unittest discover -s tests -v
```

---

## 已知边界与演进方向

1. **原理图网络连通性（`SCH_PAGE` 与外部 `SYMBOL`）**：在独立工程中，`PIN` 行通常存放于符号库文档而非 `.esch2` 图页内部；当前 `SCH-CC-001` 与 `SCH-PWR-001` 融合了原理图导线/网络标签/器件属性与 PCB 焊盘网络（`PAD.netName`）进行联合判定，并保留了完整原始 `ATTR`/`PIN` 结构以便后续接入符号库解析或通过 `lceda-pro invoke` 读取编辑器运行时网表。
2. **丝印文本框估算**：`.epcb2` 不直接存储文字矢量包围盒，`PCB-SILK-001` 按字体高度与字符数做保守矩形估算，并在 `ACCEPTANCE.md` 中说明误差边界。
3. **CLI 状态**：当前已完成 `lceda-pro format validate` 离线格式/Schema 集成校验；`export_netlist_with_cli()` 已按 `open --headless` + `invoke` + `session close --destroy` 封装，实际导出需在桌面客户端允许启动桥接会话的环境下运行。
