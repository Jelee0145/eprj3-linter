# eprj3-linter MCP 三模型、单客户端（Claude Code）兼容性验证

记录范围限于下述历史版本与单一客户端，其他 MCP 客户端仍需单独验证。

- 实测日期：2026-12-22
- 实测对象：`eprj3-linter mcp`（stdio JSON-RPC 2.0，工具 `list_rules`、`lint`、`fix`、`undo`）
- 测试案例：案例 05 `05_typec_555_breathing_led_clean`、案例 06 `06_typec_555_breathing_led_defective`
- 客户端：Claude Code CLI `2.1.354`（Windows 11，Git Bash）
- 网关：本机 Claude Code 网关 `http://127.0.0.1:3425`（通过 `ANTHROPIC_BASE_URL` / `ANTHROPIC_AUTH_TOKEN` 注入，令牌不写入仓库、不记录在本文档）
- 实测结论：**DeepSeek、GPT、Gemini 三家模型均成功连接 `eprj3-linter` MCP Server，并完成全部 7 次工具调用；案例 05/06 返回一致，`fix` 与 `undo` 均成功复检。**

> 文中所有数字均取自 Claude Code `--output-format stream-json` 捕获到的 **MCP `tool_result` 原始载荷**，不是模型自述；原始 JSONL 与解析结果保存在测试临时目录 `<tmp>/eprj3-mcp-compat/`（见第 6 节）。

## 1. 被测试模型

取自本机 Claude Code 网关配置（`~/.claude/settings.json`）：

| 厂商标识 | 请求使用的模型 ID（`--model`） | `stream-json` 中的模型标识 | `modelUsage` 键 / canonicalModel | 结果 | 轮数 | 耗时 |
| --- | --- | --- | --- | --- | --- | --- |
| DeepSeek | `auto/deepseek-v4.1-flash` | `group/auto-deepseek-v4-1-flash` | `auto/deepseek-v4.1-flash` | success | 9 | 9,300 ms |
| GPT | `codex/gpt-6.3-astra` | `codex/gpt-6.3-astra` | `codex/gpt-6.3-astra` | success | 10 | 50,028 ms |
| Gemini | `agy-cli/gemini-helium[1m]` | `agy-cli/gemini-helium` | `agy-cli/gemini-helium[1m]`（canonical `agy-cli/gemini-helium`） | success | 9 | 41,795 ms |

- 三家均为本机网关配置的一线默认模型（DeepSeek 对应 `auto/deepseek-v4.1-flash`，GPT 对应 Fable 默认 `codex/gpt-6.3-astra`，Gemini 对应 Sonnet 默认 `agy-cli/gemini-helium[1m]`）。
- 三次运行均为 `subtype=success`、`is_error=false`、`stop_reason=end_turn`，**未触发 fallback 模型**。
- 注：CLI stderr 对三家网关别名均打印了一行 `[claude-code:unrecognized_model]` 诊断（Claude Code 不识别网关自定义别名），但请求均由网关正常路由并返回完整结果，`modelUsage` 记录了请求的模型键；这属于客户端别名提示，不影响 MCP 调用。

## 2. 运行命令与 MCP 配置（已脱敏）

### 2.1 MCP 配置（临时文件，不提交）

```json
{
  "mcpServers": {
    "eprj3-linter": {
      "type": "stdio",
      "command": "<repo>/.venv/Scripts/python.exe",
      "args": ["-m", "eprj3_linter", "mcp"],
      "env": {
        "PYTHONPATH": "<repo>/src",
        "PYTHONIOENCODING": "utf-8"
      }
    }
  }
}
```

- 将 `<repo>` 替换为仓库根目录的绝对路径，`<tmp>` 表示系统临时目录，`<TMP>` 表示本次测试的工作目录。
- 未在 JSON 中写入任何 API Key、Token 或网关密钥；MCP Server 本身不需要鉴权。
- 关键点：使用 `--strict-mcp-config --mcp-config <file>` 仅加载本次的 `eprj3-linter` stdio MCP，不加载宿主已配置的其他 MCP（如 `magpie`、`openmotion`）。

### 2.2 运行命令（每家模型执行一次）

