#!/usr/bin/env python3
"""将本机全局共性经验库（G###-*.json 与全局 _config.json）增量同步回本仓库 data/lessons/。

安全边界：仅同步全局共性经验，绝不同步 projects/*/P### 项目私有经验。
"""
from __future__ import annotations

import argparse
import hashlib
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _lesson_num_id(filename: str) -> str | None:
    m = re.match(r"^(G\d+)", filename)
    return m.group(1) if m else None


def sync_lessons(
    *,
    home: Path | None = None,
    dst_data: Path | None = None,
    force: bool = False,
    run_audit: bool | None = None,
) -> list[str]:
    """将本机全局 G### 经验同步回仓库 data/lessons/，返回有变更的文件名列表。"""
    should_audit = (dst_data is None) if run_audit is None else run_audit
    home_dir = (home or Path.home()).expanduser().resolve()
    src_data = home_dir / ".gemini" / "config" / "zero-rework-data" / "lessons"
    target_dir = (dst_data or (REPO_ROOT / "data" / "lessons")).resolve()
    if not src_data.is_dir():
        raise SystemExit(f"本机尚未初始化全局经验目录：{src_data}，请先运行 python install.py")

    target_dir.mkdir(parents=True, exist_ok=True)
    existing_by_id: dict[str, Path] = {}
    for fp in target_dir.glob("G*.json"):
        gid = _lesson_num_id(fp.name)
        if gid:
            existing_by_id[gid] = fp

    synced: list[str] = []
    candidates = [*sorted(src_data.glob("G*.json")), *([src_data / "_config.json"] if (src_data / "_config.json").is_file() else [])]
    for src_file in candidates:
        gid = _lesson_num_id(src_file.name)
        if gid and gid in existing_by_id and existing_by_id[gid].name != src_file.name:
            conflict = existing_by_id[gid]
            if not force:
                raise SystemExit(
                    f"检测到同编号不同文件名冲突：{gid} 在仓库中为 {conflict.name}，"
                    f"在本机为 {src_file.name}。请先调整编号，或使用 --force 覆盖替换。"
                )
            conflict.unlink()

        dst_file = target_dir / src_file.name
        if not dst_file.is_file() or _sha256(src_file) != _sha256(dst_file):
            shutil.copy2(src_file, dst_file)
            print(f"已同步全局经验：{src_file.name}")
            synced.append(src_file.name)

    if should_audit:
        lessons_script = REPO_ROOT / "skills" / "zero-rework" / "scripts" / "lessons.py"
        if lessons_script.is_file():
            env = {**os.environ, "ZERO_REWORK_GLOBAL_DIR": str(target_dir)}
            env.pop("ZERO_REWORK_DATA_DIR", None)
            proc = subprocess.run(
                [sys.executable, str(lessons_script), "audit", "--workspace", str(REPO_ROOT)],
                env=env,
                check=False,
            )
            if proc.returncode != 0:
                raise SystemExit(proc.returncode)

    if not synced:
        print("仓库 data/lessons/ 已与本机全局共性经验库完全一致，无新增变更。")
    else:
        print(f"\n共同步 {len(synced)} 个文件回仓库（私有项目经验 projects/* 未同步，安全隔离）。")
        if (REPO_ROOT / ".git").exists() and target_dir == (REPO_ROOT / "data" / "lessons").resolve():
            out = subprocess.run(["git", "-C", str(REPO_ROOT), "status", "--short"], capture_output=True, text=True, encoding="utf-8", check=False).stdout
            if out.strip():
                print("当前仓库变更状态：\n" + out.strip())
            print("确认无误后可执行：git add data/lessons && git commit -m \"同步新增全局共性经验\" && git push")
    return synced


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="将本机新沉淀的全局共性经验 G### 同步回本仓库 data/lessons/")
    parser.add_argument("--home", default="", help="可选：自定义用户主目录（默认当前系统用户目录）")
    parser.add_argument("--force", action="store_true", help="同编号不同文件名冲突时强制覆盖旧文件")
    parser.add_argument("--skip-audit", action="store_true", help="跳过同步后的 lessons.py audit 校验")
    args = parser.parse_args(argv)
    sync_lessons(home=Path(args.home) if args.home else None, force=args.force, run_audit=not args.skip_audit)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
