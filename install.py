#!/usr/bin/env python3
"""zero-rework 跨平台幂等安装、状态检查与卸载脚本（Windows / macOS / Linux，支持 Antigravity 与 OpenAI Codex）。

功能说明：
  1. 默认将 skills/zero-rework 安装到 Antigravity（~/.gemini/config/skills/zero-rework）
     与 OpenAI Codex（~/.agents/skills/zero-rework）；
  2. 增量初始化全局经验库（_config.json 深度合并新增别名，G*.json 默认不覆盖本机已有文件）；
  3. 增量合并 ~/.gemini/config/hooks.json 与 ~/.codex/hooks.json（保留已有其他钩子）；
  4. 支持 `--status` 一键核对版本号、双端文件一致性、Python 路径与未同步经验；
  5. 支持 `--uninstall` 干净卸载技能与钩子，同时保留本机积累的经验库数据。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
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


def resolve_global_python(python_exe: str | None = None) -> tuple[str, bool]:
    """解析用于全局钩子的 Python 路径：若当前处于虚拟环境则优先回退到基础系统 Python。"""
    if python_exe:
        return python_exe, False
    current = Path(sys.executable).resolve()
    in_venv = sys.prefix != sys.base_prefix or bool(os.environ.get("VIRTUAL_ENV"))
    if in_venv:
        base = Path(sys.base_prefix)
        candidates = (
            [base / "python.exe", base / "Scripts" / "python.exe"]
            if os.name == "nt"
            else [base / "bin" / "python3", base / "bin" / "python"]
        )
        for cand in candidates:
            if cand.is_file():
                return str(cand.resolve()), False
        return str(current), True
    return str(current), False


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


def _tree_hashes(root: Path) -> dict[str, str]:
    if not root.is_dir():
        return {}
    return {
        f.relative_to(root).as_posix(): hashlib.sha256(f.read_bytes()).hexdigest()
        for f in sorted(root.rglob("*"))
        if f.is_file() and "__pycache__" not in f.parts and f.suffix not in {".pyc", ".pyo"}
    }


def _read_version(skill_dir: Path) -> str:
    vf = skill_dir / "VERSION"
    return vf.read_text(encoding="utf-8").strip() if vf.is_file() else "unknown"


def _merge_global_config(src_cfg_path: Path, dst_cfg_path: Path) -> bool:
    """增量合并全局 _config.json：补齐仓库新增标签与信号词，保留本机已有自定义项。"""
    src = _load_json(src_cfg_path)
    if not dst_cfg_path.is_file():
        _save_json(dst_cfg_path, src)
        return True
    dst = _load_json(dst_cfg_path)
    before = json.dumps(dst, sort_keys=True, ensure_ascii=False)

    for dict_key in ("tag_aliases", "platform_aliases"):
        src_map = src.get(dict_key)
        if not isinstance(src_map, dict):
            continue
        dst_map = dst.setdefault(dict_key, {})
        if not isinstance(dst_map, dict):
            continue
        for k, vals in src_map.items():
            if not isinstance(vals, list):
                continue
            existing = dst_map.get(k)
            if isinstance(existing, list):
                dst_map[k] = list(dict.fromkeys([*existing, *vals]))
            elif k not in dst_map:
                dst_map[k] = list(vals)

    for list_key in ("rework_patterns", "troubleshoot_patterns"):
        src_list = src.get(list_key)
        if not isinstance(src_list, list):
            continue
        existing = dst.get(list_key)
        if isinstance(existing, list):
            dst[list_key] = list(dict.fromkeys([*existing, *src_list]))
        elif list_key not in dst:
            dst[list_key] = list(src_list)

    for k, v in src.items():
        if k not in dst:
            dst[k] = v

    changed = json.dumps(dst, sort_keys=True, ensure_ascii=False) != before
    if changed:
        _save_json(dst_cfg_path, dst)
    return changed


def _extract_python_from_command(command: str) -> str:
    text = command.strip()
    if text.startswith('""') and '"' in text[2:]:
        end = text.find('"', 2)
        return text[2:end]
    if text.startswith('"') and '"' in text[1:]:
        end = text.find('"', 1)
        return text[1:end]
    if text.startswith("'") and "'" in text[1:]:
        end = text.find("'", 1)
        return text[1:end]
    return text.split()[0] if text else ""


def install(
    *,
    home: Path | None = None,
    python_exe: str | None = None,
    run_audit: bool = True,
    update_lessons: bool = False,
) -> dict[str, Any]:
    """执行跨平台幂等安装，返回各步骤状态摘要。"""
    home_dir = (home or Path.home()).expanduser().resolve()
    py_exe, venv_warning = resolve_global_python(python_exe)
    print(f"[1/5] 使用本机 Python：{py_exe}")
    if venv_warning:
        print("      警告：当前在虚拟环境中运行且未能定位宿主系统 Python，若日后删除该 venv 钩子会失效。")

    agy_skill = home_dir / ".gemini" / "config" / "skills" / "zero-rework"
    codex_skill = home_dir / ".agents" / "skills" / "zero-rework"
    _copy_skill_tree(SRC_SKILL, agy_skill)
    _copy_skill_tree(SRC_SKILL, codex_skill)
    print(f"[2/5] 已安装技能目录（v{_read_version(SRC_SKILL)}）：\n      - Antigravity: {agy_skill}\n      - OpenAI Codex: {codex_skill}")

    global_lessons = home_dir / ".gemini" / "config" / "zero-rework-data" / "lessons"
    global_lessons.mkdir(parents=True, exist_ok=True)
    added, updated, kept = 0, 0, 0
    for src_file in sorted(SRC_DATA.glob("*.json")):
        dest = global_lessons / src_file.name
        if src_file.name == "_config.json":
            if _merge_global_config(src_file, dest):
                updated += 1
            else:
                kept += 1
        elif not dest.exists():
            shutil.copy2(src_file, dest)
            added += 1
        elif update_lessons:
            shutil.copy2(src_file, dest)
            updated += 1
        else:
            kept += 1
    print(f"[3/5] 全局经验库增量初始化完成：{global_lessons}（新增 {added}，更新 {updated}，保留已有 {kept}）")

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
        "version": _read_version(SRC_SKILL),
        "python": py_exe,
        "venv_warning": venv_warning,
        "agy_skill": str(agy_skill),
        "codex_skill": str(codex_skill),
        "global_lessons": str(global_lessons),
        "added": added,
        "updated": updated,
        "kept": kept,
        "codex_configured": codex_configured,
    }


def check_status(*, home: Path | None = None) -> dict[str, Any]:
    """检查当前仓库与本机双端技能同步状态、钩子健康度及未同步全局经验。"""
    home_dir = (home or Path.home()).expanduser().resolve()
    agy_skill = home_dir / ".gemini" / "config" / "skills" / "zero-rework"
    codex_skill = home_dir / ".agents" / "skills" / "zero-rework"
    repo_hashes = _tree_hashes(SRC_SKILL)
    agy_synced = _tree_hashes(agy_skill) == repo_hashes
    codex_synced = _tree_hashes(codex_skill) == repo_hashes

    agy_hooks = _load_json(home_dir / ".gemini" / "config" / "hooks.json")
    agy_hook_ok = "zero-rework" in agy_hooks
    codex_dir = home_dir / ".codex"
    codex_hooks = _load_json(codex_dir / "hooks.json")
    codex_hook_ok = any(
        "zero-rework" in json.dumps(item, ensure_ascii=False)
        for ev in ("UserPromptSubmit", "Stop")
        for item in codex_hooks.get("hooks", {}).get(ev, [])
    )

    hook_pythons: list[dict[str, Any]] = []
    if agy_hook_ok:
        for ev in ("PreInvocation", "Stop"):
            for item in agy_hooks.get("zero-rework", {}).get(ev, []):
                exe = _extract_python_from_command(str(item.get("command", "")))
                if exe:
                    hook_pythons.append({
                        "client": f"antigravity:{ev}",
                        "python": exe,
                        "exists": Path(exe).is_file() or bool(shutil.which(exe)),
                        "is_venv": bool(re.search(r"([\\/]\.?venv[\\/])", exe, re.I)),
                    })
    if codex_hook_ok:
        for ev in ("UserPromptSubmit", "Stop"):
            for item in codex_hooks.get("hooks", {}).get(ev, []):
                if "zero-rework" not in json.dumps(item, ensure_ascii=False):
                    continue
                for h in item.get("hooks", []):
                    exe = _extract_python_from_command(str(h.get("command", "")))
                    if exe:
                        hook_pythons.append({
                            "client": f"codex:{ev}",
                            "python": exe,
                            "exists": Path(exe).is_file() or bool(shutil.which(exe)),
                            "is_venv": bool(re.search(r"([\\/]\.?venv[\\/])", exe, re.I)),
                        })

    local_lessons_dir = home_dir / ".gemini" / "config" / "zero-rework-data" / "lessons"
    projects_dir = home_dir / ".gemini" / "config" / "zero-rework-data" / "projects"
    repo_g = {p.name for p in SRC_DATA.glob("G*.json")}
    local_g = {p.name for p in local_lessons_dir.glob("G*.json")} if local_lessons_dir.is_dir() else set()
    local_only_g = sorted(local_g - repo_g)
    missing_local_g = sorted(repo_g - local_g)
    project_count = len([d for d in projects_dir.iterdir() if d.is_dir()]) if projects_dir.is_dir() else 0

    err_log = Path(tempfile.gettempdir()) / "zero-rework-hook" / "last_error.log"
    hook_errors = err_log.read_text(encoding="utf-8", errors="replace").strip().splitlines() if err_log.is_file() else []

    status = {
        "repo_version": _read_version(SRC_SKILL),
        "agy_version": _read_version(agy_skill),
        "codex_version": _read_version(codex_skill),
        "agy_synced": agy_synced,
        "codex_synced": codex_synced,
        "agy_hook_ok": agy_hook_ok,
        "codex_dir_exists": codex_dir.is_dir(),
        "codex_hook_ok": codex_hook_ok,
        "hook_pythons": hook_pythons,
        "local_global_count": len(local_g),
        "repo_global_count": len(repo_g),
        "local_only_lessons": local_only_g,
        "missing_local_lessons": missing_local_g,
        "project_count": project_count,
        "hook_error_count": len(hook_errors),
    }

    print(f"zero-rework 状态检查（仓库版本 v{status['repo_version']}）")
    print(f"- Antigravity 技能：{'已同步' if agy_synced else '未同步/有差异'} (v{status['agy_version']}) -> {agy_skill}")
    print(f"- Codex 技能      ：{'已同步' if codex_synced else '未同步/有差异'} (v{status['codex_version']}) -> {codex_skill}")
    print(f"- Antigravity 钩子：{'已配置' if agy_hook_ok else '未配置'}")
    print(f"- Codex 钩子      ：{'已配置' if codex_hook_ok else ('未配置' if codex_dir.is_dir() else '未检测到 ~/.codex')}")
    for item in hook_pythons:
        warn = " [警告: 指向虚拟环境]" if item["is_venv"] else ""
        exists = "有效" if item["exists"] else "缺失"
        print(f"  * {item['client']} Python ({exists}{warn}): {item['python']}")
    print(f"- 全局经验库      ：本机 {len(local_g)} 条 / 仓库 {len(repo_g)} 条；项目私有库 {project_count} 个")
    if local_only_g:
        print(f"  * 本机尚未同步回仓库的新经验：{', '.join(local_only_g)}")
    if missing_local_g:
        print(f"  * 仓库新增但本机缺失的经验  ：{', '.join(missing_local_g)}")
    if hook_errors:
        print(f"- 钩子错误日志    ：共 {len(hook_errors)} 条，最新：{hook_errors[-1]}")
    else:
        print("- 钩子错误日志    ：无异常记录")
    return status


def uninstall(*, home: Path | None = None) -> dict[str, Any]:
    """卸载双端技能目录与生命周期钩子，保留本机经验库数据目录。"""
    home_dir = (home or Path.home()).expanduser().resolve()
    removed_dirs: list[str] = []
    for target in (
        home_dir / ".gemini" / "config" / "skills" / "zero-rework",
        home_dir / ".agents" / "skills" / "zero-rework",
    ):
        if target.exists():
            shutil.rmtree(target)
            removed_dirs.append(str(target))

    agy_hooks_path = home_dir / ".gemini" / "config" / "hooks.json"
    if agy_hooks_path.is_file():
        agy_hooks = _load_json(agy_hooks_path)
        if "zero-rework" in agy_hooks:
            agy_hooks.pop("zero-rework", None)
            _save_json(agy_hooks_path, agy_hooks)

    codex_hooks_path = home_dir / ".codex" / "hooks.json"
    if codex_hooks_path.is_file():
        codex_data = _load_json(codex_hooks_path)
        hooks_map = codex_data.get("hooks")
        if isinstance(hooks_map, dict):
            changed = False
            for ev in ("UserPromptSubmit", "Stop"):
                items = hooks_map.get(ev)
                if isinstance(items, list):
                    filtered = [i for i in items if "zero-rework" not in json.dumps(i, ensure_ascii=False)]
                    if len(filtered) != len(items):
                        hooks_map[ev] = filtered
                        changed = True
            if changed:
                _save_json(codex_hooks_path, codex_data)

    data_dir = home_dir / ".gemini" / "config" / "zero-rework-data"
    print(f"已完成 zero-rework 卸载（移除技能目录 {len(removed_dirs)} 个，并清理对应钩子）。")
    print(f"本机经验库数据已安全保留：{data_dir}")
    return {"removed_dirs": removed_dirs, "preserved_data_dir": str(data_dir)}


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="zero-rework 跨平台安装、状态检查与卸载脚本（Antigravity + OpenAI Codex）")
    parser.add_argument("--home", default="", help="可选：自定义用户主目录（默认当前系统用户目录）")
    parser.add_argument("--skip-audit", action="store_true", help="跳过安装后的 audit 自检")
    parser.add_argument("--update-lessons", action="store_true", help="用仓库 data/lessons/G*.json 覆盖更新本机同名基线经验")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--status", action="store_true", help="仅检查版本、双端同步状态、钩子健康度与未同步经验")
    mode.add_argument("--uninstall", action="store_true", help="卸载双端技能与钩子（保留经验库数据）")
    args = parser.parse_args(argv)
    home = Path(args.home) if args.home else None
    if args.status:
        check_status(home=home)
        return 0
    if args.uninstall:
        uninstall(home=home)
        return 0
    install(home=home, run_audit=not args.skip_audit, update_lessons=args.update_lessons)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
