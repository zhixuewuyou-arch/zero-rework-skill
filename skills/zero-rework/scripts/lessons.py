#!/usr/bin/env python3
"""zero-rework 跨项目双层经验库管理工具（全局共性 G### + 项目私有 P###，零污染业务仓库）。

子命令说明：
  recall     按技术栈标签、领域、拟修改文件路径或任务描述召回匹配的全局与当前项目经验。
  show       打印指定编号（G### 或 P###）经验的完整详情。
  list       单行简要列出全局及当前项目的全部经验条目。
  scan       对当前工作区执行静态正则检查（兼容 Git 仓库与普通文件夹）。
  add        新增经验档案（支持 --layer auto|global|project 自动或手动分层，并拦截疑似重复项）。
  hit        记录已知经验再次复发，并在需要升级防线时输出提醒。
  noop       标记当前工作区代码改动已复盘且无新增可复用陷阱，免除收尾钩子追问。
  audit      合并校验全局 G### 与当前项目 P### 档案结构、正则及项目内关联单测引用。
  evolve     查看、从漏网样本提炼、屏蔽或晋升项目动态排障词表（v1.3.0）。
  hook       前置召回钩子入口（兼容 Antigravity PreInvocation 与 OpenAI Codex UserPromptSubmit）。
  stop-hook  回合结束钩子入口（兼容 Antigravity Stop 与 OpenAI Codex Stop，异常静默返回 {}）。

数据存放位置（均位于本机全局目录，不向任何业务仓库写文件）：
  - 全局共性经验：$HOME/.gemini/config/zero-rework-data/lessons/
  - 项目私有经验：$HOME/.gemini/config/zero-rework-data/projects/<项目名>/lessons/
  （测试可通过 ZERO_REWORK_DATA_DIR 环境变量重定向整个数据根目录）
"""
from __future__ import annotations

import argparse
import datetime as dt
import fnmatch
from functools import lru_cache
import json
import os
import re
import sys
import tempfile  # 保留供单测重定向钩子临时状态目录
from pathlib import Path, PurePosixPath
from typing import Any

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))
import lesson_adaptive  # noqa: E402
import lesson_hooks  # noqa: E402
from lesson_hooks import list_workspace_files  # noqa: E402

REQUIRED = ("id", "title", "status", "severity", "scope", "rule", "symptom", "root_cause", "enforcement",
            "occurrences", "last_verified")
SEVERITY = {"info": 0, "warn": 1, "error": 2}
LEVELS = ("code", "test", "check", "checklist", "note")
STALE_DAYS = 120


def _today() -> str:
    return dt.date.today().isoformat()


def global_data_root() -> Path:
    """返回本机 zero-rework 数据根目录（默认 $HOME/.gemini/config/zero-rework-data）。"""
    data_override = os.environ.get("ZERO_REWORK_DATA_DIR", "").strip()
    if data_override:
        return Path(data_override).expanduser().resolve()
    legacy_override = os.environ.get("ZERO_REWORK_GLOBAL_DIR", "").strip()
    if legacy_override:
        return Path(legacy_override).expanduser().resolve().parent
    return (Path.home() / ".gemini" / "config" / "zero-rework-data").resolve()


def global_lessons_dir() -> Path:
    override = os.environ.get("ZERO_REWORK_GLOBAL_DIR", "").strip()
    return Path(override).expanduser().resolve() if override else (global_data_root() / "lessons")


def resolve_workspace(explicit: str | Path | None = None) -> Path:
    """动态识别当前项目根目录：优先取显式参数/钩子路径，否则从 cwd 向上查找 .git，最后回退 cwd。"""
    if explicit:
        try:
            return Path(explicit).expanduser().resolve()
        except OSError:
            return Path.cwd().resolve()
    cur = Path.cwd().resolve()
    for candidate in (cur, *cur.parents):
        if (candidate / ".git").exists():
            return candidate
    return cur


def project_key(workspace: Path) -> str:
    """将工作区目录名转换为安全的项目目录键名。"""
    safe = re.sub(r"[^A-Za-z0-9._\u4e00-\u9fff-]", "_", workspace.name).strip("._")
    return safe or "default"


def project_lessons_dir(workspace: Path) -> Path:
    """返回当前工作区对应的外置项目私有经验目录（不污染业务仓库）。"""
    return global_data_root() / "projects" / project_key(workspace) / "lessons"


def active_lesson_dirs(workspace: Path) -> list[Path]:
    dirs = [global_lessons_dir()]
    proj = project_lessons_dir(workspace)
    if proj.is_dir() and proj.resolve() != dirs[0]:
        dirs.append(proj)
    return dirs


