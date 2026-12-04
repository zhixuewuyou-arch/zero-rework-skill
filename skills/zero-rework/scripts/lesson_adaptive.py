"""zero-rework 项目层动态词表与标签自进化引擎（零运行时大模型开销，防误报与防膨胀）。

机制说明：
  1. 平时零延迟：仅在真正执行 add / hit / noop 结算时顺手读写项目目录 `projects/<项目>/lessons/`。
  2. 漏网抓包：若某轮最终通过 add/hit 入账了经验、但本轮触发开关 had_troubleshoot=False，
     说明当前词表漏掉了用户当时的排障说法，自动将脱敏片段记入 `missed_triggers.jsonl`。
  3. 攒够即学 + 防噪：攒够 >= 3 条漏网样本自动抽词，过滤高频停用词与已抑制词，纳入项目
     `_config.json["learned_patterns"]`（硬上限 20 词）。
  4. 动态退场与淘汰：若某自学习词被 `noop` 标记误报达 >= 3 次且有效率 < 0.3，触发熔断
     自动迁入 `suppressed_patterns`；容量满 20 时按（有效率最低、命中次数最少、最久未用）淘汰。
  5. 高置信晋升提醒：项目词若 confirmed >= 3 且零误报，`audit` 会提示晋升到全局静态基线。
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import uuid
from collections import Counter
from pathlib import Path
from typing import Any

MAX_LEARNED_PATTERNS = 20
MAX_SUPPRESSED_PATTERNS = 50
MAX_MISSED_TRIGGERS = 30
AUTO_EVOLVE_MIN_SAMPLES = 3
FALSE_ALARM_MIN_COUNT = 3
FALSE_ALARM_MAX_PRECISION = 0.3
PROMOTE_MIN_CONFIRMED = 3
MAX_TAG_ALIASES = 12

_NOISE_PHRASES = frozenset({
    "不能", "还是", "为什么", "查一下", "检查一下", "看一下", "帮我", "处理", "不对", "对不对",
    "这个", "那个", "一下", "一个", "没有", "不是", "就是", "可以", "需要", "应该", "怎么",
    "什么", "如果", "但是", "因为", "所以", "我们", "现在", "这里", "里面", "时候", "这样",
    "那样", "已经", "直接", "或者", "而且", "然后", "比如", "以及", "通过", "进行", "使用",
    "问题", "情况", "地方", "请问", "麻烦", "谢谢", "好的", "继续", "提交", "推送", "打包",
    "更新", "修改", "调整", "优化", "增加", "删除", "新增", "支持", "实现", "代码", "文件",
    "功能", "页面", "界面", "按钮", "数据", "系统", "项目", "平台", "账号",
    "the", "and", "for", "with", "this", "that", "from", "have", "not", "are", "was",
    "can", "will", "please", "help", "check", "update", "test",
})
_WEAK_EDGE_CHARS = set("的了吗呢啊吧呀嘛着过和与在把被给让是有就都也很太再还，。？！、：；（）()[] ")


def _read_json(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_json_atomic(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.parent / f".{path.name}.{uuid.uuid4().hex[:8]}.tmp"
    try:
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink(missing_ok=True)


def _read_missed(project_dir: Path) -> list[dict[str, Any]]:
    fp = project_dir / "missed_triggers.jsonl"
    if not fp.is_file():
        return []
    rows: list[dict[str, Any]] = []
    try:
        for line in fp.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if not line:
                continue
            obj = json.loads(line)
            if isinstance(obj, dict) and isinstance(obj.get("text"), str):
                rows.append(obj)
    except (OSError, ValueError):
        return []
    return rows


def _write_missed_atomic(project_dir: Path, rows: list[dict[str, Any]]) -> None:
    fp = project_dir / "missed_triggers.jsonl"
    if not rows:
        if fp.exists():
            fp.unlink(missing_ok=True)
        return
    project_dir.mkdir(parents=True, exist_ok=True)
    kept = rows[-MAX_MISSED_TRIGGERS:]
    tmp = project_dir / f".missed.{uuid.uuid4().hex[:8]}.tmp"
    try:
        tmp.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in kept) + "\n", encoding="utf-8")
        os.replace(tmp, fp)
    finally:
        if tmp.exists():
            tmp.unlink(missing_ok=True)


def _sanitize_prompt(text: str) -> str:
    """脱敏截断用户输入，剥离 URL、路径与凭据片段，仅保留口语表达结构。"""
    s = re.sub(r"https?://\S+", " ", text or "")
    s = re.sub(r"[A-Za-z]:\\[^\s'\"]+|/(?:[\w.-]+/){2,}[\w.-]*", " ", s)
    s = re.sub(r"\b(?:token|secret|password|key|cookie|auth)\s*[:=]\s*\S+", " ", s, flags=re.I)
    s = re.sub(r"\s+", " ", s).strip()
    return s[:200]


def active_learned_patterns(pcfg: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """返回项目配置中未被忽略名单屏蔽的动态触发词字典。"""
    suppressed = set(str(x).lower() for x in (pcfg.get("suppressed_patterns") or []))
    raw = pcfg.get("learned_patterns")
    if not isinstance(raw, dict):
        return {}
    return {
        k: dict(v)
        for k, v in raw.items()
        if isinstance(k, str) and k.strip() and k.lower() not in suppressed and isinstance(v, dict)
    }


def pattern_precision(entry: dict[str, Any]) -> float:
    confirmed = int(entry.get("confirmed", 0) or 0)
    false_alarm = int(entry.get("false_alarm", 0) or 0)
    total = confirmed + false_alarm
    return (confirmed / total) if total > 0 else 0.5


def add_learned_pattern(
    project_dir: Path,
    phrase: str,
    *,
    kind: str = "troubleshoot",
    today: str,
    allow_unsuppress: bool = False,
) -> tuple[bool, str | None]:
    """向项目动态词表添加词条，若超出 20 词上限则按最低有效率/最少命中/最久未用淘汰旧词。"""
    clean = phrase.strip()
    if not clean:
        return False, None
    cfg_path = project_dir / "_config.json"
    pcfg = _read_json(cfg_path)
    suppressed = [str(x) for x in (pcfg.get("suppressed_patterns") or []) if isinstance(x, str)]
    if clean.lower() in {s.lower() for s in suppressed}:
        if not allow_unsuppress:
            return False, None
        suppressed = [s for s in suppressed if s.lower() != clean.lower()]
        pcfg["suppressed_patterns"] = suppressed
    learned = pcfg.setdefault("learned_patterns", {})
    if not isinstance(learned, dict):
        learned = {}
        pcfg["learned_patterns"] = learned
    if clean in learned:
        learned[clean]["last_seen"] = today
        _write_json_atomic(cfg_path, pcfg)
        return False, None
    evicted: str | None = None
    if len(learned) >= MAX_LEARNED_PATTERNS:
        victim_key = min(
            learned.keys(),
            key=lambda k: (
                pattern_precision(learned[k] if isinstance(learned[k], dict) else {}),
                int((learned[k] or {}).get("confirmed", 0) or 0),
                str((learned[k] or {}).get("last_seen", "")),
                k,
            ),
        )
        learned.pop(victim_key, None)
        evicted = victim_key
    learned[clean] = {
        "kind": kind if kind in ("rework", "troubleshoot") else "troubleshoot",
        "confirmed": 0,
        "false_alarm": 0,
        "last_seen": today,
        "added_at": today,
    }
    _write_json_atomic(cfg_path, pcfg)
    return True, evicted


def suppress_pattern(project_dir: Path, phrase: str) -> bool:
    """将词条移出项目动态词表并加入项目忽略名单，防止再次自学习或误报。"""
    clean = phrase.strip()
    if not clean:
        return False
    cfg_path = project_dir / "_config.json"
    pcfg = _read_json(cfg_path)
    learned = pcfg.get("learned_patterns")
    existed = isinstance(learned, dict) and clean in learned
    if isinstance(learned, dict):
        learned.pop(clean, None)
    suppressed = [str(x) for x in (pcfg.get("suppressed_patterns") or []) if isinstance(x, str)]
    if clean.lower() not in {s.lower() for s in suppressed}:
        suppressed.append(clean)
    pcfg["suppressed_patterns"] = suppressed[-MAX_SUPPRESSED_PATTERNS:]
    _write_json_atomic(cfg_path, pcfg)
    return existed or True


def _extract_candidates(texts: list[str], *, blocked_lowers: set[str]) -> list[tuple[str, int]]:
    doc_freq: Counter[str] = Counter()
    for text in texts:
        seen_in_doc: set[str] = set()
        for seq in re.findall(r"[\u4e00-\u9fff]{2,}", text):
            max_n = min(6, len(seq))
            for n in range(2, max_n + 1):
                for i in range(len(seq) - n + 1):
                    gram = seq[i:i + n]
                    if gram[0] in _WEAK_EDGE_CHARS or gram[-1] in _WEAK_EDGE_CHARS:
                        continue
                    if gram.lower() in blocked_lowers:
                        continue
                    seen_in_doc.add(gram)
        for tok in re.findall(r"[A-Za-z][A-Za-z0-9_-]{2,23}", text):
            low = tok.lower()
            if low in blocked_lowers:
                continue
            seen_in_doc.add(low)
        for item in seen_in_doc:
            doc_freq[item] += 1

    candidates = [(phrase, cnt) for phrase, cnt in doc_freq.items() if cnt >= 2]
    # 子串合并去重：若较长短语 B 包含较短词 A 且 B 频次不低于 A，则丢弃 A。
    filtered: list[tuple[str, int]] = []
    for phrase, cnt in candidates:
        subsumed = any(
            other != phrase and len(other) > len(phrase) and phrase in other and ocnt >= cnt
            for other, ocnt in candidates
        )
        if not subsumed:
            filtered.append((phrase, cnt))
    filtered.sort(key=lambda item: (-item[1], -len(item[0]), item[0]))
    return filtered


def evolve_from_missed(
    project_dir: Path,
    *,
    existing_patterns: set[str],
    today: str,
    max_add: int = 3,
) -> dict[str, Any]:
    """从漏网样本中提炼高频新排障词并加入项目动态词表。"""
    rows = _read_missed(project_dir)
    if len(rows) < AUTO_EVOLVE_MIN_SAMPLES:
        return {"learned": [], "evicted": [], "pending": len(rows)}
    pcfg = _read_json(project_dir / "_config.json")
    learned_keys = set(str(k).lower() for k in (pcfg.get("learned_patterns") or {}))
    suppressed_keys = set(str(k).lower() for k in (pcfg.get("suppressed_patterns") or []))
    blocked = {x.lower() for x in _NOISE_PHRASES} | {x.lower() for x in existing_patterns} | learned_keys | suppressed_keys
    texts = [str(r.get("text", "")) for r in rows]
    cands = _extract_candidates(texts, blocked_lowers=blocked)
    added: list[str] = []
    evicted_list: list[str] = []
    for phrase, _cnt in cands[:max_add]:
        ok, evicted = add_learned_pattern(project_dir, phrase, kind="troubleshoot", today=today)
        if ok:
            added.append(phrase)
        if evicted:
            evicted_list.append(evicted)
    if added:
        _write_missed_atomic(project_dir, [])
        remaining = 0
    elif len(rows) >= 6:
        _write_missed_atomic(project_dir, rows[-2:])
        remaining = 2
    else:
        remaining = len(rows)
    return {"learned": added, "evicted": evicted_list, "pending": remaining}


def record_confirmed_outcome(
    project_dir: Path,
    *,
    global_tags: set[str],
    existing_patterns: set[str],
    session_state: dict[str, Any] | None,
    lesson_id: str,
    layer: str,
    tags: list[str],
    keywords: list[str],
    today: str,
) -> dict[str, Any]:
    """经验真正入账（add/hit）后结算：给命中动态词记 confirmed、注册项目标签并抓漏。"""
    cfg_path = project_dir / "_config.json"
    pcfg = _read_json(cfg_path)
    cfg_changed = False
    confirmed_updated: list[str] = []
    tags_registered: list[str] = []

    matched = [str(x) for x in ((session_state or {}).get("matched_learned") or []) if isinstance(x, str)]
    learned = pcfg.get("learned_patterns")
    if isinstance(learned, dict):
        for phrase in matched:
            entry = learned.get(phrase)
            if isinstance(entry, dict):
                entry["confirmed"] = int(entry.get("confirmed", 0) or 0) + 1
                entry["last_seen"] = today
                confirmed_updated.append(phrase)
                cfg_changed = True

    if layer == "project":
        proj_aliases = pcfg.setdefault("tag_aliases", {})
        if not isinstance(proj_aliases, dict):
            proj_aliases = {}
            pcfg["tag_aliases"] = proj_aliases
        clean_kws = [k.strip() for k in keywords if isinstance(k, str) and k.strip()]
        for tag in tags:
            if not tag or tag == "*" or tag in global_tags:
                continue
            existing = proj_aliases.get(tag)
            if not isinstance(existing, list):
                proj_aliases[tag] = list(dict.fromkeys([tag, *clean_kws]))[:MAX_TAG_ALIASES]
                tags_registered.append(tag)
                cfg_changed = True
            else:
                merged = list(dict.fromkeys([*existing, *clean_kws]))[:MAX_TAG_ALIASES]
                if merged != existing:
                    proj_aliases[tag] = merged
                    cfg_changed = True

    if cfg_changed:
        _write_json_atomic(cfg_path, pcfg)

    missed_logged = False
    evolve_res: dict[str, Any] = {"learned": [], "evicted": [], "pending": 0}
    if session_state and not session_state.get("had_troubleshoot"):
        raw_input = str(session_state.get("last_seen_input") or "").strip()
        snippet = _sanitize_prompt(raw_input)
        if snippet:
            rows = _read_missed(project_dir)
            if not any(r.get("text") == snippet for r in rows):
                rows.append({"date": today, "lesson": lesson_id, "text": snippet})
                _write_missed_atomic(project_dir, rows)
                missed_logged = True
            evolve_res = evolve_from_missed(project_dir, existing_patterns=existing_patterns, today=today)

    return {
        "confirmed_updated": confirmed_updated,
        "tags_registered": tags_registered,
        "missed_logged": missed_logged,
        "learned": evolve_res["learned"],
        "evicted": evolve_res["evicted"],
    }


def record_false_alarm(project_dir: Path, matched_learned: list[str], *, today: str) -> list[str]:
    """执行 noop 销账时，对本轮命中但未产坑的项目动态词记一次误报，超阈值即熔断移出。"""
    if not matched_learned:
        return []
    cfg_path = project_dir / "_config.json"
    pcfg = _read_json(cfg_path)
    learned = pcfg.get("learned_patterns")
    if not isinstance(learned, dict):
        return []
    suppressed = [str(x) for x in (pcfg.get("suppressed_patterns") or []) if isinstance(x, str)]
    tripped: list[str] = []
    changed = False
    for phrase in dict.fromkeys(matched_learned):
        entry = learned.get(phrase)
        if not isinstance(entry, dict):
            continue
        entry["false_alarm"] = int(entry.get("false_alarm", 0) or 0) + 1
        entry["last_seen"] = today
        changed = True
        fa = int(entry["false_alarm"])
        conf = int(entry.get("confirmed", 0) or 0)
        if fa >= FALSE_ALARM_MIN_COUNT and (conf / (conf + fa)) < FALSE_ALARM_MAX_PRECISION:
            learned.pop(phrase, None)
            if phrase.lower() not in {s.lower() for s in suppressed}:
                suppressed.append(phrase)
            tripped.append(phrase)
    if tripped:
        pcfg["suppressed_patterns"] = suppressed[-MAX_SUPPRESSED_PATTERNS:]
    if changed:
        _write_json_atomic(cfg_path, pcfg)
    return tripped


def promote_pattern(project_dir: Path, global_cfg_path: Path, phrase: str) -> str:
    """将项目高置信动态词晋升到全局基线词表并从项目词表移除。"""
    clean = phrase.strip()
    if not clean:
        raise ValueError("晋升词条不能为空")
    pcfg_path = project_dir / "_config.json"
    pcfg = _read_json(pcfg_path)
    learned = pcfg.get("learned_patterns")
    kind = "troubleshoot"
    if isinstance(learned, dict) and isinstance(learned.get(clean), dict):
        kind = "rework" if learned[clean].get("kind") == "rework" else "troubleshoot"
        learned.pop(clean, None)
        _write_json_atomic(pcfg_path, pcfg)
    target_key = "rework_patterns" if kind == "rework" else "troubleshoot_patterns"
    gcfg = _read_json(global_cfg_path)
    vals = [str(x) for x in (gcfg.get(target_key) or []) if isinstance(x, str)]
    if clean not in vals:
        vals.append(clean)
        gcfg[target_key] = vals
        _write_json_atomic(global_cfg_path, gcfg)
    return target_key


def promotion_candidates(project_dir: Path, global_patterns: set[str]) -> list[tuple[str, int]]:
    """返回达到高置信门槛（confirmed >= 3 且 zero false_alarm）的项目动态词列表。"""
    pcfg = _read_json(project_dir / "_config.json")
    active = active_learned_patterns(pcfg)
    out: list[tuple[str, int]] = []
    for phrase, entry in sorted(active.items()):
        conf = int(entry.get("confirmed", 0) or 0)
        fa = int(entry.get("false_alarm", 0) or 0)
        if conf >= PROMOTE_MIN_CONFIRMED and fa == 0 and phrase not in global_patterns:
            out.append((phrase, conf))
    return out


def status_summary(project_dir: Path) -> dict[str, Any]:
    """返回项目动态词表、忽略名单与待进化漏网样本摘要。"""
    pcfg = _read_json(project_dir / "_config.json")
    return {
        "learned": active_learned_patterns(pcfg),
        "suppressed": list(pcfg.get("suppressed_patterns") or []),
        "missed_count": len(_read_missed(project_dir)),
    }
