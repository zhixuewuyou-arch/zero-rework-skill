#!/usr/bin/env python3
"""通用 G2/G3 真实主入口受保护干跑模板（跨项目可复用，零项目/平台硬编码）。

核心用途：
  1. 用真实本地素材（正文配图 + 横版封面）构造与生产完全同构的请求载荷，杜绝空骨架假数据漏测；
  2. 在真实业务主入口启动前挂载 context-level 最后一跳拦截器，仅对匹配 ``is_final_submit`` 的
     正式写请求返回与实测抓包同构的合成 200 JSON 响应，其余请求放行，确保 0 误发；
  3. 强制执行三重结果断言：
       - ``blocked is False``（守卫全程未误拦中断）
       - G3 模式下 ``len(intercepted_writes) >= 1``（最终提交确实到达最后一跳）
       - ``outcome == expected_outcome`` 且 ``reference`` 非空。

接入示例（业务项目侧只需提供 run_entry 回调与 is_final_submit 判定）：
    report = await run_guarded_dry_run(
        browser_context,
        run_entry=lambda: your_real_main_entry(browser_context, request),
        guard_pattern="**/api/v1/publish*",
        is_final_submit=lambda req: req.method == "POST",
        mock_response_body={"code": 0, "data": {"id": "dryrun-001"}},
        expected_outcome="SUBMITTED",
        require_intercept=True,
    )
"""
from __future__ import annotations

import base64
import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable

# 1x1 合法 PNG 最小像素字节（不依赖第三方图像库，跨环境开箱即用）。
_MINIMAL_PNG_B64 = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aN1sAAAAASUVORK5CYII="
)


@dataclass
class DryRunAssets:
    """真实本地测试素材路径集合，确保干跑覆盖图片映射与封面上传路径。"""

    body_image: Path
    cover_image: Path


@dataclass
class DryRunReport:
    """G2/G3 干跑结构化结果。"""

    mode: str  # "G2" 或 "G3"
    outcome: str
    reference: str
    blocked: bool = False
    intercepted_writes: list[dict[str, Any]] = field(default_factory=list)
    stages: list[str] = field(default_factory=list)
    extra: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def create_realistic_media_assets(output_dir: str | Path) -> DryRunAssets:
    """在临时目录生成真实可读的本地图片文件（正文配图 + 封面图），避免空媒体列表掩盖路径解析缺陷。"""
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    raw = base64.b64decode(_MINIMAL_PNG_B64)
    body_img = out / "dry_run_body_image.png"
    cover_img = out / "dry_run_cover_image.png"
    body_img.write_bytes(raw)
    cover_img.write_bytes(raw)
    return DryRunAssets(body_image=body_img, cover_image=cover_img)


async def _install_last_hop_guard_with_handler(
    context: Any,
    *,
    url_pattern: str,
    is_final_submit: Callable[[Any], bool],
    mock_response_body: dict[str, Any] | str,
    status: int = 200,
    content_type: str = "application/json",
) -> tuple[list[dict[str, Any]], Callable[[Any], Awaitable[None]]]:
    """在主入口启动前注册 context 级最后一跳写拦截器并返回 (captured, handler)。"""
    captured: list[dict[str, Any]] = []
    serialized_body = (
        mock_response_body
        if isinstance(mock_response_body, str)
        else json.dumps(mock_response_body, ensure_ascii=False)
    )

    async def _guard_handler(route: Any) -> None:
        request = route.request
        if is_final_submit(request):
            try:
                post_data = getattr(request, "post_data", "") or ""
            except Exception:  # 二进制上传体无法按 UTF-8 解码时保留占位符。
                post_data = "<binary>"
            captured.append({
                "url": str(getattr(request, "url", "")),
                "method": str(getattr(request, "method", "")),
                "post_data_preview": post_data[:300],
            })
            await route.fulfill(
                status=status,
                content_type=content_type,
                body=serialized_body,
            )
            return
        if hasattr(route, "fallback"):
            await route.fallback()
        else:
            await route.continue_()

    await context.route(url_pattern, _guard_handler)
    return captured, _guard_handler


