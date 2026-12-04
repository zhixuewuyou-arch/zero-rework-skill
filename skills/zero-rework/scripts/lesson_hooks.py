"""zero-rework 双端生命周期钩子与工作区扫描模块（兼容 Antigravity 与 OpenAI Codex）。"""
from __future__ import annotations

import bisect
import datetime as dt
import json
import os
import re
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any, Callable

CODE_SUFFIXES = {
    ".py", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs",
    ".vue", ".svelte", ".go", ".rs", ".java", ".kt", ".cs", ".cpp", ".c",
}
EXCLUDED_SEGMENTS = {".agents", ".gemini", ".codex", "tests", "__tests__", "test", "docs", "node_modules", ".venv", "venv"}
SKIP_DIRS = {
    ".git", "node_modules", ".venv", "venv", "__pycache__", "dist", "build",
    ".next", "target", ".tox", ".mypy_cache", ".pytest_cache", ".idea", ".vscode",
}
CONTINUATION_REPLIES = {"继续", "接着做", "好的", "好", "ok", "continue", "go on", "proceed"}


def list_workspace_files(workspace: Path, changed_only: bool) -> list[str]:
    """列出工作区文件：Git 仓库优先调 git，非 Git 目录安全遍历源码并跳过依赖与构建产物目录。"""
    if not workspace.is_dir():
        return []
    if (workspace / ".git").exists():
        args = ["git", "-C", str(workspace), "status", "--porcelain"] if changed_only else \
            ["git", "-C", str(workspace), "ls-files", "-co", "--exclude-standard"]
        try:
            proc = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", timeout=20, check=False)
            if proc.returncode == 0:
                if not changed_only:
                    return [line.strip() for line in proc.stdout.splitlines() if line.strip()]
                return [
                    line[3:].strip().strip('"').split(" -> ")[-1]
                    for line in proc.stdout.splitlines()
                    if len(line) > 3
                ]
        except (OSError, subprocess.SubprocessError):
            pass
    # 非 Git 目录安全回退遍历（上限 3000 个文件，避免意外扫描超大目录）。
    results: list[str] = []
    for root, dirs, filenames in os.walk(workspace):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not d.startswith(".git")]
        for fname in filenames:
            try:
                results.append((Path(root) / fname).relative_to(workspace).as_posix())
            except ValueError:
                continue
            if len(results) >= 3000:
                return results
    return results


def scan_workspace_files(
    workspace: Path,
    lessons: list[dict[str, Any]],
    *,
    changed_only: bool,
    path_match: Callable[[str, str], bool],
) -> list[dict[str, Any]]:
    """遍历工作区源码文件并执行经验 detect 正则扫描（每文件最多读盘一次，支持 lesson-ok 行内豁免）。"""
    compiled: list[tuple[dict[str, Any], dict[str, Any], re.Pattern[str], tuple[str, ...]]] = []
    for lesson in lessons:
        for rule in lesson.get("detect", []):
            pats = tuple(rule.get("paths", ()))
            if not pats:
                continue
            compiled.append((lesson, rule, re.compile(rule["pattern"], re.M), pats))
    if not compiled:
        return []
    candidates = list_workspace_files(workspace, changed_only)
    findings: list[dict[str, Any]] = []
    for rel in candidates:
        active_rules = [
            (lesson, rule, regex)
            for lesson, rule, regex, pats in compiled
            if any(path_match(rel, pat) for pat in pats)
        ]
        if not active_rules:
            continue
        path = workspace / rel
        if not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        line_starts: list[int] | None = None
        lines: list[str] | None = None
        for lesson, rule, regex in active_rules:
            for match in regex.finditer(text):
                if line_starts is None:
                    line_starts = [0]
                    line_starts.extend(m.end() for m in re.finditer(r"\n", text))
                    lines = text.splitlines()
                line_no = bisect.bisect_right(line_starts, match.start())
                assert lines is not None
                window = " ".join(lines[max(0, line_no - 2):line_no + match.group(0).count("\n")])
                if f"lesson-ok: {lesson['id']}" in window:
                    continue
                findings.append({
                    "id": lesson["id"],
                    "severity": rule.get("severity", lesson["severity"]),
                    "file": rel,
                    "line": line_no,
                    "message": rule.get("message", lesson["rule"]),
                })
    return findings


