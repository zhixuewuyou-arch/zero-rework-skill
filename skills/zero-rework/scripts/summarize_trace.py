#!/usr/bin/env python3
"""汇总分析 probe_kit 生成的 .jsonl 或浏览器导出的 .har 抓包文件，自动标出前置写请求与同地址多动作冲突。"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

PRE_PHASES = {"open", "fill", "upload", "auto_save"}
DRAFT_MARKERS = {"save_draft", "draft"}
PUBLISH_MARKERS = {"submit", "pre_submit", "publish", "publish_now", "schedule_on_platform"}
_SECRET_KEY = re.compile(r"token|cookie|sign|secret|password|passwd|auth|ticket|session|nonce", re.I)


def _norm_url(raw: str) -> str:
    parts = urlsplit(raw or "")
    if not parts.scheme or not parts.netloc:
        return raw or "<unknown>"
    return f"{parts.scheme}://{parts.netloc}{parts.path}"


def _payload_dict(text: Any) -> dict[str, Any]:
    if isinstance(text, dict):
        return text
    if not isinstance(text, str):
        return {}
    stripped = text.strip()
    if not stripped:
        return {}
    if stripped.startswith("{"):
        try:
            parsed = json.loads(stripped)
            return parsed if isinstance(parsed, dict) else {}
        except ValueError:
            return {}
    if "=" in stripped and not stripped.startswith("--") and len(stripped) <= 256_000:
        parsed = parse_qs(stripped, keep_blank_values=True)
        if parsed:
            return {k: (v[0] if len(v) == 1 else v) for k, v in parsed.items()}
    return {}


def _extract_scalars(body: dict[str, Any]) -> dict[str, Any]:
    scalars: dict[str, Any] = {}
    for k, v in body.items():
        if _SECRET_KEY.search(str(k)):
            continue
        if isinstance(v, (bool, int, float)) or (isinstance(v, str) and len(v) <= 60):
            scalars[str(k)] = v
    return scalars


def _load_events(path: Path) -> list[dict[str, Any]]:
    raw = path.read_text(encoding="utf-8-sig")
    events: list[dict[str, Any]] = []
    if path.suffix.lower() == ".har":
        for item in json.loads(raw).get("log", {}).get("entries", []):
            req, resp = item.get("request", {}), item.get("response", {})
            body = _payload_dict((req.get("postData") or {}).get("text"))
            events.append({
                "phase": item.get("_phase", "har"), "action": item.get("_action", ""),
                "method": str(req.get("method", "GET")).upper(), "url": str(req.get("url", "")),
                "status": resp.get("status"), "blocked": False,
                "keys": sorted(body), "scalars": _extract_scalars(body),
                "resp_keys": sorted(_payload_dict((resp.get("content") or {}).get("text"))),
            })
        return events
    for line_no, line in enumerate(raw.splitlines(), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except ValueError:
            print(f"警告：已跳过第 {line_no} 行无效 JSON", file=sys.stderr)
            continue
        if not isinstance(row, dict):
            continue
        raw_body = _payload_dict(row.get("body"))
        events.append({
            "phase": str(row.get("phase") or "unspecified"), "action": str(row.get("action") or ""),
            "method": str(row.get("method") or "GET").upper(), "url": str(row.get("url") or ""),
            "status": row.get("status"), "blocked": bool(row.get("blocked")),
            "keys": list(row.get("request_keys") or sorted(raw_body)),
            "scalars": dict(row.get("request_scalars") or _extract_scalars(raw_body)),
            "resp_keys": list(row.get("response_keys") or []),
        })
    return events


def _discriminators(scalar_sets: list[dict[str, Any]]) -> list[str]:
    """找出同一接口在不同调用间取值不同的标量字段，用于区分自动保存与正式提交。"""
    all_keys = {key for scalars in scalar_sets for key in scalars}
    values: dict[str, set[str]] = defaultdict(set)
    for scalars in scalar_sets:
        for key in all_keys:  # 某字段仅在部分调用中出现，本身也是有效区分信号。
            values[key].add(json.dumps(scalars[key], ensure_ascii=False) if key in scalars else "<缺失>")
    return [f"{k}={'|'.join(sorted(v))}" for k, v in sorted(values.items()) if len(v) > 1][:6]


def summarize(path: Path, methods: set[str]) -> str:
    events = _load_events(path)
    grouped: dict[tuple[str, str], dict[str, Any]] = defaultdict(lambda: {
        "count": 0, "phases": [], "actions": set(), "statuses": set(), "blocked": 0,
        "keys": set(), "resp_keys": set(), "scalars": []})
    for ev in events:
        if methods and ev["method"] not in methods:
            continue
        bucket = grouped[(ev["method"], _norm_url(ev["url"]))]
        bucket["count"] += 1
        if ev["phase"] not in bucket["phases"]:
            bucket["phases"].append(ev["phase"])
        if ev["action"]:
            bucket["actions"].add(ev["action"])
        if ev["status"] is not None:
            bucket["statuses"].add(str(ev["status"]))
        bucket["blocked"] += int(ev["blocked"])
        bucket["keys"].update(map(str, ev["keys"]))
        bucket["resp_keys"].update(map(str, ev["resp_keys"]))
        bucket["scalars"].append(ev["scalars"])

    lines = [
        f"# 网络抓包汇总 ({path.name})", "",
        f"- 载入事件总数：{len(events)}", f"- 独立接口数量：{len(grouped)}", "",
        "| 方法 | 接口地址 | 调用次数 | 出现阶段 | 标记动作 | 状态码 | 本地拦截 | 区分字段 | 响应字段 |",
        "| :--- | :--- | ---: | :--- | :--- | :--- | ---: | :--- | :--- |",
    ]
    alerts: list[str] = []
    for (method, endpoint), info in sorted(grouped.items(), key=lambda x: (-x[1]["count"], x[0][1])):
        discs = _discriminators(info["scalars"])
        lines.append(
            f"| {method} | `{endpoint}` | {info['count']} | {', '.join(info['phases'])} | "
            f"{', '.join(sorted(info['actions'])) or '-'} | {', '.join(sorted(info['statuses'])) or '-'} | "
            f"{info['blocked']} | {'; '.join(discs) or '-'} | {', '.join(sorted(info['resp_keys'])[:8]) or '-'} |")
        phases = set(info["phases"])
        tags = phases | info["actions"]
        if method not in {"POST", "PUT", "PATCH"}:
            continue
        pre, final = phases & PRE_PHASES, tags & (DRAFT_MARKERS | PUBLISH_MARKERS)
        if pre and final:
            alerts.append(
                f"- **自动保存与正式提交共用接口** `{method} {endpoint}` 同时出现在检查点前 ({', '.join(sorted(pre))}) "
                f"与提交阶段 ({', '.join(sorted(final))})。请在守卫中放行前置调用，"
                f"并用以下区分字段识别最终提交：{', '.join(discs) or '未发现区分字段，请补充抓包核实'}。")
        elif pre:
            alerts.append(
                f"- **检查点前写请求** `{method} {endpoint}` 在 {', '.join(sorted(pre))} 阶段触发了 {info['count']} 次。"
                "若页面依赖它初始化草稿或会话 ID，切勿在检查点前将其拦截。")
        if tags & DRAFT_MARKERS and tags & PUBLISH_MARKERS:
            alerts.append(
                f"- **同地址多动作冲突** `{method} {endpoint}` 同时承担存草稿与正式提交。请按当前任务预期动作动态过滤守卫端点，"
                "并将所有动作分支都走真实路由入口做回归验证。")
    seen_final = {a for info in grouped.values() for a in info["actions"]}
    for wanted in ("save_draft", "publish_now"):
        if wanted not in seen_final:
            alerts.append(f"- **缺少关键阶段抓包** 未捕获到标记为 action=`{wanted}` 的写请求，本次探测尚未覆盖该动作。")

    lines += ["", "## 风险告警", ""] + (alerts or ["- 无告警。"])
    return "\n".join(lines) + "\n"


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trace", type=Path, help=".jsonl（probe_kit 生成）或 .har 抓包文件路径")
    parser.add_argument("--methods", default="POST,PUT,PATCH,DELETE",
                        help="要汇总的 HTTP 方法列表（逗号分隔），填 ALL 表示全部（默认：POST,PUT,PATCH,DELETE）")
    args = parser.parse_args()
    if not args.trace.is_file():
        print(f"错误：未找到抓包文件：{args.trace}", file=sys.stderr)
        return 2
    methods = set() if args.methods.upper() == "ALL" else {m.strip().upper() for m in args.methods.split(",") if m.strip()}
    print(summarize(args.trace, methods), end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
