#!/usr/bin/env python3
"""两轮合并探针模板（Zero-Rework 提速版）：每平台硬限 2 轮，自动落盘精简 probe_summary_<platform>.json。

用法示例（建议复制到 $TEMP 目录后按平台微调钩子函数，严禁放进业务仓库）：
  Round 1（登录态 + 整页 DOM 快照 + 只读列表接口）：
    python two_round_probe_template.py --platform demo --round 1 --profile "$TEMP/snap/demo" \
      --editor-url "https://example.com/editor" --list-urls "https://example.com/works,https://example.com/drafts"

  Round 2（合并上传/填表/弹窗/受拦截草稿与发布，自动写回精简摘要）：
    python two_round_probe_template.py --platform demo --round 2 --profile "$TEMP/snap/demo" \
      --editor-url "https://example.com/editor" --block "/publish,/submit"
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))
from probe_kit import NetworkRecorder, dump_inventory, write_probe_summary  # noqa: E402


async def ensure_login_serial(page: Any, editor_url: str, *, login_markers: tuple[str, ...] = ("login", "passport"),
                              wait_seconds: int = 120) -> bool:
    """串行登录检查：仅当确需人工扫码时在单窗口等待登录后立即返回；严禁多平台并发弹窗。"""
    await page.goto(editor_url, wait_until="domcontentloaded", timeout=45_000)
    await page.wait_for_timeout(2000)
    if not any(m in (page.url or "").lower() for m in login_markers):
        return True
    for _ in range(wait_seconds):
        await page.wait_for_timeout(1000)
        if not any(m in (page.url or "").lower() for m in login_markers):
            return True
    return False


async def run_round1(page: Any, *, editor_url: str, list_urls: list[str], out_dir: Path,
                     platform: str) -> Path:
    """Round 1：一次采集登录态/落点域名、编辑页全量 DOM 清单、作品/草稿列表只读接口。"""
    stages: dict[str, Any] = {}
    read_endpoints: list[dict[str, Any]] = []
    seen_reads: set[tuple[str, str]] = set()
    notes: list[str] = []
    pending_tasks: set[asyncio.Task[Any]] = set()

    async def on_response(resp: Any) -> None:
        if resp.request.resource_type not in {"xhr", "fetch"}:
            return
        parts = urlsplit(resp.url)
        key = (resp.request.method.upper(), f"{parts.scheme}://{parts.netloc}{parts.path}")
        if key in seen_reads or resp.status != 200:
            return
        seen_reads.add(key)
        try:
            body = await resp.text()
            parsed = json.loads(body) if body.strip().startswith("{") else {}
        except Exception as exc:  # 记录读取失败，避免静默吞错。
            notes.append(f"read_response_error:{key[1]}:{type(exc).__name__}")
            parsed = {}
        read_endpoints.append({
            "method": key[0],
            "url": key[1],
            "status": resp.status,
            "top_keys": sorted(parsed)[:10] if isinstance(parsed, dict) else [],
        })

    def _listener(resp: Any) -> None:
        task = asyncio.create_task(on_response(resp))
        pending_tasks.add(task)
        task.add_done_callback(pending_tasks.discard)

    page.on("response", _listener)
    try:
        logged_in = await ensure_login_serial(page, editor_url)
        identity = {
            "logged_in": logged_in,
            "final_url": page.url,
            "host": urlsplit(page.url).netloc,
        }
        stages["open"] = await dump_inventory(page, "open")
        for idx, list_url in enumerate(list_urls, 1):
            await page.goto(list_url, wait_until="domcontentloaded", timeout=35_000)
            await page.wait_for_timeout(2500)
            notes.append(f"list_{idx}_final:{page.url}")
    finally:
        if hasattr(page, "remove_listener"):
            page.remove_listener("response", _listener)
        if pending_tasks:
            await asyncio.gather(*list(pending_tasks), return_exceptions=True)
        summary_path = write_probe_summary(
            platform,
            out_path=out_dir / f"probe_summary_{platform}.json",
            round_name="round1",
            identity=identity if "identity" in locals() else {"final_url": page.url},
            stages=stages,
            read_endpoints=read_endpoints,
            notes=notes,
        )
    return summary_path


async def run_round2(page: Any, *, editor_url: str, block_patterns: list[str], out_dir: Path,
                     platform: str) -> Path:
    """Round 2：单脚本串行跑完上传、填表、封面/声明弹窗与受拦截草稿/发布提交，结束后强制止损。"""
    trace_path = out_dir / f"{platform}_round2.jsonl"
    rec = NetworkRecorder(page, trace_path, block_patterns=block_patterns)
    await rec.attach()
    stages: dict[str, Any] = {}
    notes: list[str] = []

    try:
        rec.set_phase("open")
        await page.goto(editor_url, wait_until="domcontentloaded", timeout=45_000)
        await page.wait_for_timeout(2500)
        stages["open"] = await dump_inventory(page, "open")

        # 1) 在此处补充：关闭引导遮罩 + 上传素材（微前端 dropzone 走 expect_file_chooser）
        rec.set_phase("upload", action="upload_media")
        # stages["after_upload"] = await dump_inventory(page, "after_upload")

        # 2) 在此处补充：填写标题、正文/简介、分区/标签/声明
        rec.set_phase("fill", action="fill_fields")

        # 3) 在此处补充：封面弹窗前/后采样（注意非 <button> 完成控件与二次确认弹窗）
        rec.set_phase("cover", action="upload_cover")
        # stages["cover_modal"] = await dump_inventory(page, "cover_modal")

        # 4) 触发存草稿与正式发布（均由 block_patterns 拦截外发写请求，严禁真实公开提交）
        rec.set_phase("save_draft", action="save_draft")
        rec.set_phase("pre_submit", action="publish_now")
        notes.append("round2_stop_gate: 跑完本轮立即进入编码，未捕获的非核心边缘字段用保守默认值并标 # TODO(verify-on-live)")
    finally:
        summary_path = write_probe_summary(
            platform,
            out_path=out_dir / f"probe_summary_{platform}.json",
            round_name="round2",
            identity={"final_url": page.url, "host": urlsplit(page.url).netloc},
            stages=stages,
            trace_path=trace_path,
            notes=notes,
        )
    return summary_path


async def _main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--platform", required=True, help="平台标识，如 juejin / toutiao / bilibili")
    parser.add_argument("--round", type=int, choices=(1, 2), required=True, help="仅允许 1 或 2 轮，禁止扩轮")
    parser.add_argument("--profile", type=Path, required=True, help="独立临时 Profile 快照目录（禁止抢占线上目录）")
    parser.add_argument("--editor-url", required=True, help="编辑页 URL")
    parser.add_argument("--list-urls", default="", help="Round 1 附带采集的只读列表页 URL，逗号分隔")
    parser.add_argument("--block", default=r"/publish,/submit,/add/v3", help="Round 2 写请求拦截正则，逗号分隔")
    parser.add_argument("--out", type=Path, default=Path("."), help="摘要与抓包输出目录（必须在业务仓库外）")
    parser.add_argument("--channel", default="", help="可选浏览器通道（如 chrome / msedge，留空用默认 Chromium）")
    parser.add_argument("--headed", action="store_true", help="仅在单平台串行人工扫码时启用有头模式")
    args = parser.parse_args()

    try:
        from patchright.async_api import async_playwright
    except ImportError:
        from playwright.async_api import async_playwright

    launch_kwargs: dict[str, Any] = {
        "headless": not args.headed,
        "viewport": {"width": 1440, "height": 960},
        "args": ["--no-first-run"],
    }
    if args.channel.strip():
        launch_kwargs["channel"] = args.channel.strip()

    args.out.mkdir(parents=True, exist_ok=True)
    async with async_playwright() as pw:
        ctx = await pw.chromium.launch_persistent_context(str(args.profile), **launch_kwargs)
        try:
            page = ctx.pages[0] if ctx.pages else await ctx.new_page()
            if args.round == 1:
                list_urls = [u.strip() for u in args.list_urls.split(",") if u.strip()]
                out_file = await run_round1(page, editor_url=args.editor_url, list_urls=list_urls,
                                            out_dir=args.out, platform=args.platform)
            else:
                blocks = [p.strip() for p in args.block.split(",") if p.strip()]
                out_file = await run_round2(page, editor_url=args.editor_url, block_patterns=blocks,
                                            out_dir=args.out, platform=args.platform)
            print(f"PROBE_SUMMARY_READY: {out_file}")
        finally:
            await ctx.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(_main()))
