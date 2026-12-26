"""基于本地 lceda-pro CLI 无头导出原理图与 PCB 真实预览图（带磁盘缓存与优雅降级）。"""

from __future__ import annotations

import base64
import hashlib
import shutil
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from eprj3_linter.lceda_cli import _run_lceda_json, find_lceda_cli

_PREVIEW_LOCK = threading.Lock()
PREVIEW_CACHE_DIR = ".eprj3_linter_previews"


@dataclass(slots=True)
class PreviewResult:
    """单次预览图导出或缓存命中结果。"""

    ok: bool
    available: bool
    kind: str
    image_path: str | None = None
    cached: bool = False
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "available": self.available,
            "kind": self.kind,
            "image_path": self.image_path,
            "cached": self.cached,
            "error": self.error,
        }


def _resolve_project_and_target(project_path: Path, kind: str) -> tuple[Path, Path, Path | None]:
    """返回 (project_dir, eprj3_file, target_doc_file)。"""
    p = project_path.resolve()
    if p.is_file():
        proj_dir = p.parent
        eprj3_file = p
    else:
        proj_dir = p
        candidate = proj_dir / f"{proj_dir.name}.eprj3"
        if candidate.is_file():
            eprj3_file = candidate
        else:
            found = sorted(proj_dir.glob("*.eprj3"))
            eprj3_file = found[0] if found else candidate

    ext = ".esch2" if kind == "sch" else ".epcb2"
    targets = sorted(
        f for f in proj_dir.rglob(f"*{ext}") if f.is_file() and PREVIEW_CACHE_DIR not in f.parts
    )
    return proj_dir, eprj3_file, (targets[0] if targets else None)


def _cache_file_for(proj_dir: Path, kind: str, target_doc: Path) -> Path:
    stat = target_doc.stat()
    raw_key = f"{kind}:{target_doc.as_posix()}:{stat.st_mtime_ns}:{stat.st_size}"
    digest = hashlib.sha256(raw_key.encode("utf-8")).hexdigest()[:12]
    return proj_dir / PREVIEW_CACHE_DIR / f"{kind}_{digest}.png"


def _build_render_js(kind: str, doc_uuid: str = "") -> str:
    if kind == "sch":
        wait_list_js = (
            "let docs = null;"
            "for (let i = 0; i < 30; i++) {"
            "  docs = await eda.dmt_Schematic.getAllSchematicPagesInfo();"
            "  if (docs && docs.length > 0) break;"
            "  await new Promise(r => setTimeout(r, 300));"
            "}"
            "if (!docs || docs.length === 0) { return { ok: false, error: 'no schematic pages' }; }"
        )
    else:
        wait_list_js = (
            "let docs = null;"
            "for (let i = 0; i < 30; i++) {"
            "  docs = await eda.dmt_Pcb.getAllPcbsInfo();"
            "  if (docs && docs.length > 0) break;"
            "  await new Promise(r => setTimeout(r, 300));"
            "}"
            "if (!docs || docs.length === 0) { return { ok: false, error: 'no pcbs' }; }"
        )
    target_expr = f"({doc_uuid!r} || docs[0].uuid)" if doc_uuid else "docs[0].uuid"
    return (
        f"{wait_list_js}"
        f"const tabId = await eda.dmt_EditorControl.openDocument({target_expr});"
        # 等待文档数据加载完成，否则画布可能还没挂载图元
        "try { await eda.dmt_EditorControl.waitForDocumentReady(tabId, 15000); } catch (e) {}"
        # headless 下新建的标签页不会渲染画布内容，必须激活后才真正绘制
        "try { await eda.dmt_EditorControl.activateDocument(tabId); } catch (e) {}"
        "await new Promise(r => setTimeout(r, 1000));"
        # 缩放到所有图元（适应全部），保证截图区域包含内容而不是空白画布
        "try { await eda.dmt_EditorControl.zoomToAllPrimitives(tabId); } catch (e) {}"
        "await new Promise(r => setTimeout(r, 1000));"
        "async function isBlank(b) {"
        "  try {"
        "    const bmp = await createImageBitmap(b);"
        "    const cv = new OffscreenCanvas(bmp.width, bmp.height);"
        "    const ctx = cv.getContext('2d');"
        "    ctx.drawImage(bmp, 0, 0);"
        "    bmp.close();"
        "    const d = ctx.getImageData(0, 0, cv.width, cv.height).data;"
        "    let nonwhite = 0, varied = false;"
        "    for (let i = 0; i < d.length; i += 4) {"
        "      if (d[i + 3] && (d[i] < 245 || d[i + 1] < 245 || d[i + 2] < 245)) nonwhite++;"
        "      if (d[i] !== d[0] || d[i+1] !== d[1] || d[i+2] !== d[2] || d[i+3] !== d[3]) varied = true;"
        "      if (varied && nonwhite > 50) return false;"
        "    }"
        "    return true;"
        "  } catch (e) { return true; }"
        "}"
        "let blob = null;"
        "for (let attempt = 0; attempt < 15; attempt++) {"
        "  blob = await eda.dmt_EditorControl.getCurrentRenderedAreaImage(tabId);"
        "  if (blob && blob.size > 0 && !(await isBlank(blob))) break;"
        "  blob = null;"
        "  try { await eda.dmt_EditorControl.activateDocument(tabId); } catch (e) {}"
        "  try { await eda.dmt_EditorControl.zoomToAllPrimitives(tabId); } catch (e) {}"
        "  await new Promise(r => setTimeout(r, 600));"
        "}"
        "if (!blob || blob.size === 0) { return { ok: false, error: 'getCurrentRenderedAreaImage returned empty, blank or unreadable image' }; }"
        "const buf = await blob.arrayBuffer();"
        "const bytes = new Uint8Array(buf);"
        "let bin = '';"
        "const chunk = 0x8000;"
        "for (let i = 0; i < bytes.length; i += chunk) {"
        "  bin += String.fromCharCode.apply(null, bytes.subarray(i, i + chunk));"
        "}"
        "return { ok: true, mimeType: blob.type || 'image/png', base64: btoa(bin) };"
    )