def state_dir() -> Path:
    """返回存放各会话钩子状态的本机临时目录。"""
    folder = Path(tempfile.gettempdir()) / "zero-rework-hook"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def state_path(conversation: str) -> Path:
    """按会话 ID 生成安全的状态文件路径。"""
    safe = re.sub(r"[^A-Za-z0-9_-]", "_", conversation or "default")[:80]
    return state_dir() / f"{safe}.json"


def prune_stale_states(max_age_days: int = 14, *, force: bool = False) -> int:
    """按天节流清理临时状态目录中超过指定天数的过期会话 JSON 及残留 .tmp 文件。"""
    folder = state_dir()
    now = dt.datetime.now().timestamp()
    marker = folder / ".last_prune"
    if not force:
        try:
            if marker.is_file() and now - marker.stat().st_mtime < 86400:
                return 0
        except OSError:
            pass
    cutoff = now - max_age_days * 86400
    tmp_cutoff = now - 3600
    removed = 0
    for sfile in folder.glob("*.json"):
        try:
            if sfile.stat().st_mtime < cutoff:
                sfile.unlink(missing_ok=True)
                removed += 1
        except OSError:
            continue
    for tfile in folder.glob("*.tmp"):
        try:
            if tfile.stat().st_mtime < tmp_cutoff:
                tfile.unlink(missing_ok=True)
        except OSError:
            continue
    try:
        marker.write_text(str(int(now)), encoding="utf-8")
    except OSError:
        pass
    return removed


def _read_state(sfile: Path) -> dict[str, Any] | None:
    """读取会话状态 JSON；遇到 0 字节或损坏内容安全返回 None 触发自愈重建。"""
    if not sfile.is_file():
        return None
    try:
        raw = sfile.read_text(encoding="utf-8-sig", errors="replace").strip()
        if not raw:
            return None
        loaded = json.loads(raw)
        return loaded if isinstance(loaded, dict) else None
    except (OSError, ValueError):
        return None


def _write_state(sfile: Path, state: dict[str, Any]) -> None:
    """原子写入会话状态文件（先写同目录临时文件再 os.replace），防止并发或编码异常留下 0 字节损坏文件。"""
    sfile.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(state, ensure_ascii=False).encode("utf-8", errors="replace")
    tmp = sfile.parent / f".{sfile.name}.{os.getpid()}.{time.time_ns()}.tmp"
    try:
        tmp.write_bytes(payload)
        os.replace(tmp, sfile)
    finally:
        if tmp.exists():
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass


def log_hook_error(cmd: str, exc: BaseException) -> None:
    """将钩子未捕获异常追加记录到临时诊断日志，方便排查而不影响对话。"""
    try:
        log_file = state_dir() / "last_error.log"
        if log_file.is_file() and log_file.stat().st_size > 65_536:
            log_file.write_text("", encoding="utf-8")
        stamp = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
        line = f"[{stamp}] cmd={cmd} {type(exc).__name__}: {exc}\n"
        with log_file.open("a", encoding="utf-8") as fh:
            fh.write(line)
    except OSError:
        return


def is_production_code(rel: str) -> bool:
    """跨项目判断相对路径是否属于业务或适配源码（排除测试、文档与配置目录）。"""
    norm = rel.replace("\\", "/").lstrip("/")
    parts = [p for p in norm.split("/") if p]
    if not parts or any(seg in EXCLUDED_SEGMENTS for seg in parts[:-1]):
        return False
    name = parts[-1]
    if Path(name).suffix.lower() not in CODE_SUFFIXES:
        return False
    lower = name.lower()
    return not (
        lower.startswith("test_")
        or lower.endswith(("_test.py", "_test.go"))
        or ".test." in lower
        or ".spec." in lower
    )


