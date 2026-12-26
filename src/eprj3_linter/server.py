"""轻量级本地 HTTP 服务与 PR Review 风格单页 Web UI（零前端构建）。"""

from __future__ import annotations

import json
import threading
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from eprj3_linter.autofix import apply_fix_plans, compute_fix_plan, list_backups, undo_last_fix
from eprj3_linter.models import LintConfig
from eprj3_linter.parser import load_project
from eprj3_linter.preview import export_preview_image
from eprj3_linter.rules.engine import LinterEngine

_INDEX_HTML = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>eprj3-linter · PR Review 审图工作台</title>
  <style>
    :root {
      --bg: #0d1117;
      --panel: #161b22;
      --border: #30363d;
      --text: #e6edf3;
      --muted: #8b949e;
      --err: #f85149;
      --warn: #d29922;
      --ok: #3fb950;
      --accent: #58a6ff;
      --diff-del-bg: rgba(248, 81, 73, 0.15);
      --diff-add-bg: rgba(63, 185, 80, 0.15);
    }
    * { box-sizing: border-box; }
    body {
      margin: 0;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Helvetica, Arial, sans-serif;
      background: var(--bg);
      color: var(--text);
      line-height: 1.5;
    }
    header {
      border-bottom: 1px solid var(--border);
      background: var(--panel);
      padding: 16px 24px;
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: 12px;
    }
    .title-area h1 { margin: 0; font-size: 18px; font-weight: 600; }
    .title-area .sub { color: var(--muted); font-size: 12px; margin-top: 2px; }
    .actions { display: flex; gap: 10px; align-items: center; }
    button {
      cursor: pointer;
      border: 1px solid var(--border);
      background: #21262d;
      color: var(--text);
      padding: 6px 14px;
      border-radius: 6px;
      font-size: 13px;
      font-weight: 500;
    }
    button:hover:not(:disabled) { border-color: var(--accent); }
    button:disabled { opacity: 0.45; cursor: not-allowed; }
    button.primary { background: #238636; border-color: #2ea043; color: #fff; }
    button.primary:hover:not(:disabled) { background: #2ea043; }
    main { max-width: 1080px; margin: 20px auto; padding: 0 20px 40px; }
    .summary-bar {
      display: flex;
      flex-wrap: wrap;
      gap: 12px;
      margin-bottom: 18px;
      padding: 12px 16px;
      background: var(--panel);
      border: 1px solid var(--border);
      border-radius: 8px;
      font-size: 13px;
    }
    .pill {
      padding: 2px 10px;
      border-radius: 999px;
      font-weight: 600;
      font-size: 12px;
      border: 1px solid var(--border);
    }
    .pill.error { color: var(--err); border-color: rgba(248,81,73,0.4); }
    .pill.warning { color: var(--warn); border-color: rgba(210,153,34,0.4); }
    .pill.ok { color: var(--ok); border-color: rgba(63,185,80,0.4); }
    .card {
      background: var(--panel);
      border: 1px solid var(--border);
      border-radius: 8px;
      margin-bottom: 14px;
      overflow: hidden;
    }
    .card-head {
      padding: 12px 16px;
      border-bottom: 1px solid var(--border);
      display: flex;
      justify-content: space-between;
      align-items: center;
      gap: 12px;
      flex-wrap: wrap;
    }
    .card-head-left { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
    .rule-id { font-family: ui-monospace, monospace; font-size: 12px; color: var(--accent); }
    .file-loc { font-family: ui-monospace, monospace; font-size: 12px; color: var(--muted); }
    .card-body { padding: 12px 16px; font-size: 13px; }
    .card-body p { margin: 4px 0; }
    .suggestion { color: var(--muted); }
    .diff-box {
      margin-top: 10px;
      border: 1px solid var(--border);
      border-radius: 6px;
      font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
      font-size: 12px;
      overflow-x: auto;
      background: #0d1117;
    }
    .diff-line { padding: 3px 10px; white-space: pre; }
    .diff-hdr { color: var(--muted); background: #161b22; }
    .diff-del { background: var(--diff-del-bg); color: #ffa198; }
    .diff-add { background: var(--diff-add-bg); color: #7ee787; }
    .empty-state {
      text-align: center;
      padding: 48px 20px;
      background: var(--panel);
      border: 1px solid var(--border);
      border-radius: 8px;
    }
    .preview-panel {
      background: var(--panel);
      border: 1px solid var(--border);
      border-radius: 8px;
      margin-bottom: 18px;
      padding: 12px 16px;
    }
    .preview-head {
      display: flex;
      justify-content: space-between;
      align-items: center;
      margin-bottom: 10px;
    }
    .preview-head h2 { margin: 0; font-size: 14px; font-weight: 600; }
    .preview-grid {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(300px, 1fr));
      gap: 12px;
    }
    .preview-slot {
      border: 1px solid var(--border);
      border-radius: 6px;
      padding: 10px;
      background: #0d1117;
      min-height: 120px;
      display: flex;
      flex-direction: column;
      gap: 8px;
    }
    .preview-slot-title { font-size: 12px; color: var(--muted); font-weight: 600; }
    .preview-slot img { max-width: 100%; border-radius: 4px; background: #fff; }
    .preview-msg { font-size: 12px; color: var(--muted); }
    .toast {
      position: fixed;
      right: 20px;
      bottom: 20px;
      background: #21262d;
      border: 1px solid var(--accent);
      padding: 10px 16px;
      border-radius: 8px;
      font-size: 13px;
      display: none;
    }
  </style>
</head>
<body>
  <header>
    <div class="title-area">
      <h1 id="proj-title">eprj3-linter 审图工作台</h1>
      <div class="sub" id="proj-dir">加载中...</div>
    </div>
    <div class="actions">
      <button id="btn-refresh" onclick="loadReport()">重新校验</button>
      <button id="btn-undo" onclick="undoFix()" disabled>一键撤销</button>
      <button id="btn-fix-all" class="primary" onclick="applyFix('all')" disabled>全部一键修复</button>
    </div>
  </header>
  <main>
    <div class="summary-bar" id="summary-bar">正在加载审图结果...</div>
    <section id="preview-panel" class="preview-panel">
      <div class="preview-head">
        <h2>工程真实预览图 (lceda-pro)</h2>
        <button onclick="loadPreviews(true)">刷新预览</button>
      </div>
      <div class="preview-grid">
        <div class="preview-slot">
          <div class="preview-slot-title">原理图预览 (SCH)</div>
          <div id="preview-sch" class="preview-msg">按需加载中...</div>
        </div>
        <div class="preview-slot">
          <div class="preview-slot-title">PCB 预览 (PCB)</div>
          <div id="preview-pcb" class="preview-msg">按需加载中...</div>
        </div>
      </div>
    </section>
    <div id="issues-container"></div>
  </main>
  <div class="toast" id="toast"></div>
  <script>
    function showToast(msg) {
      const el = document.getElementById('toast');
      el.textContent = msg;
      el.style.display = 'block';
      clearTimeout(showToast.timer);
      showToast.timer = setTimeout(() => { el.style.display = 'none'; }, 3000);
    }

    function escapeHtml(str) {
      return String(str)
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;');
    }

    function renderDiff(diffText) {
      const lines = diffText.split('\n');
      return '<div class="diff-box">' + lines.map(line => {
        let cls = 'diff-hdr';
        if (line.startsWith('-') && !line.startsWith('---')) cls = 'diff-del';
        else if (line.startsWith('+') && !line.startsWith('+++')) cls = 'diff-add';
        return `<div class="diff-line ${cls}">${escapeHtml(line)}</div>`;
      }).join('') + '</div>';
    }

    let busy = false;
    async function requestReport(url, options, successMessage) {
      if (busy) return;
      busy = true;
      const buttons = document.querySelectorAll('.actions button, #issues-container button');
      const previous = Array.from(buttons, button => button.disabled);
      buttons.forEach(button => { button.disabled = true; });
      let updated = false;
      try {
        const res = await fetch(url, options);
        const data = await res.json();
        if (!res.ok || data.error) throw new Error(data.error || 'HTTP ' + res.status);
        renderReport(successMessage ? data.report : data);
        updated = true;
        if (successMessage) {
          loadPreviews();
          showToast(successMessage(data));
        }
      } catch (err) {
        showToast('操作失败，请重新校验。' + err.message);
      } finally {
        busy = false;
        if (!updated) buttons.forEach((button, i) => { button.disabled = previous[i]; });
        document.getElementById('btn-refresh').disabled = false;
      }
    }

    function loadReport() {
      return requestReport('/api/report');
    }

    let previewVersion = 0;
    async function loadPreviewKind(kind, force = false) {
      const version = previewVersion;
      const el = document.getElementById(`preview-${kind}`);
      if (!el) return;
      el.textContent = force ? '正在重新导出...' : '按需加载中...';
      try {
        const res = await fetch(`/api/preview?kind=${kind}${force ? '&force=1' : ''}`);
        const data = await res.json();
        if (version !== previewVersion) return;
        if (data.ok && data.image_url) {
          el.innerHTML = `<img src="${data.image_url}" alt="${kind} preview" />`;
        } else {
          el.textContent = data.error || '暂无可用预览图';
        }
      } catch (err) {
        if (version !== previewVersion) return;
        el.textContent = '预览加载失败（不影响审图与修复）';
      }
    }

    function loadPreviews(force = false) {
      previewVersion++;
      loadPreviewKind('sch', force);
      loadPreviewKind('pcb', force);
    }

    function applyFix(target) {
      return requestReport('/api/fix', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ target })
      }, data => `已应用 ${data.applied} 项修复并自动重跑校验`);
    }

    function undoFix() {
      return requestReport('/api/undo', { method: 'POST' },
        data => `已撤销上次修复（恢复 ${data.restored} 个文件）`);
    }

    function renderReport(data) {
      document.getElementById('proj-title').textContent = `eprj3-linter · ${data.project_name}`;
      document.getElementById('proj-dir').textContent = data.project_dir;

      const s = data.summary;
      const fixableCount = data.findings.filter(f => f.fixable).length;
      document.getElementById('btn-undo').disabled = !data.can_undo;
      document.getElementById('btn-fix-all').disabled = fixableCount === 0;

      document.getElementById('summary-bar').innerHTML = `
        <span class="pill ${s.errors > 0 ? 'error' : 'ok'}">错误 ${s.errors}</span>
        <span class="pill ${s.warnings > 0 ? 'warning' : 'ok'}">警告 ${s.warnings}</span>
        <span class="pill">可自动修复 ${fixableCount}</span>
        <span style="color:var(--muted)">原理图 ${data.stats.schematic_docs} 页 · PCB ${data.stats.pcb_docs} 份</span>
      `;

      const container = document.getElementById('issues-container');
      if (data.findings.length === 0) {
        container.innerHTML = '<div class="empty-state">未发现违规项，全部启用规则已通过。</div>';
        return;
      }

      container.innerHTML = data.findings.map((f, idx) => {
        const badgeCls = f.severity === 'error' ? 'error' : 'warning';
        const loc = f.line_no ? `${f.file_path}:${f.line_no}` : f.file_path;
        const fixBtn = f.fixable
          ? `<button class="primary" onclick="applyFix(${idx})">一键修复</button>`
          : `<span class="pill">需人工处理</span>`;
        const diffHtml = f.fix_plan ? renderDiff(f.fix_plan.diff_text) : '';
        return `
          <div class="card">
            <div class="card-head">
              <div class="card-head-left">
                <span class="pill ${badgeCls}">${f.severity.toUpperCase()}</span>
                <span class="rule-id">${escapeHtml(f.rule_id)}</span>
                <strong>${escapeHtml(f.title)}</strong>
              </div>
              <div>${fixBtn}</div>
            </div>
            <div class="card-body">
              <div class="file-loc">位置: ${escapeHtml(f.location || '-')} (${escapeHtml(loc)})</div>
              <p>${escapeHtml(f.message)}</p>
              <p class="suggestion">建议: ${escapeHtml(f.suggestion || '-')}</p>
              ${diffHtml}
            </div>
          </div>
        `;
      }).join('');
    }

    loadReport();
    loadPreviews();
  </script>
</body>
</html>
"""


def build_ui_report(project_path: str | Path, config: LintConfig | None = None) -> dict[str, Any]:
    """加载工程、运行审图，并为每条 Issue 附加可修复方案与 Diff。"""
    cfg = config or LintConfig()
    project = load_project(project_path)
    report = LinterEngine().run(project, cfg)
    payload = report.to_dict()

    enriched_findings: list[dict[str, Any]] = []
    for finding in report.findings:
        item = finding.to_dict()
        plan = compute_fix_plan(finding, project, cfg)
        item["fixable"] = plan is not None
        item["fix_plan"] = plan.to_dict() if plan is not None else None
        enriched_findings.append(item)

    payload["findings"] = enriched_findings
    payload["can_undo"] = len(list_backups(project.root_dir)) > 0
    return payload


def _fix_body(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    body = dict(pairs)
    if len(body) != len(pairs):
        raise ValueError("请求字段不能重复")
    return body


def _invalid_constant(value: str) -> None:
    raise ValueError(f"无效的 JSON 数值 {value}")


class InvalidTarget(ValueError):
    pass


def apply_target(project_path: str | Path, cfg: LintConfig, target: Any) -> dict[str, Any]:
    if target != "all" and (type(target) is not int or target < 0):
        raise InvalidTarget("target 必须是 'all' 或非负整数索引")
    project = load_project(project_path)
    findings = LinterEngine().run(project, cfg).findings
    if target != "all":
        if target >= len(findings):
            raise InvalidTarget(f"target 索引越界，当前仅有 {len(findings)} 条发现")
        findings = [findings[target]]
    plans = [plan for f in findings if (plan := compute_fix_plan(f, project, cfg)) is not None]
    return apply_fix_plans(project.root_dir, plans)


def create_app_server(
    project_path: str | Path,
    *,
    host: str = "127.0.0.1",
    port: int = 8765,
    config: LintConfig | None = None,
) -> ThreadingHTTPServer:
    """创建本地 PR Review Web UI HTTP 服务实例。"""
    target = Path(project_path).resolve()
    cfg = config or LintConfig()
    lock = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _send_json(self, data: Any, status: int = HTTPStatus.OK) -> None:
            body = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _send_html(self, html: str) -> None:
            body = html.encode("utf-8")
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            if parsed.path in ("/", "/index.html"):
                self._send_html(_INDEX_HTML)
                return
            if parsed.path == "/api/report":
                try:
                    with lock:
                        report = build_ui_report(target, cfg)
                except Exception as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.INTERNAL_SERVER_ERROR)
                    return
                self._send_json(report)
                return
            if parsed.path == "/api/preview":
                qs = parse_qs(parsed.query)
                kind = (qs.get("kind") or ["sch"])[0]
                force = (qs.get("force") or ["0"])[0] in {"1", "true", "yes"}
                res = export_preview_image(target, kind, force=force)
                payload = res.to_dict()
                if res.ok and res.image_path:
                    payload["image_url"] = f"/api/preview/image?kind={kind}&t={Path(res.image_path).stat().st_mtime_ns}"
                self._send_json(payload)
                return
            if parsed.path == "/api/preview/image":
                qs = parse_qs(parsed.query)
                kind = (qs.get("kind") or ["sch"])[0]
                res = export_preview_image(target, kind, force=False)
                if not res.ok or not res.image_path or not Path(res.image_path).is_file():
                    self._send_json({"error": res.error or "预览图不存在"}, HTTPStatus.NOT_FOUND)
                    return
                img_bytes = Path(res.image_path).read_bytes()
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "image/png")
                self.send_header("Content-Length", str(len(img_bytes)))
                self.end_headers()
                self.wfile.write(img_bytes)
                return
            self._send_json({"error": "Not Found"}, HTTPStatus.NOT_FOUND)

        def do_POST(self) -> None:  # noqa: N802
            origin = self.headers.get("Origin")
            if origin is not None and origin != f"http://{self.headers.get('Host')}":
                self._send_json({"error": "拒绝跨来源写请求"}, HTTPStatus.FORBIDDEN)
                return
            try:
                self._handle_write()
            except InvalidTarget as exc:
                self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
            except Exception as exc:
                self._send_json({"error": str(exc)}, HTTPStatus.INTERNAL_SERVER_ERROR)

        def _handle_write(self) -> None:
            if self.path == "/api/fix":
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                    if not 0 < length <= 65536:
                        raise ValueError
                    raw = self.rfile.read(length)
                    if len(raw) != length:
                        raise ValueError
                    req = json.loads(
                        raw.decode("utf-8"), object_pairs_hook=_fix_body, parse_constant=_invalid_constant
                    )
                except (ValueError, RecursionError):
                    self._send_json({"error": "请提供 1 至 65536 字节的有效 JSON 正文，字段不能重复"}, HTTPStatus.BAD_REQUEST)
                    return
                if not isinstance(req, dict) or "target" not in req:
                    raise InvalidTarget("请提供包含 target 的 JSON 对象")
                with lock:
                    res = apply_target(target, cfg, req["target"])
                    updated = build_ui_report(target, cfg)
                self._send_json({"applied": res["applied"], "report": updated})
                return

            if self.path == "/api/undo":
                with lock:
                    project = load_project(target)
                    res = undo_last_fix(project.root_dir)
                    updated = build_ui_report(target, cfg)
                self._send_json({"restored": res["restored"], "report": updated})
                return

            self._send_json({"error": "Not Found"}, HTTPStatus.NOT_FOUND)

    return ThreadingHTTPServer((host, port), Handler)


def serve_project(
    project_path: str | Path,
    *,
    host: str = "127.0.0.1",
    port: int = 8765,
    open_browser: bool = True,
    config: LintConfig | None = None,
) -> None:
    """启动本地 PR Review Web UI 服务并阻塞监听。"""
    server = create_app_server(project_path, host=host, port=port, config=config)
    actual_port = server.server_address[1]
    url = f"http://{host}:{actual_port}/"
    print(f"eprj3-linter Web UI 已启动: {url}")
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