```bash
# 网关环境变量已由本机 shell 提供，切勿把 ANTHROPIC_AUTH_TOKEN 写进仓库或日志
# ANTHROPIC_BASE_URL=http://127.0.0.1:3425
# ANTHROPIC_AUTH_TOKEN=<REDACTED>

claude -p "<prompt>" \
  --output-format stream-json --verbose \
  --model "<MODEL_ID>" \
  --strict-mcp-config --mcp-config "<TMP>/mcp-config.json" \
  --disable-slash-commands \
  --allowedTools "mcp__eprj3-linter__list_rules,mcp__eprj3-linter__lint,mcp__eprj3-linter__fix,mcp__eprj3-linter__undo" \
  --disallowedTools "Bash,Read,Write,Edit,Glob,Grep,WebFetch,WebSearch"
```

- `<MODEL_ID>` 分别为 `auto/deepseek-v4.1-flash`、`codex/gpt-6.3-astra`、`agy-cli/gemini-helium[1m]`。
- 调用前取消嵌套会话环境变量 `CLAUDECODE`，避免 Claude Code 子进程识别为嵌套会话。
- 提示词固定为同一段测试序列（只替换案例副本路径）：依次调用 `list_rules` → `lint(CASE05)` → `lint(CASE06)` → `fix(CASE06, target="all")` → `lint(CASE06)` → `undo(CASE06)` → `lint(CASE06)`，并要求仅使用 `eprj3-linter` MCP 工具、禁止文件读写工具。

## 3. 防污染与隔离措施

1. 测试前把案例 05、06 整目录复制到每家模型独立的临时目录：
   - `<tmp>/eprj3-mcp-compat/run-deepseek/`
   - `.../run-gpt/`
   - `.../run-gemini/`
2. 提示词与 MCP 调用只指向副本绝对路径，禁止访问仓库原始 `cases/`。
3. 测试前后对原始案例目录全部 12 个文件（Git 跟踪 8 个，另有 4 个未入 Git 的预览缓存）计算 SHA-256，`diff` 结果为空：**仓库原始案例 05/06 文件零改动**。
4. 每家模型 `undo` 后再对副本与原始案例逐文件比对 SHA-256：三份副本均与原始文件一致，`.eprj3_linter_backups/` 为空（备份快照已被 `undo` 删除）。
5. 直接运行仓库基线复核：`case 05` exit 0、`summary errors=0 warnings=0`；`case 06` exit 1、`errors=3 warnings=1`、规则行号与模型 MCP 返回一致；当时的测试基线为默认 26 通过 / 2 跳过，开启集成测试 28/28（`EPRJ3_RUN_LCEDA_TESTS=1`）。后续新增回归用例不计入该历史基线。

## 4. 实测结果

### 4.1 三家模型共同结果（原始 `tool_result` 载荷一致）

| 阶段 | 工具调用 | 结果 |
| --- | --- | --- |
| 规则清单 | `list_rules` | 4 条规则：`SCH-CC-001`（error，自动修复 true）、`SCH-PWR-001`（error，自动修复 false）、`PCB-SILK-001`（warning，自动修复 true）、`PCB-TRACE-001`（error，自动修复 true） |
| 案例 05 初检 | `lint(project_path=<CASE05>)` | `total=0, errors=0, warnings=0, info=0, parse_issues=0`；`rules_executed=[SCH-CC-001, SCH-PWR-001, PCB-SILK-001, PCB-TRACE-001]`；`can_undo=false` |
| 案例 06 初检 | `lint(project_path=<CASE06>)` | `total=4, errors=3, warnings=1, info=0, parse_issues=0`；`can_undo=false`；4 条 findings 见 4.2 |
| 一键修复 | `fix(project_path=<CASE06>, target="all")` | `applied=4`；生成备份文件 `backup_0001_<ts>.json`（位于副本 `.eprj3_linter_backups/`）；修复后内嵌报告 `total=0, errors=0, warnings=0, info=0, parse_issues=0`；`can_undo=true` |
| 修复后复检 | `lint(project_path=<CASE06>)` | `total=0, errors=0, warnings=0, info=0, parse_issues=0`；`can_undo=true` |
| 撤销修复 | `undo(project_path=<CASE06>)` | `restored=2`（恢复 2 个被修改文件：`pcb/Board1.epcb2`、`sch/Main/Sheet1.esch2`）；内嵌报告 `total=4, errors=3, warnings=1, info=0, parse_issues=0`；`can_undo=false` |
| 撤销后复检 | `lint(project_path=<CASE06>)` | `total=4, errors=3, warnings=1, info=0, parse_issues=0`；`can_undo=false`，与初检完全一致 |