def _read_json(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _merge_aliases(cfg: dict[str, Any]) -> dict[str, list[str]]:
    merged: dict[str, list[str]] = {}
    for key in ("tag_aliases", "platform_aliases"):
        src = cfg.get(key)
        if isinstance(src, dict):
            for k, v in src.items():
                if isinstance(v, list):
                    merged.setdefault(k, []).extend(v)
    return merged


def load_config(workspace: Path) -> dict[str, Any]:
    """合并全局配置与当前项目（若有）的别名、静态基线及动态信号词配置。"""
    gcfg, pcfg = _read_json(global_lessons_dir() / "_config.json"), _read_json(project_lessons_dir(workspace) / "_config.json")
    tag_aliases, proj_aliases = _merge_aliases(gcfg), _merge_aliases(pcfg)
    for k, vals in proj_aliases.items():
        tag_aliases.setdefault(k, []).extend(vals)
    learned = lesson_adaptive.active_learned_patterns(pcfg)
    learned_rework = [k for k, v in learned.items() if v.get("kind") == "rework"]
    learned_trouble = [k for k, v in learned.items() if v.get("kind") != "rework"]
    return {
        "tag_aliases": tag_aliases,
        "project_aliases": proj_aliases,
        "rework_patterns": list(dict.fromkeys([*gcfg.get("rework_patterns", []), *pcfg.get("rework_patterns", []), *learned_rework])),
        "troubleshoot_patterns": list(dict.fromkeys([*gcfg.get("troubleshoot_patterns", []), *pcfg.get("troubleshoot_patterns", []), *learned_trouble])),
        "learned_patterns": learned,
        "suppressed_patterns": list(pcfg.get("suppressed_patterns") or []),
        "max_inject": int(pcfg.get("max_inject") or gcfg.get("max_inject") or 6),
    }


def load_lessons(workspace: Path, *, include_inactive: bool = False) -> list[dict[str, Any]]:
    """合并加载全局 G### 与当前项目（若存在）P### 经验。"""
    lessons: list[dict[str, Any]] = []
    seen_dirs: set[Path] = set()
    for layer, folder, pattern in (("global", global_lessons_dir(), "G*.json"),
                                   ("project", project_lessons_dir(workspace), "P*.json")):
        if not folder.is_dir() or folder.resolve() in seen_dirs:
            continue
        seen_dirs.add(folder.resolve())
        for path in sorted(folder.glob(pattern)):
            data = _read_json(path)
            if not data:
                continue
            data["_file"], data["_layer"] = path, layer
            if include_inactive or data.get("status") == "active":
                lessons.append(data)
    return lessons


def _path_match(rel: str, pattern: str) -> bool:
    rel = rel.replace("\\", "/").lstrip("/")
    pure = PurePosixPath(rel)
    return pure.full_match(pattern) if hasattr(pure, "full_match") else fnmatch.fnmatch(rel, pattern)


def _rel(path: str, workspace: Path) -> str:
    candidate = Path(path)
    if candidate.is_absolute():
        try:
            return candidate.resolve().relative_to(workspace.resolve()).as_posix()
        except ValueError:
            return candidate.as_posix()
    return candidate.as_posix().lstrip("./")


_ASCII_WORD_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]*[a-z0-9]$|^[a-z0-9]$")
_PATH_MENTION_RE = re.compile(r"(?<![A-Za-z0-9_])([A-Za-z0-9_./\\-]+\.(?:py|tsx?|jsx?|css|json|md))(?![A-Za-z0-9_])")
_ZH_STOP_BIGRAMS = frozenset({
    "视频", "发布", "平台", "弹窗", "上传", "超时", "点击", "失败", "报错", "异常", "问题",
    "处理", "提交", "页面", "接口", "脚本", "自动", "无法", "检查", "状态", "功能", "按钮",
    "输入", "内容", "文件", "导致", "出现", "需要", "不能", "没有", "使用", "进行", "通过",
})


@lru_cache(maxsize=512)
def _compile_word_re(term: str) -> re.Pattern[str]:
    return re.compile(rf"(?<![a-z0-9_]){re.escape(term)}(?![a-z0-9_])")


def _contains_term(text_lower: str, term: str) -> bool:
    t = (term or "").strip().lower()
    if not t or not text_lower:
        return False
    if _ASCII_WORD_RE.fullmatch(t):
        return bool(_compile_word_re(t).search(text_lower))
    return t in text_lower


def _keyword_weight(kw: str) -> int:
    s = (kw or "").strip()
    if not s:
        return 0
    if re.fullmatch(r"[A-Z][A-Z0-9_]{4,}", s):
        return 3
    if s.startswith((".", "#", "/")) or any(ch in s for ch in ("[", "::", "(")):
        return 3
    if len(s) >= 8 and any(ch in s for ch in ("_", "-", ".")):
        return 3
    return 1