def code_sigs(workspace: Path, candidate_files: set[str]) -> dict[str, list[int]]:
    """计算工作区内候选业务源码文件的指纹（修改纳秒时间戳 + 字节数）。"""
    if not workspace.is_dir():
        return {}
    sigs: dict[str, list[int]] = {}
    for rel in sorted(candidate_files):
        if not is_production_code(rel):
            continue
        fp = workspace / rel
        try:
            sigs[rel] = [fp.stat().st_mtime_ns, fp.stat().st_size] if fp.is_file() else [-1, -1]
        except OSError:
            continue
    return sigs


def lesson_sigs(dirs: list[Path]) -> dict[str, list[int]]:
    """合并计算全局 G### 与当前项目 P### 经验档案指纹，用于识别本轮是否已归档经验。"""
    sigs: dict[str, list[int]] = {}
    for folder in dirs:
        if not folder.is_dir():
            continue
        prefix = str(folder.resolve())
        for fp in sorted(folder.glob("[GP][0-9][0-9][0-9]*.json")):
            try:
                st = fp.stat()
                sigs[f"{prefix}:{fp.name}"] = [st.st_mtime_ns, st.st_size]
            except OSError:
                continue
    return sigs


def _detect_client(event: dict[str, Any], explicit: str = "auto") -> str:
    """自动识别钩子来源客户端（antigravity 或 codex）。"""
    if explicit in ("antigravity", "codex"):
        return explicit
    codex_keys = ("prompt", "session_id", "stop_hook_active", "last_assistant_message", "hook_event_name")
    agy_keys = ("lastUserInput", "workspacePaths", "conversationId", "terminationReason", "fullyIdle", "hookEventName")
    if any(k in event for k in codex_keys) and not any(k in event for k in agy_keys):
        return "codex"
    return "antigravity"


def _event_workspace(event: dict[str, Any], resolve_ws: Callable[[str | None], Path]) -> Path:
    paths = event.get("workspacePaths") or []
    return resolve_ws(paths[0] if paths else event.get("cwd"))


def _event_text(event: dict[str, Any]) -> str:
    return str(event.get("lastUserInput") if "lastUserInput" in event else (event.get("prompt") or ""))


def _event_conv_id(event: dict[str, Any], workspace: Path) -> str:
    raw = event.get("conversationId") or event.get("session_id")
    return str(raw) if raw else f"ws_{workspace.name}"


def _matches_any(text: str, patterns: list[str]) -> bool:
    if not text:
        return False
    low = text.lower()
    for p in patterns:
        if not p:
            continue
        try:
            if re.search(p, text, re.I):
                return True
        except re.error:
            if p.lower() in low:
                return True
    return False


def _init_state(workspace: Path, changed: set[str], ldirs: list[Path]) -> dict[str, Any]:
    sigs = code_sigs(workspace, changed)
    return {
        "workspace": str(workspace),
        "shown": [],
        "recalled_text": "",
        "recalled_paths": [],
        "baseline_sigs": sigs,
        "last_seen_input": "",
        "last_rework_input": "",
        "had_troubleshoot": False,
        "troubleshoot_carry": 0,
        "stop_reminded": False,
        "matched_learned": [],
        "closed_code_sigs": sigs,
        "closed_lesson_sigs": lesson_sigs(ldirs),
    }


