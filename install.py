#!/usr/bin/env python3
"""zero-rework 跨平台幂等一键安装脚本（兼容 Windows / macOS / Linux，同时支持 Antigravity 与 OpenAI Codex）。

功能说明：
  1. 将 skills/zero-rework 安装到 Antigravity（~/.gemini/config/skills/zero-rework）
     与 OpenAI Codex（~/.agents/skills/zero-rework）；
  2. 增量初始化 ~/.gemini/config/zero-rework-data/lessons/（仅补齐缺失文件，绝不覆盖本机已有经验）；
  3. 增量合并 ~/.gemini/config/hooks.json（Antigravity PreInvocation / Stop，保留其他已有钩子）；
  4. 若检测到 ~/.codex 目录存在，自动增量合并 ~/.codex/hooks.json（Codex UserPromptSubmit / Stop）；
  5. 安装完成后自动执行 lessons.py audit 自检。
"""
from __future__ import annotations

import argparse
import json
import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent
SRC_SKILL = REPO_ROOT / "skills" / "zero-rework"
SRC_DATA = REPO_ROOT / "data" / "lessons"


def format_hook_command(python_exe: str, script_path: Path, subcmd: str, client: str, *, is_windows: bool | None = None) -> str:
    """按操作系统生成安全的生命周期钩子命令串（兼容 Windows cmd /c 与 POSIX sh -c）。"""
    win = (os.name == "nt") if is_windows is None else is_windows
    script = str(script_path)
    if win:
        # Windows cmd /c 遇到多对双引号会剥离首尾引号：无空格直接裸写，含空格在最外层补包一对双引号。
        if " " not in python_exe and " " not in script:
            return f"{python_exe} {script} {subcmd} --client {client}"
        return f'""{python_exe}" "{script}" {subcmd} --client {client}"'
    return f"{shlex.quote(python_exe)} {shlex.quote(script)} {subcmd} --client {client}"


def _load_json(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    raw = path.read_text(encoding="utf-8-sig").strip()
    if not raw:
        return {}
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError(f"配置文件顶层必须为 JSON 对象：{path}")
    return data


def _save_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _copy_skill_tree(src: Path, dst: Path) -> None:
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(src, dst, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo"))


def install(*, home: Path | None = None, python_exe: str | None = None, run_audit: bool = True) -> dict[str, Any]:
    """执行跨平台幂等安装，返回各步骤状态摘要。"""
    home_dir = (home or Path.home()).expanduser().resolve()
    py_exe = python_exe or str(Path(sys.executable).resolve())
    print(f"[1/5] 使用本机 Python：{py_exe}")

    agy_skill = home_dir / ".gemini" / "config" / "skills" / "zero-rework"
    codex_skill = home_dir / ".agents" / "skills" / "zero-rework"
    _copy_skill_tree(SRC_SKILL, agy_skill)
    _copy_skill_tree(SRC_SKILL, codex_skill)
    print(f"[2/5] 已安装技能目录：\n      - Antigravity: {agy_skill}\n      - OpenAI Codex: {codex_skill}")

    global_lessons = home_dir / ".gemini" / "config" / "zero-rework-data" / "lessons"
    global_lessons.mkdir(parents=True, exist_ok=True)
    added, kept = 0, 0
    for src_file in sorted(SRC_DATA.glob("*.json")):
        dest = global_lessons / src_file.name
        if not dest.exists():
            shutil.copy2(src_file, dest)
            added += 1
        else:
            kept += 1
    print(f"[3/5] 全局经验库增量初始化完成：{global_lessons}（新增 {added} 个，保留已有 {kept} 个）")

    agy_script = agy_skill / "scripts" / "lessons.py"
    agy_hooks_path = home_dir / ".gemini" / "config" / "hooks.json"
    agy_hooks = _load_json(agy_hooks_path)
    agy_hooks["zero-rework"] = {
        "PreInvocation": [{"type": "command", "command": format_hook_command(py_exe, agy_script, "hook", "antigravity"), "timeout": 8}],
        "Stop": [{"type": "command", "command": format_hook_command(py_exe, agy_script, "stop-hook", "antigravity"), "timeout": 8}],
    }
    _save_json(agy_hooks_path, agy_hooks)
    print(f"[4/5] 已增量合并 Antigravity 钩子：{agy_hooks_path}")

    codex_dir = home_dir / ".codex"
    codex_hooks_path = codex_dir / "hooks.json"
    codex_configured = False
    if codex_dir.is_dir():
        codex_script = codex_skill / "scripts" / "lessons.py"
        codex_data = _load_json(codex_hooks_path)
        hooks_map = codex_data.setdefault("hooks", {})
        for event_name, subcmd in (("UserPromptSubmit", "hook"), ("Stop", "stop-hook")):
            entries = [
                item for item in hooks_map.get(event_name, [])
                if "zero-rework" not in json.dumps(item, ensure_ascii=False)
            ]
            entries.append({
                "hooks": [{
                    "type": "command",
                    "command": format_hook_command(py_exe, codex_script, subcmd, "codex"),
                    "timeout": 8,
                }],
            })
            hooks_map[event_name] = entries
        _save_json(codex_hooks_path, codex_data)
        codex_configured = True
        print(f"[5/5] 已检测到 .codex 目录并增量合并 Codex 钩子：{codex_hooks_path}")
    else:
        print("[5/5] 未检测到 ~/.codex 目录，跳过 Codex 钩子配置。")

    if run_audit:
        print("\n运行安装后自检（audit）...")
        env = {**os.environ, "ZERO_REWORK_DATA_DIR": str(home_dir / ".gemini" / "config" / "zero-rework-data")}
        proc = subprocess.run(
            [py_exe, str(agy_script), "audit", "--workspace", str(REPO_ROOT)],
            env=env,
            check=False,
        )
        if proc.returncode != 0:
            raise SystemExit(proc.returncode)
        print("安装全部完成！在任意项目中新开或重启 Antigravity / Codex 对话即可生效。")

    return {
        "python": py_exe,
        "agy_skill": str(agy_skill),
        "codex_skill": str(codex_skill),
        "global_lessons": str(global_lessons),
        "added": added,
        "kept": kept,
        "codex_configured": codex_configured,
    }


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="zero-rework 跨平台一键安装脚本（Antigravity + OpenAI Codex）")
    parser.add_argument("--home", default="", help="可选：自定义用户主目录（默认当前系统用户目录）")
    parser.add_argument("--skip-audit", action="store_true", help="跳过安装后的 audit 自检")
    args = parser.parse_args(argv)
    install(home=Path(args.home) if args.home else None, run_audit=not args.skip_audit)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