async def install_last_hop_guard(
    context: Any,
    *,
    url_pattern: str,
    is_final_submit: Callable[[Any], bool],
    mock_response_body: dict[str, Any] | str,
    status: int = 200,
    content_type: str = "application/json",
) -> list[dict[str, Any]]:
    """在主入口启动前注册 context 级最后一跳写拦截器。

    Playwright/Patchright 中后注册的 route 先执行；业务守卫放行调用 ``route.fallback()`` 后，
    最终会落入本拦截器，从而在不篡改业务守卫判定的前提下 100% 阻断真实外发。
    """
    captured, _ = await _install_last_hop_guard_with_handler(
        context,
        url_pattern=url_pattern,
        is_final_submit=is_final_submit,
        mock_response_body=mock_response_body,
        status=status,
        content_type=content_type,
    )
    return captured


def assert_dry_run_report(
    report: DryRunReport,
    *,
    expected_outcome: str,
    require_intercept: bool,
) -> None:
    """对 G2/G3 干跑结果执行硬门禁断言，任一项不满足立即抛 AssertionError。"""
    assert report.blocked is False, f"{report.mode} 干跑发生守卫误拦中断: {report.to_dict()}"
    if require_intercept:
        assert len(report.intercepted_writes) >= 1, (
            f"{report.mode} 干跑最终写请求未到达最后一跳（按钮未生效或被前置守卫拦截）: {report.to_dict()}"
        )
    assert report.outcome == expected_outcome, (
        f"{report.mode} 干跑返回状态不符，期望 {expected_outcome!r}，实际 {report.outcome!r}: {report.to_dict()}"
    )
    assert str(report.reference or "").strip(), (
        f"{report.mode} 干跑未返回有效回执编号（reference 为空）: {report.to_dict()}"
    )


async def run_guarded_dry_run(
    context: Any,
    *,
    run_entry: Callable[[], Awaitable[dict[str, Any]]],
    guard_pattern: str | None = None,
    is_final_submit: Callable[[Any], bool] | None = None,
    mock_response_body: dict[str, Any] | str | None = None,
    expected_outcome: str = "SUBMITTED",
    require_intercept: bool = True,
    mode: str = "G3",
    status: int = 200,
) -> DryRunReport:
    """执行标准 G2/G3 真实主入口干跑并校验硬门禁断言。

    ``run_entry`` 须调用真实业务主入口，并返回包含 ``outcome``、``reference``、``blocked``
    （以及可选 ``stages`` / ``extra``）的字典。
    """
    captured: list[dict[str, Any]] = []
    handler: Callable[[Any], Awaitable[None]] | None = None
    if require_intercept:
        if not guard_pattern or is_final_submit is None or mock_response_body is None:
            raise ValueError("G3 受保护干跑必须提供 guard_pattern、is_final_submit 与 mock_response_body")
        captured, handler = await _install_last_hop_guard_with_handler(
            context,
            url_pattern=guard_pattern,
            is_final_submit=is_final_submit,
            mock_response_body=mock_response_body,
            status=status,
        )

    try:
        raw_result = await run_entry()
    finally:
        if handler is not None and guard_pattern and hasattr(context, "unroute"):
            await context.unroute(guard_pattern, handler)
    report = DryRunReport(
        mode=mode,
        outcome=str(raw_result.get("outcome") or ""),
        reference=str(raw_result.get("reference") or ""),
        blocked=bool(raw_result.get("blocked", False)),
        intercepted_writes=captured,
        stages=list(raw_result.get("stages") or []),
        extra={k: v for k, v in raw_result.items() if k not in {"outcome", "reference", "blocked", "stages"}},
    )
    assert_dry_run_report(
        report,
        expected_outcome=expected_outcome,
        require_intercept=require_intercept,
    )
    return report