def pre_invocation_payload(
    stdin_text: str,
    *,
    client: str = "auto",
    script_path: Path,
    resolve_ws: Callable[[str | None], Path],
    lesson_dirs_fn: Callable[[Path], list[Path]],
    config_fn: Callable[[Path], dict[str, Any]],
    list_files_fn: Callable[[Path, bool], list[str]],
    recall_fn: Callable[..., list[dict[str, Any]]],
    brief_fn: Callable[[dict[str, Any]], str],
) -> dict[str, Any]:
    """前置召回钩子：兼容 Antigravity（PreInvocation）与 OpenAI Codex（UserPromptSubmit）。"""
    cleaned_stdin = stdin_text.lstrip("\ufeff").strip()
    event = json.loads(cleaned_stdin) if cleaned_stdin else {}
    prune_stale_states()
    target_client = _detect_client(event, client)
    workspace = _event_workspace(event, resolve_ws)
    config, ldirs = config_fn(workspace), lesson_dirs_fn(workspace)
    text = _event_text(event)
    sfile = state_path(_event_conv_id(event, workspace))
    state = _read_state(sfile)
    state_was_none = state is None
    now = dt.datetime.now().timestamp()
    text_changed = bool(text) and text != state.get("recalled_text", "") if state is not None else bool(text)
    is_continuation = text.strip().lower() in CONTINUATION_REPLIES
    new_non_cont_turn = state_was_none or (text != state.get("last_seen_input", "") and not is_continuation)
    # 文件扫描节流：首次与新用户输入必扫，回合内重复触发间隔 15 秒扫描。
    ran_scan = state_was_none or new_non_cont_turn or text_changed or now - float(state.get("scan_ts", 0)) >= 15
    changed = set(list_files_fn(workspace, True)) if (ran_scan and workspace.is_dir()) else set()
    if state is None:
        state = _init_state(workspace, changed, ldirs)
    if ran_scan:
        state["scan_ts"] = now

    rework = _matches_any(text, config.get("rework_patterns", []))
    troubleshoot = rework or _matches_any(text, config.get("troubleshoot_patterns", []))
    learned_map = config.get("learned_patterns") or {}
    matched_learned = [p for p in learned_map if p and _matches_any(text, [re.escape(p)])]
    # 收到新一轮非简短承接的用户输入时，保留最多 2 轮排障惯性（避免“先查原因再动手”丢状态）。
    if text != state.get("last_seen_input", ""):
        state["stop_reminded"] = False
        if troubleshoot:
            state["had_troubleshoot"] = True
            state["troubleshoot_carry"] = 2
            if matched_learned:
                state["matched_learned"] = list(dict.fromkeys([*(state.get("matched_learned") or []), *matched_learned]))
        elif not is_continuation:
            carry = int(state.get("troubleshoot_carry", 0) or 0)
            if state.get("had_troubleshoot") and carry > 0:
                state["troubleshoot_carry"] = carry - 1
            else:
                state["had_troubleshoot"] = False
                state["troubleshoot_carry"] = 0
                state["matched_learned"] = []
        state["last_seen_input"] = text

    cur_sigs = code_sigs(workspace, changed) if ran_scan else {}
    if new_non_cont_turn and ran_scan:
        state["baseline_sigs"] = cur_sigs
        state["closed_code_sigs"] = cur_sigs
        state["recalled_paths"] = []

    base_sigs = state.get("baseline_sigs", {})
    recalled_paths = set(state.get("recalled_paths", []))
    fresh_paths = sorted(
        rel for rel, sig in cur_sigs.items() if base_sigs.get(rel) != sig and rel not in recalled_paths
    ) if (ran_scan and not new_non_cont_turn) else []
    lessons = recall_fn(
        workspace=workspace,
        text=text if text_changed else "",
        paths=fresh_paths,
        limit=int(config.get("max_inject", 6)),
        exclude=set(state.get("shown", [])),
    ) if (text_changed or fresh_paths) else []
    if text_changed:
        state["recalled_text"] = text
    if fresh_paths:
        state["recalled_paths"] = sorted(recalled_paths | set(fresh_paths))

    parts: list[str] = []
    if lessons:
        parts.append(
            f"zero-rework 历史经验提醒：以下经验与当前任务匹配，动工前请逐条落实；若某条不适用请说明原因。"
            f"查看详情：`python \"{script_path}\" show <编号>`。"
        )
        parts += [brief_fn(lesson) for lesson in lessons]
        state["shown"] = list(dict.fromkeys([*state.get("shown", []), *(lesson["id"] for lesson in lessons)]))
    if rework and text != state.get("last_rework_input", ""):
        parts.append(
            "zero-rework 返工止损提醒：检测到问题重复出现或仍未解决，请立即切换至 Workflow B"
            "（两振止损：先停手、一句话定性上次漏测原因、实测故障边界、按类根治）。"
            f"交付前务必归档：已知经验复发运行 `python \"{script_path}\" hit <编号>`，"
            f"新规律运行 `python \"{script_path}\" add --layer global|project --workspace \"{workspace}\" ...`。"
        )
        state["last_rework_input"] = text
    _write_state(sfile, state)
    if not parts:
        return {}
    joined = "\n".join(parts)
    if target_client == "codex":
        return {"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": joined}}
    return {"injectSteps": [{"systemMessage": {"systemMessage": joined}}]}


