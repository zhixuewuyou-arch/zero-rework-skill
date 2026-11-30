#!/usr/bin/env python3
"""跨项目通用网页实测辅助工具：导出页面节点清单（含隐藏上传框）与分阶段脱敏网络抓包器。

请在项目仓库外的临时探针脚本中引入使用：

    import sys; sys.path.insert(0, r"<global-skill-dir>/scripts")
    from probe_kit import dump_inventory, NetworkRecorder

兼容 Playwright 与 Patchright 页面对象；本模块仅执行只读采集与按规则本地拦截，不会主动触发点击或外发提交。
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any, Iterable

_SECRET_KEY = re.compile(r"token|cookie|sign|secret|password|passwd|auth|ticket|session|nonce", re.I)
_WRITE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
_NOISE_HOSTS = re.compile(r"analytics|apm\.|arms-retcode|sentry|telemetry|sc-profiler|/logs?/batch|collector", re.I)

_INVENTORY_JS = r"""(stage) => {
  const vis = el => { const r = el.getBoundingClientRect(); const s = getComputedStyle(el);
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none'; };
  const box = el => { const r = el.getBoundingClientRect();
    return [Math.round(r.x), Math.round(r.y), Math.round(r.width), Math.round(r.height)]; };
  const cls = el => (typeof el.className === 'string' ? el.className : '').slice(0, 80);
  const container = el => { const c = el.closest('[role="dialog"], .Modal, [class*="modal"], [class*="Modal"], [class*="upload"], [class*="import"], [class*="popover"]');
    return c ? cls(c) : cls(el.parentElement || el); };
  const text = el => (el.innerText || el.textContent || '').trim().replace(/\s+/g, ' ').slice(0, 50);
  const fileInputs = [...document.querySelectorAll('input[type="file"]')].map((el, i) => ({
    i, accept: el.accept || '', id: el.id, cls: cls(el), visible: vis(el), container: container(el) }));
  const editables = [...document.querySelectorAll('input:not([type=file]):not([type=hidden]), textarea, [contenteditable="true"], [role="textbox"]')]
    .filter(vis).map(el => ({ tag: el.tagName.toLowerCase(), cls: cls(el),
      placeholder: el.getAttribute('placeholder') || el.getAttribute('data-placeholder') || '',
      ce: el.getAttribute('contenteditable') || '', box: box(el) }));
  const dialogs = [...document.querySelectorAll('[role="dialog"], .Modal, [class*="modal"], [class*="crop"], [class*="popover"], [class*="Popover"]')]
    .filter(vis).map(el => ({ cls: cls(el), text: text(el) }));
  const controls = [...document.querySelectorAll('button, [role="button"], a, div, span')]
    .filter(el => vis(el) && el.children.length <= 2 && /发布|提交|草稿|保存|导入|上传|封面|确认|确定|话题|标签|关闭|知道了|publish|submit|draft|save|import|upload|confirm/i.test(text(el)))
    .slice(0, 60).map(el => ({ tag: el.tagName.toLowerCase(), cls: cls(el), text: text(el),
      disabled: !!el.disabled || el.getAttribute('aria-disabled') === 'true' }));
  const iframes = [...document.querySelectorAll('iframe')].map(f => ({ id: f.id, cls: cls(f), src: (f.src || '').slice(0, 80), box: box(f) }));
  return { stage, url: location.href, fileInputs, editables, dialogs, controls, iframes };
}"""


async def dump_inventory(page: Any, stage: str) -> list[dict[str, Any]]:
    """按每个 frame 返回一份节点清单：包含全部文件上传框（含隐藏框）、可编辑区、弹窗浮层、操作控件与 iframe。"""
    out: list[dict[str, Any]] = []
    for idx, frame in enumerate(page.frames):
        try:
            data = await frame.evaluate(_INVENTORY_JS, stage)
        except Exception as error:  # 子 frame 可能跨域或正在跳转，记录异常类型备查。
            data = {"stage": stage, "url": getattr(frame, "url", ""), "error": type(error).__name__}
        data["frame"] = idx
        out.append(data)
    return out


def _parse_json(text: str | None) -> Any:
    if not text:
        return None
    text = text.strip()
    if not text.startswith(("{", "[")):
        return None
    try:
        return json.loads(text)
    except ValueError:
        return None


def _shape(body: Any) -> tuple[list[str], dict[str, Any]]:
    """提取顶层与 `data.` 下的一级字段名，以及脱敏后的短标量字段（用于区分草稿/自动保存/正式提交）。"""
    if not isinstance(body, dict):
        return [], {}
    keys: list[str] = []
    scalars: dict[str, Any] = {}
    for prefix, obj in (("", body), ("data.", body.get("data"))):
        if not isinstance(obj, dict):
            continue
        for key, value in list(obj.items())[:40]:
            name = f"{prefix}{key}"
            keys.append(name)
            if _SECRET_KEY.search(str(key)):
                continue
            if isinstance(value, (bool, int, float)) or (isinstance(value, str) and len(value) <= 40):
                scalars[name] = value
    return sorted(keys), scalars


class NetworkRecorder:
    """将每笔写请求记录为一行 JSONL：包含阶段、动作、方法、地址、状态码及请求/响应结构摘要。

    `block_patterns` 为匹配 "METHOD URL BODY" 的正则表达式列表；命中的请求会在本机直接中断，
    并在日志中标记 `blocked=true`，从而安全捕获点击提交按钮时的真实请求而绝不向线上写出公开数据。
    """

    def __init__(self, page: Any, out_path: str | Path, *, block_patterns: Iterable[str] = (),
                 include_noise: bool = False):
        self.page = page
        self.out_path = Path(out_path)
        self.block = [re.compile(p) for p in block_patterns]
        self.include_noise = include_noise
        self.phase = "open"
        self.action = ""
        self.out_path.write_text("", encoding="utf-8")

    def set_phase(self, phase: str, *, action: str = "") -> None:
        self.phase, self.action = phase, action

    async def attach(self) -> None:
        self.page.on("response", self._on_response)
        self.page.on("requestfailed", self._on_failed)
        if self.block:
            await self.page.route("**/*", self._route)

    def _wanted(self, request: Any) -> bool:
        if request.method.upper() not in _WRITE_METHODS:
            return False
        return self.include_noise or not _NOISE_HOSTS.search(request.url)

    @staticmethod
    def _body(request: Any) -> str:
        try:
            return request.post_data or ""
        except Exception:  # 二进制文件分片请求体无法按 UTF-8 解码。
            return "<binary>"

    def _row(self, request: Any) -> dict[str, Any]:
        keys, scalars = _shape(_parse_json(self._body(request)))
        return {"ts": round(time.time(), 3), "phase": self.phase, "action": self.action,
                "method": request.method.upper(), "url": request.url,
                "request_keys": keys, "request_scalars": scalars}

    def _write(self, row: dict[str, Any]) -> None:
        with self.out_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")

    async def _route(self, route: Any) -> None:
        request = route.request
        probe = f"{request.method.upper()} {request.url} {self._body(request)}"
        if self._wanted(request) and any(p.search(probe) for p in self.block):
            self._write({**self._row(request), "status": None, "blocked": True})
            await route.abort("blockedbyclient")
            return
        await route.fallback()

    async def _on_response(self, response: Any) -> None:
        request = response.request
        if not self._wanted(request):
            return
        row = self._row(request)
        try:
            text = await response.text() if len(await response.body()) <= 256_000 else ""
        except Exception:
            text = ""
        keys, scalars = _shape(_parse_json(text))
        self._write({**row, "status": response.status, "response_keys": keys, "response_scalars": scalars})

    def _on_failed(self, request: Any) -> None:
        failure = str(getattr(request, "failure", None) or "")
        # 本工具主动拦截的请求已由 _route 写入，跳过其派生的重复失败事件。
        if self._wanted(request) and "BLOCKED_BY_CLIENT" not in failure:
            self._write({**self._row(request), "status": None, "failed": failure})