def _extract_mentioned_paths(text: str) -> list[str]:
    if not text:
        return []
    return list(dict.fromkeys(m.group(1) for m in _PATH_MENTION_RE.finditer(text)))


def _lesson_tags(lesson: dict[str, Any]) -> set[str]:
    scope = lesson.get("scope", {})
    raw = [*scope.get("tags", []), *scope.get("platforms", [])]
    return {str(item).strip() for item in raw if str(item).strip() and str(item).strip() != "*"}


def tags_in_text(text: str, aliases: dict[str, list[str]]) -> set[str]:
    lowered = (text or "").lower()
    if not lowered:
        return set()
    return {t for t, ws in aliases.items() if any(w and _contains_term(lowered, w) for w in (t, *ws))}


def tags_in_paths(paths: list[str], aliases: dict[str, list[str]]) -> set[str]:
    segs: set[str] = set()
    subtokens: set[str] = set()
    for p in paths:
        for part in p.replace("\\", "/").split("/"):
            if not part:
                continue
            segs.add(part.lower())
            stem = PurePosixPath(part).stem
            camel = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", stem).lower()
            for tok in re.split(r"[_.-]+", camel):
                if len(tok) >= 3:
                    subtokens.add(tok)
    matched: set[str] = set()
    for t, ws in aliases.items():
        for raw_alias in (t, *ws):
            if not re.fullmatch(r"[a-z0-9_.-]+", raw_alias, re.I):
                continue
            low = raw_alias.lower()
            if low in segs or (len(low) >= 3 and low in subtokens):
                matched.add(t)
                break
    return matched


def score_lesson(
    lesson: dict[str, Any], *, active_tags: set[str], project_tags: set[str],
    areas: set[str], paths: list[str], text: str,
) -> int:
    """计算单条经验与当前上下文的匹配分（禁止通配符强灌，score >= 2 才召回）。"""
    scope, score, matched = lesson.get("scope", {}), 0, active_tags & _lesson_tags(lesson)
    if matched:
        score += (4 + min(2, len(matched) - 1)) if (matched & project_tags) else min(5, 2 * len(matched))
    score += 2 * len(areas & set(scope.get("areas", [])))
    matched_pats = [(p, pat) for p in paths for pat in scope.get("paths", []) if _path_match(p, pat)]
    if matched_pats:
        score += 3 + int(any("**" not in pat or pat.endswith("/" + PurePosixPath(p).name) for p, pat in matched_pats))
    lowered = (text or "").lower()
    if lowered:
        score += sum(
            _keyword_weight(kw)
            for kw in lesson.get("keywords", [])
            if kw and _contains_term(lowered, kw)
        )
    return score


def recall(
    *, workspace: Path, tags: set[str] | None = None, areas: set[str] | None = None,
    paths: list[str] | None = None, text: str = "", limit: int = 8, exclude: set[str] | None = None,
) -> list[dict[str, Any]]:
    cfg = load_config(workspace)
    all_lessons = load_lessons(workspace)
    effective_aliases = {k: list(v) for k, v in cfg["tag_aliases"].items()}
    for lesson in all_lessons:
        for tag in _lesson_tags(lesson):
            effective_aliases.setdefault(tag, [])
    mentioned_paths = _extract_mentioned_paths(text)
    norm_paths = list(dict.fromkeys(_rel(p, workspace) for p in [*(paths or ()), *mentioned_paths]))
    active_tags = (
        (set(tags or ()) - {"*"})
        | tags_in_text(text, effective_aliases)
        | tags_in_paths(norm_paths, effective_aliases)
    )
    areas_set, exclude_set, proj_tags = set(areas or ()), set(exclude or ()), set(cfg["project_aliases"])
    ranked = []
    for lesson in all_lessons:
        if lesson["id"] in exclude_set:
            continue
        score = score_lesson(lesson, active_tags=active_tags, project_tags=proj_tags,
                             areas=areas_set, paths=norm_paths, text=text)
        if score >= 2:
            ranked.append((score, SEVERITY.get(lesson["severity"], 0), len(lesson["occurrences"]), lesson))
    ranked.sort(key=lambda item: (-item[0], -item[1], -item[2], item[3]["id"]))
    return [item[3] for item in ranked[:limit]]


def _enforced_by(lesson: dict[str, Any]) -> str:
    enforcement = lesson.get("enforcement", {})
    refs = [*enforcement.get("refs", []), *(["lessons scan"] if lesson.get("detect") else [])]
    return f"{enforcement.get('level', 'note')}: {', '.join(refs) or '-'}"


