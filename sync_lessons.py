#!/usr/bin/env python3
"""将本机全局共性经验库（G###-*.json 与全局 _config.json）增量同步回本仓库 data/lessons/。

安全边界：仅同步全局共性经验，绝不同步 projects/*/P### 项目私有经验。
"""
from __future__ import annotations

import argparse
import hashlib
import shutil
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def sync_lessons(*, home: Path | None = None, dst_data: Path | None = None) -> list[str]:
    """将本机全局 G### 经验同步回仓库 data/lessons/，返回有变更的文件名列表。"""
    home_dir = (home or Path.home()).expanduser().resolve()
    src_data = home_dir / ".gemini" / "config" / "zero-rework-data" / "lessons"
    target_dir = (dst_data or (REPO_ROOT / "data" / "lessons")).resolve()
    if not src_data.is_dir():
        raise SystemExit(f"本机尚未初始化全局经验目录：{src_data}，请先运行 python install.py")

    target_dir.mkdir(parents=True, exist_ok=True)
    synced: list[str] = []
    candidates = [*sorted(src_data.glob("G*.json")), *( [src_data / "_config.json"] if (src_data / "_config.json").is_file() else [] )]
    for src_file in candidates:
        dst_file = target_dir / src_file.name
        if not dst_file.is_file() or _sha256(src_file) != _sha256(dst_file):
            shutil.copy2(src_file, dst_file)
            print(f"已同步全局经验：{src_file.name}")
            synced.append(src_file.name)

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
    args = parser.parse_args(argv)
    sync_lessons(home=Path(args.home) if args.home else None)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