案例 06 修复内容（`fix` 命中 4 项可自动修复项）：`Board1.epcb2:36/:37` Top:VBUS 线宽 4→6 mil、`Sheet1.esch2:10`（ATTR，定位行 8）R2 仅修改 `Value` 属性（`10k`→`5.1k`），其他属性保持原样、`Board1.epcb2:28` 丝印 D1 的 `y` 950→899.5 mil。

### 4.2 案例 06 初检 findings（修复前 / 撤销后）

| # | rule_id | severity | file:line | location | fixable | fix_plan |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | `PCB-TRACE-001` | error | `pcb/Board1.epcb2:36` | `Top:VBUS` | true | 有 |
| 2 | `PCB-TRACE-001` | error | `pcb/Board1.epcb2:37` | `Top:VBUS` | true | 有 |
| 3 | `SCH-CC-001` | error | `sch/Main/Sheet1.esch2:8` | `J1.CC2` | true | 有（修复目标为 line 10 ATTR） |
| 4 | `PCB-SILK-001` | warning | `pcb/Board1.epcb2:28` | `TopSilk:D1 -> D1.1` | true | 有 |

### 4.3 逐模型调用序列与状态

| 模型 | MCP 工具调用序列 | 额外工具 | MCP 连接状态 | 结果 |
| --- | --- | --- | --- | --- |
| DeepSeek (`auto/deepseek-v4.1-flash`) | `list_rules` → `lint` → `lint` → `fix` → `lint` → `undo` → `lint` | `ToolSearch`（发现 MCP 工具） | `connected` | 全部成功，返回与 4.1 一致 |
| GPT (`codex/gpt-6.3-astra`) | `list_rules` → `lint` → `lint` → `fix` → `lint` → `undo` → `lint` | `ToolSearch` ×2 | `connected` | 全部成功，返回与 4.1 一致 |
| Gemini (`agy-cli/gemini-helium[1m]`) | `list_rules` → `lint` → `lint` → `fix` → `lint` → `undo` → `lint` | `ToolSearch` | `connected` | 全部成功，返回与 4.1 一致 |

补充观察：Gemini 最终自然语言汇总 JSON 把第 3 条 finding 的 `line_no` 写成了 `10`（ATTR 修复行），而 MCP `tool_result` 实际返回 `line_no=8`；本文件所有结论均以原始 `tool_result` 为准。三家模型均未出现 MCP 超时、工具名不识别、参数校验失败或权限拒绝。

## 5. 复现步骤

```bash
# 1) 复制案例到临时目录（每家模型独立副本，避免污染原始文件）
TMP="$(mktemp -d)"
MODEL_ID_SAFE=deepseek  # 另两轮分别替换为 gpt、gemini
mkdir -p "$TMP/run-${MODEL_ID_SAFE}" && cp -r cases/05_* cases/06_* "$TMP/run-${MODEL_ID_SAFE}/"

# 2) 写入第 2.1 节的 mcp-config.json（仅替换 <repo> 为仓库绝对路径）

# 3) 用第 2.2 节命令运行，并保存 stream-json
#    解析 MCP tool_use / tool_result，核对 list_rules / lint / fix / undo 原始载荷

# 4) 清理临时副本（测试完成后执行）
rm -rf "$TMP/run-${MODEL_ID_SAFE}"
```

## 6. 原始证据位置（本机临时目录，不随仓库提交）

- 配置：`<tmp>/eprj3-mcp-compat/mcp-config.json`（无密钥）
- 原始输出：`<tmp>/eprj3-mcp-compat/evidence/{deepseek,gpt,gemini}/stream.jsonl`、`stderr.txt`
- 解析结果：`<tmp>/eprj3-mcp-compat/evidence/{deepseek,gpt,gemini}/parsed.json`
- 测试用案例副本 `run-{deepseek,gpt,gemini}/` 已在验证与 `undo` 后清理
- 原始案例哈希：`<tmp>/eprj3-mcp-compat/case-originals-{before,after}.sha256`（前后一致）
- 基线 CLI 输出：`<tmp>/eprj3-mcp-compat/baseline-05_*.json`、`baseline-06_*.json`

## 7. 兼容性结论

- 三家模型通过同一份 Claude Code 网关配置、同一份 stdio MCP 配置均能完成 `list_rules`、`lint`、`fix`、`undo` 全流程。
- 对案例 05（干净工程）均返回 0 error / 0 warning；对案例 06（缺陷工程）均返回 3 error / 1 warning，规则 ID 与行号一致。
- `fix(target="all")` 均成功应用 4 项修复并将错误/警告归零，`undo` 均成功恢复 2 个文件并回到 3 error / 1 warning；原始案例文件未被修改。