def _layer_cn(lesson: dict[str, Any]) -> str:
    return "项目" if lesson.get("_layer") == "project" or str(lesson.get("id", "")).startswith("P") else "全局"


def brief(lesson: dict[str, Any]) -> str:
    return (f"- {lesson['id']} [{_layer_cn(lesson)}/{lesson['severity']}] {lesson['title']}\n"
            f"  规则: {lesson['rule']}\n  防线: {_enforced_by(lesson)}")


def full(lesson: dict[str, Any]) -> str:
    scope = lesson["scope"]
    return "\n".join([
        f"{lesson['id']} [{_layer_cn(lesson)}/{lesson['severity']}/{lesson['status']}] {lesson['title']}",
        f"适用范围: tags={sorted(_lesson_tags(lesson))} areas={scope.get('areas')} paths={scope.get('paths')}",
        f"表现症状: {lesson['symptom']}", f"问题根因: {lesson['root_cause']}", f"行动规则: {lesson['rule']}",
        f"当前防线: {_enforced_by(lesson)}", f"扫描正则: {[d['pattern'] for d in lesson.get('detect', [])] or '-'}",
        f"发生记录: {lesson['occurrences']}  最近核验: {lesson['last_verified']}",
        f"档案路径: {lesson.get('_file', '-')}",
    ])


def scan(*, workspace: Path, changed_only: bool = False) -> list[dict[str, Any]]:
    """按全部生效经验的 detect 正则扫描工作区源码（支持 lesson-ok 行内豁免）。"""
    return lesson_hooks.scan_workspace_files(
        workspace, load_lessons(workspace), changed_only=changed_only, path_match=_path_match
    )


def _tokens(text: str) -> set[str]:
    """提取英文词元与去停用词后的中文滑动重叠二字词元，提升中文标题查重准确率。"""
    words = set(re.findall(r"[a-z0-9_]{3,}", text.lower()))
    cjk = {s[i:i + 2] for s in re.findall(r"[\u4e00-\u9fff]{2,}", text) for i in range(len(s) - 1)}
    filtered_cjk = cjk - _ZH_STOP_BIGRAMS
    if words or filtered_cjk:
        return words | filtered_cjk
    return cjk


def similar(workspace: Path, title: str, keywords: list[str]) -> list[tuple[float, dict[str, Any]]]:
    probe = _tokens(title + " " + " ".join(keywords))
    out = []
    for lesson in load_lessons(workspace, include_inactive=True):
        other = _tokens(lesson["title"] + " " + " ".join(lesson.get("keywords", [])))
        if probe and other:
            jaccard = len(probe & other) / len(probe | other)
            if jaccard >= 0.3:
                out.append((round(jaccard, 2), lesson))
    return sorted(out, key=lambda x: -x[0])


def _next_id(folder: Path, prefix: str) -> str:
    numbers: list[int] = []
    pat = re.compile(rf"^{re.escape(prefix)}(\d+)")
    for p in folder.glob(f"{prefix}[0-9]*.json"):
        m = pat.match(p.name)
        if m:
            numbers.append(int(m.group(1)))
    return f"{prefix}{(max(numbers) + 1) if numbers else 1:03d}"


def _csv(value: str | None) -> list[str]:
    return [item.strip() for item in (value or "").split(",") if item.strip()]


def _choose_layer(layer_arg: str, workspace: Path, tags: list[str], paths: list[str], text_blob: str) -> str:
    if layer_arg in ("global", "project"):
        return layer_arg
    proj_aliases = load_config(workspace)["project_aliases"]
    if (set(tags) & set(proj_aliases)) or tags_in_text(text_blob, proj_aliases) or any(p and not p.startswith("*") for p in paths):
        return "project"
    return "global"


def _settle_outcome(
    workspace: Path, *, lesson_id: str, layer: str, tags: list[str], keywords: list[str],
) -> None:
    """将本次经验归档反馈给项目动态词表（确认加分、注册项目标签、漏网抓包与自进化）。"""
    cfg = load_config(workspace)
    gcfg = _read_json(global_lessons_dir() / "_config.json")
    global_tags = set(_merge_aliases(gcfg))
    existing_patterns = set(cfg["rework_patterns"]) | set(cfg["troubleshoot_patterns"])
    session = lesson_hooks.settle_active_session(workspace)
    summary = lesson_adaptive.record_confirmed_outcome(
        project_lessons_dir(workspace),
        global_tags=global_tags,
        existing_patterns=existing_patterns,
        session_state=session,
        lesson_id=lesson_id,
        layer=layer,
        tags=tags,
        keywords=keywords,
        today=_today(),
    )
    if summary["tags_registered"]:
        print(f"项目标签自注册：已将 {summary['tags_registered']} 加入项目 _config.json")
    if summary["learned"]:
        print(f"词表自进化：已从漏网排障句学入项目动态词 {summary['learned']}")
    if summary["evicted"]:
        print(f"词表容量淘汰：已淘汰低效旧词 {summary['evicted']}")