def stop_payload(
    stdin_text: str,
    *,
    client: str = "auto",
    script_path: Path,
    resolve_ws: Callable[[str | None], Path],
    lesson_dirs_fn: Callable[[Path], list[Path]],
    config_fn: Callable[[Path], dict[str, Any]],
    list_files_fn: Callable[[Path, bool], list[str]],
) -> dict[str, Any]:
    """回合结束钩子：兼容 Antigravity（continue）与 OpenAI Codex（block），仅排障改代码未归档时提醒一次。"""
    cleaned_stdin = stdin_text.lstrip("\ufeff").strip()
    event = json.loads(cleaned_stdin) if cleaned_stdin else {}
    prune_stale_states()
    target_client = _detect_client(event, client)
    if target_client == "codex":
        if event.get("stop_hook_active", False):
            return {}
    else:
        if (
            event.get("terminationReason") != "NO_TOOL_CALL"
            or not event.get("fullyIdle", True)
            or event.get("continuationActive", False)
        ):
            return {}
    workspace = _event_workspace(event, resolve_ws)
    if not workspace.is_dir():
        return {}
    ldirs, config = lesson_dirs_fn(workspace), config_fn(workspace)
    text = _event_text(event)
    sfile = state_path(_event_conv_id(event, workspace))
    state = _read_state(sfile) or _init_state(workspace, set(), ldirs)
    if _matches_any(text, [*config.get("rework_patterns", []), *config.get("troubleshoot_patterns", [])]):
        state["had_troubleshoot"] = True
    cur_code = code_sigs(workspace, set(list_files_fn(workspace, True)))
    cur_lessons = lesson_sigs(ldirs)
    prev_code = state.get("closed_code_sigs", {})
    edited = [rel for rel, sig in cur_code.items() if prev_code.get(rel) != sig]
    lessons_touched = cur_lessons != state.get("closed_lesson_sigs", {})
    state["closed_code_sigs"] = cur_code
    state["closed_lesson_sigs"] = cur_lessons
    should_remind = bool(state.get("had_troubleshoot") and edited and not lessons_touched)
    if lessons_touched or should_remind:
        state["had_troubleshoot"] = False
        state["troubleshoot_carry"] = 0
        if should_remind:
            state["stop_reminded"] = True
        if lessons_touched:
            state["matched_learned"] = []
            state["stop_reminded"] = False
    _write_state(sfile, state)
    if not should_remind:
        return {}
    preview = ", ".join(edited[:4]) + (" ..." if len(edited) > 4 else "")
    reason = (
        f"zero-rework 排障收尾复盘：本次排障修改了代码 ({preview})，结束前请按双层规则完成一次经验归档：\n"
        f"1. 跨项目还会遇到的框架/浏览器/协议/单测共性陷阱 → 运行 `python \"{script_path}\" add --layer global ...`；\n"
        f"2. 绑定当前项目或特定外部站点的私有陷阱 → 运行 `python \"{script_path}\" add --layer project --workspace \"{workspace}\" ...`；\n"
        f"3. 已知经验复发 → 运行 `python \"{script_path}\" hit <编号>`；若仅为普通修复无复用陷阱 → 运行 `python \"{script_path}\" noop --workspace \"{workspace}\" --reason \"...\"`。\n"
        "完成后再向用户输出最终总结。"
    )
    decision = "block" if target_client == "codex" else "continue"
    return {"decision": decision, "reason": reason}