def export_preview_image(
    project_path: str | Path,
    kind: str,
    *,
    cli_path: Path | None = None,
    force: bool = False,
    timeout_sec: int = 120,
) -> PreviewResult:
    """按需导出并缓存指定工程的原理图 (`sch`) 或 PCB (`pcb`) 真实预览图。"""
    if kind not in {"sch", "pcb"}:
        return PreviewResult(ok=False, available=True, kind=kind, error=f"不支持的预览类型: {kind}")

    exe = cli_path or find_lceda_cli()
    if exe is None:
        return PreviewResult(
            ok=False,
            available=False,
            kind=kind,
            error="未检测到本地 lceda-pro CLI，已降级为仅文本审图模式。",
        )

    proj_dir, eprj3_file, target_doc = _resolve_project_and_target(Path(project_path), kind)
    if target_doc is None or not eprj3_file.is_file():
        return PreviewResult(
            ok=False,
            available=True,
            kind=kind,
            error=f"工程中未找到 {kind.upper()} 文档。",
        )

    cache_path = _cache_file_for(proj_dir, kind, target_doc)
    if not force and cache_path.is_file():
        return PreviewResult(
            ok=True,
            available=True,
            kind=kind,
            image_path=str(cache_path),
            cached=True,
        )

    with _PREVIEW_LOCK:
        if not force and cache_path.is_file():
            return PreviewResult(
                ok=True,
                available=True,
                kind=kind,
                image_path=str(cache_path),
                cached=True,
            )

        # lceda-pro 打开工程时与磁盘双向同步，可能重写工程文件；
        # 预览导出在临时副本上进行，避免改动用户工程。
        tmp_root = Path(tempfile.mkdtemp(prefix="eprj3_preview_"))
        session_id = None
        work_dir = tmp_root / proj_dir.name
        try:
            shutil.copytree(
                proj_dir,
                work_dir,
                ignore=shutil.ignore_patterns(PREVIEW_CACHE_DIR, ".eprj3_linter_backups"),
            )
            work_eprj3 = work_dir / eprj3_file.name

            open_resp = _run_lceda_json(
                exe,
                ["open", "--path", work_eprj3.as_posix(), "--headless", "true"],
                timeout_sec=min(timeout_sec, 60),
            )
            if not open_resp.get("ok"):
                err = open_resp.get("error")
                msg = err.get("message") if isinstance(err, dict) else str(err or "open 失败")
                return PreviewResult(ok=False, available=True, kind=kind, error=msg)

            session_id = (open_resp.get("value") or {}).get("sessionId")
            if not session_id:
                return PreviewResult(
                    ok=False,
                    available=True,
                    kind=kind,
                    error="lceda-pro open 未返回 sessionId",
                )

            from eprj3_linter.parser import parse_record_stream

            doc_head, _, _ = parse_record_stream(target_doc)
            doc_uuid = doc_head.uuid if doc_head else ""
            inv_resp = _run_lceda_json(
                exe,
                ["invoke", "--session", str(session_id), "--code", _build_render_js(kind, doc_uuid)],
                timeout_sec=timeout_sec,
            )
            if not inv_resp.get("ok"):
                err = inv_resp.get("error")
                msg = err.get("message") if isinstance(err, dict) else str(err or "invoke 失败")
                return PreviewResult(ok=False, available=True, kind=kind, error=msg)

            val = inv_resp.get("value") or {}
            b64 = val.get("base64")
            if val.get("ok") is False or not b64:
                return PreviewResult(
                    ok=False,
                    available=True,
                    kind=kind,
                    error=str(val.get("error") or "未返回图像 base64 数据"),
                )

            png_bytes = base64.b64decode(b64, validate=True)
            if not png_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
                raise ValueError("预览输出不是 PNG 图像")
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            cache_path.write_bytes(png_bytes)
            return PreviewResult(
                ok=True,
                available=True,
                kind=kind,
                image_path=str(cache_path),
                cached=False,
            )
        except Exception as exc:  # noqa: BLE001
            return PreviewResult(ok=False, available=True, kind=kind, error=str(exc))
        finally:
            try:
                if session_id:
                    _run_lceda_json(
                        exe,
                        ["session", "close", "--session", str(session_id), "--destroy", "true"],
                        timeout_sec=15,
                    )
            finally:
                shutil.rmtree(tmp_root, ignore_errors=True)