def cmd_add(args: argparse.Namespace, workspace: Path) -> int:
    keywords = _csv(args.keywords)
    dupes = similar(workspace, args.title, keywords)
    if dupes and not args.force:
        print("检测到疑似重复经验，建议直接执行 `hit <编号>` 记录复发，或加 --force 强制新建：")
        for ratio, lesson in dupes[:5]:
            print(f"  {lesson['id']} (相似度 {ratio}) {lesson['title']}")
        return 3
    text_blob = f"{args.title} {args.rule} {args.symptom}"
    tags = [t for t in dict.fromkeys([*_csv(args.tags), *_csv(args.platforms)]) if t != "*"]
    if not tags:
        tags = sorted(tags_in_text(text_blob, load_config(workspace)["tag_aliases"]))
    paths = _csv(args.paths)
    layer = _choose_layer(args.layer, workspace, tags, paths, text_blob)
    target_dir = global_lessons_dir() if layer == "global" else project_lessons_dir(workspace)
    prefix = "G" if layer == "global" else "P"
    target_dir.mkdir(parents=True, exist_ok=True)
    lesson_id = _next_id(target_dir, prefix)
    slug = "-".join(re.findall(r"[a-z0-9]+", args.title.lower()))[:48] or "lesson"
    data = {
        "id": lesson_id, "title": args.title, "status": "active", "severity": args.severity,
        "scope": {"tags": tags, "areas": _csv(args.areas), "paths": paths},
        "keywords": keywords, "symptom": args.symptom, "root_cause": args.root_cause, "rule": args.rule,
        "detect": [], "enforcement": {"level": args.level, "refs": _csv(args.refs)},
        "evidence": {"date": _today(), "commit": args.commit or "", "cost_minutes": args.cost_minutes},
        "occurrences": [_today()], "last_verified": _today(),
    }
    path = target_dir / f"{lesson_id}-{slug}.json"
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"已归档至{'全局共性经验库' if layer == 'global' else '当前项目经验库'} ({lesson_id})：{path}")
    if not tags and not keywords and not paths:
        print("提示：当前条目未设置 tags/keywords/paths，后续可能无法被自动召回，请补充适用标签。")
    _settle_outcome(workspace, lesson_id=lesson_id, layer=layer, tags=tags, keywords=keywords)
    return 0


def _find(workspace: Path, lesson_id: str) -> dict[str, Any]:
    for lesson in load_lessons(workspace, include_inactive=True):
        if lesson["id"].upper() == lesson_id.upper():
            return lesson
    raise SystemExit(f"未找到经验编号：{lesson_id}")