def _select_workspace_sessions(workspace: Path, conversation: str = "") -> list[tuple[float, Path, dict[str, Any]]]:
    """筛选属于目标工作区的最近活跃会话状态文件列表。"""
    target_ws = os.path.normcase(str(workspace.resolve()))
    prune_stale_states()
    candidates: list[tuple[float, Path, dict[str, Any]]] = []
    files = [state_path(conversation)] if conversation else list(state_dir().glob("*.json"))
    for sfile in files:
        state = _read_state(sfile)
        if state is None:
            continue
        if state.get("workspace") and os.path.normcase(str(state["workspace"])) != target_ws:
            continue
        try:
            mtime = sfile.stat().st_mtime
        except OSError:
            mtime = 0.0
        candidates.append((mtime, sfile, state))
    if not candidates:
        return []
    if not conversation:
        recent_cutoff = dt.datetime.now().timestamp() - 600
        recent = [item for item in candidates if item[0] >= recent_cutoff]
        candidates = recent or [max(candidates, key=lambda item: item[0])]
    return candidates


def settle_active_session(workspace: Path, conversation: str = "") -> dict[str, Any] | None:
    """读取最近活跃会话的排障上下文并复位临时标记，供 add/hit 结算动态词表。"""
    candidates = _select_workspace_sessions(workspace, conversation)
    if not candidates:
        return None
    _mtime, sfile, state = max(candidates, key=lambda item: item[0])
    snapshot = {
        "last_seen_input": state.get("last_seen_input", ""),
        "had_troubleshoot": bool(state.get("had_troubleshoot") or state.get("stop_reminded")),
        "matched_learned": list(state.get("matched_learned") or []),
    }
    state["had_troubleshoot"] = False
    state["troubleshoot_carry"] = 0
    state["stop_reminded"] = False
    state["matched_learned"] = []
    _write_state(sfile, state)
    return snapshot


def mark_noop(
    reason: str,
    *,
    workspace: Path,
    lesson_dirs_fn: Callable[[Path], list[Path]],
    list_files_fn: Callable[[Path, bool], list[str]],
    conversation: str = "",
    matched_out: list[str] | None = None,
) -> int:
    """标记指定会话或当前工作区最近活跃会话已完成复盘，避免一刀切销账并行会话。"""
    changed = set(list_files_fn(workspace, True)) if workspace.is_dir() else set()
    cur_code = code_sigs(workspace, changed)
    cur_lessons = lesson_sigs(lesson_dirs_fn(workspace))
    candidates = _select_workspace_sessions(workspace, conversation)
    if not candidates:
        return 0
    updated = 0
    for _mtime, sfile, state in candidates:
        if matched_out is not None:
            matched_out.extend(str(x) for x in (state.get("matched_learned") or []) if isinstance(x, str))
        state["closed_code_sigs"] = cur_code
        state["closed_lesson_sigs"] = cur_lessons
        state["had_troubleshoot"] = False
        state["troubleshoot_carry"] = 0
        state["stop_reminded"] = False
        state["matched_learned"] = []
        state["last_noop"] = reason
        _write_state(sfile, state)
        updated += 1
    return updated