def cmd_hit(args: argparse.Namespace, workspace: Path) -> int:
    lesson = _find(workspace, args.id)
    path = lesson.pop("_file")
    layer = lesson.pop("_layer", "global")
    lesson["occurrences"].append(_today())
    lesson["last_verified"] = _today()
    if args.note:
        lesson.setdefault("notes", []).append(f"{_today()}: {args.note}")
    count, level = len(lesson["occurrences"]), lesson["enforcement"]["level"]
    path.write_text(json.dumps(lesson, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"{lesson['id']}: 已记录第 {count} 次发生。")
    if count >= 2 and level in ("note", "checklist"):
        print(f"PROMOTE 升级提醒：已复发 {count} 次但防线仍停留在 '{level}'，请升级为 detect 正则、单测或底座代码约束。")
    _settle_outcome(
        workspace,
        lesson_id=lesson["id"],
        layer=layer,
        tags=sorted(_lesson_tags(lesson)),
        keywords=list(lesson.get("keywords") or []),
    )
    return 0


def audit(workspace: Path) -> tuple[list[str], list[str]]:
    """合并校验全局 G### 与当前项目 P### 档案结构、正则、可召回性及项目内单测引用。"""
    errors, advice, seen, today = [], [], set(), dt.date.today()
    known_global_tags = set(_merge_aliases(_read_json(global_lessons_dir() / "_config.json")))
    for lesson in load_lessons(workspace, include_inactive=True):
        name, layer = lesson["_file"].name, lesson.get("_layer", "global")
        prefix = "G" if layer == "global" else "P"
        missing = [key for key in REQUIRED if key not in lesson]
        if missing:
            errors.append(f"{name}: 缺少必填字段 {missing}")
            continue
        if lesson["id"] in seen or not name.startswith(lesson["id"]) or not lesson["id"].startswith(prefix):
            errors.append(f"{name}: 编号重复、未与文件名一致或层级前缀不是 '{prefix}'")
        seen.add(lesson["id"])
        if lesson["severity"] not in SEVERITY or lesson["enforcement"].get("level") not in LEVELS:
            errors.append(f"{name}: severity 或 enforcement.level 取值非法")
        scope = lesson.get("scope", {})
        if "*" in scope.get("tags", []) or "*" in scope.get("platforms", []):
            errors.append(f"{name}: 禁止使用 '*' 无条件全项目通配标签，请填写明确技术栈或业务标签")
        for rule in lesson.get("detect", []):
            try:
                re.compile(rule["pattern"])
            except (re.error, KeyError) as error:
                errors.append(f"{name}: detect 正则无效 ({error})")
        if layer == "project" and workspace.is_dir():
            for ref in lesson["enforcement"].get("refs", []):
                ref_path = workspace / ref.split("::")[0]
                if not ref_path.exists():
                    errors.append(f"{name}: 项目内关联防线文件不存在：{ref}")
                elif "::" in ref and ref.split("::")[1] not in ref_path.read_text(encoding="utf-8", errors="replace"):
                    errors.append(f"{name}: 在 {ref.split('::')[0]} 中未找到测试函数：{ref.split('::')[1]}")
        elif layer == "global" and lesson["enforcement"].get("refs"):
            advice.append(
                f"CLEAN {lesson['id']}: 全局经验不应绑定具体业务项目路径 refs={lesson['enforcement']['refs']}"
            )
        if lesson["status"] != "active":
            continue
        if not _lesson_tags(lesson) and not scope.get("paths") and not lesson.get("keywords"):
            advice.append(f"TAG {lesson['id']}: 未设置 tags/paths/keywords，无法被自动召回")
        elif layer == "global" and known_global_tags:
            unknown = sorted(_lesson_tags(lesson) - known_global_tags)
            if unknown:
                advice.append(
                    f"TAG {lesson['id']}: 标签 {unknown} 未在全局 _config.json 的 tag_aliases 中注册，可能影响召回"
                )
        level = lesson["enforcement"]["level"]
        if len(lesson["occurrences"]) >= 2 and level in ("note", "checklist"):
            advice.append(f"PROMOTE {lesson['id']}: 已发生 {len(lesson['occurrences'])} 次，仍停留在 '{level}'")
        if level == "check" and not lesson.get("detect"):
            advice.append(f"FIX {lesson['id']}: 防线等级为 'check'，但未配置 detect 正则")
        try:
            age = (today - dt.date.fromisoformat(str(lesson["last_verified"]))).days
        except (ValueError, TypeError):
            errors.append(f"{name}: last_verified 日期格式非法 ({lesson.get('last_verified')!r})")
        else:
            if age > STALE_DAYS:
                advice.append(f"REVERIFY {lesson['id']}: 距上次核验已 {age} 天")
    gcfg = _read_json(global_lessons_dir() / "_config.json")
    global_pats = {*(gcfg.get("rework_patterns") or ()), *(gcfg.get("troubleshoot_patterns") or ())}
    for phrase, conf in lesson_adaptive.promotion_candidates(project_lessons_dir(workspace), global_pats):
        advice.append(
            f"PROMOTE_PATTERN '{phrase}': 项目动态词已确认命中 {conf} 次且 0 误报，可运行 `lessons.py evolve --promote \"{phrase}\"` 晋升全局"
        )
    return errors, advice


def _hook_deps() -> dict[str, Any]:
    return dict(script_path=Path(__file__).resolve(), resolve_ws=resolve_workspace,
                lesson_dirs_fn=active_lesson_dirs, config_fn=load_config, list_files_fn=list_workspace_files)


def hook_payload(stdin_text: str, *, client: str = "auto") -> dict[str, Any]:
    return lesson_hooks.pre_invocation_payload(stdin_text, client=client, **_hook_deps(), recall_fn=recall, brief_fn=brief)


def stop_hook_payload(stdin_text: str, *, client: str = "auto") -> dict[str, Any]:
    return lesson_hooks.stop_payload(stdin_text, client=client, **_hook_deps())


def cmd_evolve(args: argparse.Namespace, workspace: Path) -> int:
    """查看或演化当前项目的动态排障词表（上限 20 词，支持防误报屏蔽与晋升全局）。"""
    proj_dir = project_lessons_dir(workspace)
    if args.promote:
        target = lesson_adaptive.promote_pattern(proj_dir, global_lessons_dir() / "_config.json", args.promote)
        print(f"已将高置信词条 '{args.promote}' 晋升到全局 {target}。")
        return 0
    if args.suppress:
        lesson_adaptive.suppress_pattern(proj_dir, args.suppress)
        print(f"已将词条 '{args.suppress}' 移入本项目忽略名单。")
        return 0
    if args.add:
        ok, evicted = lesson_adaptive.add_learned_pattern(
            proj_dir, args.add, kind=args.kind, today=_today(), allow_unsuppress=True,
        )
        msg = f"已添加项目动态词 '{args.add}' ({args.kind})。" if ok else f"项目动态词 '{args.add}' 已存在。"
        if evicted:
            msg += f" 容量已满，自动淘汰旧词 '{evicted}'。"
        print(msg)
        return 0
    cfg = load_config(workspace)
    existing = set(cfg["rework_patterns"]) | set(cfg["troubleshoot_patterns"])
    res = lesson_adaptive.evolve_from_missed(proj_dir, existing_patterns=existing, today=_today())
    summary = lesson_adaptive.status_summary(proj_dir)
    print(f"项目动态词表 ({proj_dir.parent.name}): 活跃 {len(summary['learned'])}/{lesson_adaptive.MAX_LEARNED_PATTERNS} 词，"
          f"忽略名单 {len(summary['suppressed'])} 词，待提炼漏网样本 {res['pending']} 条。")
    if res["learned"]:
        print(f"本次自动提炼新增：{res['learned']}")
    if res["evicted"]:
        print(f"容量淘汰旧词：{res['evicted']}")
    for phrase, entry in sorted(summary["learned"].items()):
        print(f"  - {phrase} [{entry.get('kind', 'troubleshoot')}] "
              f"confirmed={entry.get('confirmed', 0)} false_alarm={entry.get('false_alarm', 0)} "
              f"last_seen={entry.get('last_seen', '-')}")
    return 0


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    for name, text in (("recall", "按任务条件合并召回全局 G### 与当前项目 P### 经验"),
                       ("show", "打印指定编号经验的完整详情"), ("list", "单行简要列出全局及当前项目的全部经验"),
                       ("scan", "对工作区运行静态正则扫描（兼容非 Git 目录）"),
                       ("add", "新增一条全局共性（G###）或项目私有（P###）经验"),
                       ("hit", "记录已知经验再次复发"), ("noop", "标记当前工作区代码改动已复盘且无需新增经验"),
                       ("audit", "合并校验全局 G### 与当前项目 P### 经验库健康度"),
                       ("evolve", "查看、提炼、屏蔽或晋升项目动态排障词表")):
        p = sub.add_parser(name, help=text)
        p.add_argument("--workspace", default="", help="目标项目根目录（默认自动识别当前工作区）")
        if name == "recall":
            for arg, hlp in (("tags", "技术栈或领域标签，逗号分隔"), ("platform", "业务平台标识，逗号分隔"),
                             ("area", "模块领域，逗号分隔"), ("files", "拟修改文件路径，逗号分隔"), ("text", "任务或排障描述")):
                p.add_argument(f"--{arg}", default="", help=hlp)
            p.add_argument("--limit", type=int, default=8, help="最多返回条数")
        elif name in ("show", "hit"):
            p.add_argument("id", help="经验编号（如 G001 或 P001）")
            if name == "hit":
                p.add_argument("--note", default="", help="本次复发补充说明")
        elif name == "scan":
            p.add_argument("--changed", action="store_true", help="仅扫描已改动文件")
            p.add_argument("--fail-on", choices=("info", "warn", "error", "never"), default="error", help="失败退出级别")
        elif name == "add":
            p.add_argument("--layer", choices=("auto", "global", "project"), default="auto",
                           help="归档层级：global 存全局库 G###，project 存项目库 P###，auto 自动分流")
            for req_arg, hlp in (("title", "简明中文标题"), ("rule", "一句可直接执行的防坑规则"),
                                 ("symptom", "具体表现症状"), ("root-cause", "底层机制根因")):
                p.add_argument(f"--{req_arg}", required=True, help=hlp)
            for opt_arg, hlp in (("tags", "技术栈/领域标签，逗号分隔"), ("platforms", "项目平台标签，逗号分隔"),
                                 ("areas", "子领域列表，逗号分隔"), ("paths", "匹配路径通配符，逗号分隔"),
                                 ("keywords", "中英文召回关键词，逗号分隔"), ("refs", "关联单测或代码路径"),
                                 ("commit", "关联提交号")):
                p.add_argument(f"--{opt_arg}", default="", help=hlp)
            p.add_argument("--severity", choices=tuple(SEVERITY), default="warn", help="严重级别")
            p.add_argument("--level", choices=LEVELS, default="note", help="防线等级")
            p.add_argument("--cost-minutes", type=int, default=0, help="排障耗时（分钟）")
            p.add_argument("--force", action="store_true", help="忽略疑似重复提示强制新建")
        elif name == "noop":
            p.add_argument("--reason", required=True, help="无需新增经验的简短原因")
            p.add_argument("--conversation", default="", help="可选：仅标记指定会话 ID")
        elif name == "evolve":
            p.add_argument("--add", default="", help="手动添加一条项目动态词条")
            p.add_argument("--kind", choices=("troubleshoot", "rework"), default="troubleshoot", help="词条类别")
            p.add_argument("--suppress", default="", help="将误报词条移入项目忽略名单")
            p.add_argument("--promote", default="", help="将高置信项目词晋升到全局基线词表")
    for hname, hhelp in (("hook", "前置召回钩子入口（Antigravity PreInvocation / Codex UserPromptSubmit）"),
                         ("stop-hook", "回合结束钩子入口（Antigravity Stop / Codex Stop）")):
        hp = sub.add_parser(hname, help=hhelp)
        hp.add_argument("--client", choices=("auto", "antigravity", "codex"), default="auto", help="客户端协议格式（默认自动识别）")
    return parser


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if hasattr(sys.stdin, "reconfigure"):
        sys.stdin.reconfigure(encoding="utf-8", errors="replace")
    args = _build_parser().parse_args(argv)
    if args.cmd in ("hook", "stop-hook"):
        fn = hook_payload if args.cmd == "hook" else stop_hook_payload
        try:
            payload = fn(sys.stdin.read(), client=args.client)
        except Exception as exc:  # 记录诊断日志后静默返回 {}，绝不影响正常对话。
            lesson_hooks.log_hook_error(args.cmd, exc)
            payload = {}
        print(json.dumps(payload, ensure_ascii=False))
        return 0
    ws = resolve_workspace(getattr(args, "workspace", "") or None)
    if args.cmd == "noop":
        matched_out: list[str] = []
        count = lesson_hooks.mark_noop(
            args.reason, workspace=ws, lesson_dirs_fn=active_lesson_dirs, list_files_fn=list_workspace_files,
            conversation=args.conversation, matched_out=matched_out,
        )
        print(f"lessons noop: 已标记 {count} 个活跃会话完成复盘（{args.reason}）。")
        if matched_out:
            tripped = lesson_adaptive.record_false_alarm(project_lessons_dir(ws), matched_out, today=_today())
            if tripped:
                print(f"误报熔断：已将高误报项目词 {tripped} 移入忽略名单。")
        return 0
    if args.cmd == "evolve":
        return cmd_evolve(args, ws)
    if args.cmd == "recall":
        found = recall(workspace=ws, tags=set(_csv(args.tags)) | set(_csv(args.platform)),
                       areas=set(_csv(args.area)), paths=_csv(args.files), text=args.text, limit=args.limit)
        print("\n".join(brief(lesson) for lesson in found) or "未匹配到相关经验。")
        return 0
    if args.cmd == "show":
        print(full(_find(ws, args.id)))
        return 0
    if args.cmd == "list":
        for lesson in load_lessons(ws, include_inactive=True):
            layer = "G" if lesson.get("_layer") == "global" else "P"
            print(f"{lesson['id']} [{layer}] {lesson['severity']:<5} {lesson['enforcement']['level']:<9} "
                  f"x{len(lesson['occurrences'])}  {lesson['status']:<10} {lesson['title']}")
        return 0
    if args.cmd == "scan":
        findings = scan(workspace=ws, changed_only=args.changed)
        for item in findings:
            print(f"{item['severity'].upper():<5} {item['id']} {item['file']}:{item['line']}  {item['message']}")
        failing = [f for f in findings if SEVERITY.get(f["severity"], 0) >= SEVERITY.get(args.fail_on, 99)]
        print(f"lessons scan: 共发现 {len(findings)} 处命中，其中 {len(failing)} 处达到或高于 '{args.fail_on}' 级别。")
        return 1 if failing else 0
    if args.cmd == "audit":
        errors, advice = audit(ws)
        for line in (*[f"ERROR {e}" for e in errors], *advice):
            print(line)
        print(f"lessons audit: 共检查 {len(load_lessons(ws, include_inactive=True))} 条经验（工作区：{ws}），"
              f"{len(errors)} 个错误，{len(advice)} 条优化建议。")
        return 1 if errors else 0
    return cmd_add(args, ws) if args.cmd == "add" else cmd_hit(args, ws)


if __name__ == "__main__":
    raise SystemExit(main())
