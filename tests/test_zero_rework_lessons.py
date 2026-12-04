"""zero-rework 独立技能仓库回归测试（覆盖双层外置经验库、Antigravity 与 OpenAI Codex 双端钩子及抓包工具）。"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "skills" / "zero-rework" / "scripts"
DATA_LESSONS_DIR = REPO_ROOT / "data" / "lessons"


def _load_lessons(tmp_path: Path, monkeypatch, *, seed_global: bool = True):
    """在完全隔离的临时数据根目录中加载本仓库 lessons.py，绝不触碰本机真实 ~/.gemini 数据。"""
    spec = importlib.util.spec_from_file_location("zr_repo_lessons", SCRIPTS_DIR / "lessons.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    data_root = tmp_path / "zero-rework-data"
    global_dir = data_root / "lessons"
    global_dir.mkdir(parents=True, exist_ok=True)
    if seed_global:
        for fp in DATA_LESSONS_DIR.glob("*.json"):
            (global_dir / fp.name).write_text(fp.read_text(encoding="utf-8"), encoding="utf-8")
    monkeypatch.setenv("ZERO_REWORK_DATA_DIR", str(data_root))
    monkeypatch.delenv("ZERO_REWORK_GLOBAL_DIR", raising=False)
    monkeypatch.setattr(module.tempfile, "gettempdir", lambda: str(tmp_path / "hook_tmp"))
    return module, data_root


def test_repo_global_lessons_schema_chinese_and_no_wildcards(tmp_path, monkeypatch):
    """校验本仓库 data/lessons 下的全部全局共性经验 G### 结构完整、无 * 强灌且自检零错误。"""
    lessons, _ = _load_lessons(tmp_path, monkeypatch)
    g_files = sorted(DATA_LESSONS_DIR.glob("G*.json"))
    assert len(g_files) >= 12
    errors, advice = lessons.audit(REPO_ROOT)
    assert errors == [] and advice == []


def test_non_git_workspace_scan_and_suppression(tmp_path, monkeypatch):
    """校验尚未初始化 Git 的纯新建目录也能正常扫描，自动跳过 node_modules 并支持 lesson-ok 豁免。"""
    lessons, _ = _load_lessons(tmp_path, monkeypatch)
    plain_dir = tmp_path / "brand_new_uninit_project"
    (plain_dir / "src").mkdir(parents=True)
    (plain_dir / "node_modules" / "pkg").mkdir(parents=True)
    bad_call = "await page." + "evaluate(js, timeout=5000)\n"
    (plain_dir / "src" / "bad_probe.py").write_text(bad_call, encoding="utf-8")
    (plain_dir / "src" / "ok_probe.py").write_text(f"# lesson-ok: G001 已审阅兜底\n{bad_call}", encoding="utf-8")
    (plain_dir / "node_modules" / "pkg" / "ignored.py").write_text(bad_call, encoding="utf-8")
    findings = lessons.scan(workspace=plain_dir)
    assert [(f["id"], f["file"], f["severity"]) for f in findings] == [("G001", "src/bad_probe.py", "error")]


def test_out_of_repo_project_lessons_and_zero_cross_project_leakage(tmp_path, monkeypatch):
    """校验项目私有 P### 存放在全局数据目录 projects/<项目名>/lessons/，业务仓库零残留且跨项目零串味。"""
    lessons, data_root = _load_lessons(tmp_path, monkeypatch)
    proj_a = tmp_path / "shop-crawler"
    proj_b = tmp_path / "other-webapp"
    proj_a.mkdir()
    proj_b.mkdir()

    # 为 proj_a 配置私有项目别名并沉淀 P001，验证业务目录内不产生 .agents/。
    proj_a_lessons = data_root / "projects" / "shop-crawler" / "lessons"
    proj_a_lessons.mkdir(parents=True)
    (proj_a_lessons / "_config.json").write_text(
        json.dumps({"platform_aliases": {"acme_portal": ["测试门户"]}}, ensure_ascii=False), encoding="utf-8"
    )
    assert lessons.main([
        "add", "--workspace", str(proj_a), "--layer", "auto",
        "--title", "测试门户导出按钮需先关闭公告浮层",
        "--rule", "点击测试门户导出前先关闭 .notice-mask",
        "--symptom", "测试门户点击导出超时",
        "--root-cause", "首次进页公告浮层遮挡按钮",
        "--keywords", "测试门户,公告,导出",
    ]) == 0
    assert (proj_a_lessons / "P001-lesson.json").is_file()
    assert not (proj_a / ".agents").exists(), "业务仓库内不应生成任何 .agents 目录"

    # 在 proj_a 内：同时召回私有 P001 与全局 G###。
    ids_a = [item["id"] for item in lessons.recall(workspace=proj_a, text="测试门户导出按钮被弹窗遮挡超时")]
    assert "P001" in ids_a and "G007" in ids_a

    # 在无关的 proj_b 内：即使提示词提及“测试门户”，也绝不泄漏 proj_a 的 P001！
    ids_b = [item["id"] for item in lessons.recall(workspace=proj_b, text="测试门户 Playwright 弹窗遮挡超时")]
    assert "G007" in ids_b
    assert all(not i.startswith("P") for i in ids_b), f"私有 P### 泄漏到了无关项目：{ids_b}"

    # 纯后端数据库任务：零前端 DOM 规则噪音。
    assert lessons.recall(workspace=proj_b, text="优化 PostgreSQL 账单月度汇总索引") == []


def test_antigravity_hooks_no_pagination_and_turn_scoped_closeout(tmp_path, monkeypatch, capsys):
    """校验 Antigravity PreInvocation / Stop 双钩子：同轮不翻页、顺利回合复位静默、排障回合单次提醒。"""
    lessons, _ = _load_lessons(tmp_path, monkeypatch)
    ws = tmp_path / "agy_demo"
    src = ws / "app" / "worker.py"
    src.parent.mkdir(parents=True)

    rich_prompt = "Playwright 自动化点击遮挡超时，隐藏 input[type=file] 找不到，富文本 innerHTML 失效，跨域 CORS 报错还是不行"
    pre1 = lessons.hook_payload(json.dumps({"conversationId": "agy1", "workspacePaths": [str(ws)], "lastUserInput": rich_prompt}))
    msg1 = pre1["injectSteps"][0]["systemMessage"]["systemMessage"]
    assert "G006" in msg1 and "Workflow B" in msg1
    # 同一用户回合二次触发不翻页。
    assert lessons.hook_payload(json.dumps({"conversationId": "agy1", "workspacePaths": [str(ws)], "lastUserInput": rich_prompt})) == {}

    # 排障改代码未归档 -> Antigravity Stop 返回 decision="continue" 一次，再次检查静默 {}。
    src.write_text("print('fix1')\n", encoding="utf-8")
    stop_ev = {"conversationId": "agy1", "workspacePaths": [str(ws)], "terminationReason": "NO_TOOL_CALL", "fullyIdle": True}
    stop1 = lessons.stop_hook_payload(json.dumps(stop_ev))
    assert stop1["decision"] == "continue" and "--layer global" in stop1["reason"]
    assert lessons.stop_hook_payload(json.dumps(stop_ev)) == {}

    # 切入下一轮顺利需求 -> 排障状态自动复位，改代码后 Stop 静默返回 {}。
    assert lessons.hook_payload(
        json.dumps({"conversationId": "agy1", "workspacePaths": [str(ws)], "lastUserInput": "把标题字号调大一点"})
    ) == {}
    src.write_text("print('font_size')\n", encoding="utf-8")
    assert lessons.stop_hook_payload(json.dumps(stop_ev)) == {}

    # 非法 JSON 静默回退 {} 且退出码 0。
    monkeypatch.setattr(lessons.sys, "stdin", type("S", (), {"read": staticmethod(lambda: "{broken")})())
    assert lessons.main(["hook"]) == 0
    assert capsys.readouterr().out.strip() == "{}"


def test_codex_hooks_user_prompt_submit_and_stop_protocol(tmp_path, monkeypatch):
    """校验 OpenAI Codex UserPromptSubmit / Stop 双钩子输入解析与协议输出（additionalContext / block）。"""
    lessons, _ = _load_lessons(tmp_path, monkeypatch)
    ws = tmp_path / "codex_demo"
    src = ws / "src" / "scraper.py"
    src.parent.mkdir(parents=True)

    # 1. Codex UserPromptSubmit：读取 prompt / cwd / session_id，输出 hookSpecificOutput.additionalContext。
    pre_in = json.dumps({
        "session_id": "codex-sess-1",
        "cwd": str(ws),
        "hook_event_name": "UserPromptSubmit",
        "prompt": "Playwright 点击上传文件还是不行，一直被弹窗遮挡",
    }, ensure_ascii=False)
    pre_out = lessons.hook_payload(pre_in)
    assert "hookSpecificOutput" in pre_out and "injectSteps" not in pre_out
    hso = pre_out["hookSpecificOutput"]
    assert hso["hookEventName"] == "UserPromptSubmit"
    assert "G006" in hso["additionalContext"] and "Workflow B" in hso["additionalContext"]

    # 2. Codex Stop：排障修改代码且 stop_hook_active=False -> 仅输出 decision="block" 与 reason。
    src.write_text("print('codex_fix')\n", encoding="utf-8")
    stop_out = lessons.stop_hook_payload(json.dumps({
        "session_id": "codex-sess-1",
        "cwd": str(ws),
        "hook_event_name": "Stop",
        "stop_hook_active": False,
    }))
    assert set(stop_out.keys()) == {"decision", "reason"}
    assert stop_out["decision"] == "block" and "--layer global" in stop_out["reason"]

    # 3. Codex Stop 当 stop_hook_active=True 时必须立即静默返回 {} 防止死循环。
    src.write_text("print('codex_fix_2')\n", encoding="utf-8")
    assert lessons.stop_hook_payload(json.dumps({
        "session_id": "codex-sess-1",
        "cwd": str(ws),
        "hook_event_name": "Stop",
        "stop_hook_active": True,
    })) == {}

    # 4. Codex 顺利会话（无排障信号）：修改代码后 Stop 静默返回 {}。
    assert lessons.hook_payload(json.dumps({
        "session_id": "codex-smooth",
        "cwd": str(ws),
        "prompt": "新增一个命令行打印版本信息参数",
    }, ensure_ascii=False)) == {}
    src.write_text("print('version')\n", encoding="utf-8")
    assert lessons.stop_hook_payload(json.dumps({
        "session_id": "codex-smooth",
        "cwd": str(ws),
        "stop_hook_active": False,
    })) == {}


def test_chinese_bigram_dedup_and_hit_promotion(tmp_path, monkeypatch):
    """校验中文滑动二字词元查重可拦住近义重复条目，且 hit 可正常累计复发次数。"""
    lessons, data_root = _load_lessons(tmp_path, monkeypatch, seed_global=False)
    (data_root / "lessons" / "_config.json").write_text(
        json.dumps({"tag_aliases": {"playwright": ["playwright", "弹窗"]}}, ensure_ascii=False), encoding="utf-8"
    )
    ws = tmp_path / "any_proj"
    ws.mkdir()
    assert lessons.main([
        "add", "--workspace", str(ws), "--layer", "global",
        "--title", "上传图片后必须等待裁剪弹窗确认",
        "--rule", "上传后等待弹窗并点击确认",
        "--symptom", "上传图片后卡住",
        "--root-cause", "未确认裁剪窗",
        "--tags", "playwright", "--keywords", "裁剪,弹窗",
    ]) == 0
    assert lessons.main([
        "add", "--workspace", str(ws), "--layer", "global",
        "--title", "点上传图片后必须等待裁剪弹窗确认关闭",
        "--rule", "同上", "--symptom", "同上", "--root-cause", "同上",
        "--tags", "playwright", "--keywords", "裁剪,弹窗",
    ]) == 3
    assert lessons.main(["hit", "G001", "--workspace", str(ws), "--note", "再次复现"]) == 0
    g001 = json.loads((data_root / "lessons" / "G001-lesson.json").read_text(encoding="utf-8"))
    assert len(g001["occurrences"]) == 2


def test_probe_kit_and_summarize_trace_smoke(tmp_path):
    """校验 probe_kit.py 与 summarize_trace.py 可独立加载并输出中文抓包风险告警。"""
    for name in ("probe_kit", "summarize_trace"):
        spec = importlib.util.spec_from_file_location(f"zr_repo_{name}", SCRIPTS_DIR / f"{name}.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        if name == "summarize_trace":
            trace = tmp_path / "sample.jsonl"
            trace.write_text(
                "\n".join([
                    json.dumps({"phase": "fill", "action": "", "method": "POST", "url": "https://api.example/save",
                                "status": 200, "request_scalars": {"mode": "draft"}}),
                    json.dumps({"phase": "save_draft", "action": "save_draft", "method": "POST",
                                "url": "https://api.example/save", "status": 200, "request_scalars": {"mode": "draft"}}),
                    json.dumps({"phase": "pre_submit", "action": "publish_now", "method": "POST",
                                "url": "https://api.example/save", "status": None, "blocked": True,
                                "request_scalars": {"mode": "publish"}}),
                ]),
                encoding="utf-8",
            )
            report = mod.summarize(trace, {"POST"})
            assert "自动保存与正式提交共用接口" in report and "同地址多动作冲突" in report


def test_cross_platform_install_py_and_sync_lessons_py_in_sandbox(tmp_path):
    """在沙箱 HOME 中验证跨平台 install.py（增量合并、幂等、不覆盖已有经验）与 sync_lessons.py（仅同步 G###）。"""
    spec_i = importlib.util.spec_from_file_location("zr_installer", REPO_ROOT / "install.py")
    installer = importlib.util.module_from_spec(spec_i)
    spec_i.loader.exec_module(installer)

    spec_s = importlib.util.spec_from_file_location("zr_syncer", REPO_ROOT / "sync_lessons.py")
    syncer = importlib.util.module_from_spec(spec_s)
    spec_s.loader.exec_module(syncer)

    fake_home = tmp_path / "home"
    # 预置其他已有钩子与本机自定义 G001，验证 install.py 增量合并绝不覆盖。
    agy_hooks_path = fake_home / ".gemini" / "config" / "hooks.json"
    agy_hooks_path.parent.mkdir(parents=True)
    agy_hooks_path.write_text(json.dumps({"other-hook": {"PreInvocation": []}}), encoding="utf-8")

    codex_hooks_path = fake_home / ".codex" / "hooks.json"
    codex_hooks_path.parent.mkdir(parents=True)
    codex_hooks_path.write_text(
        json.dumps({"hooks": {"UserPromptSubmit": [{"hooks": [{"type": "command", "command": "echo keep"}]}]}}),
        encoding="utf-8",
    )

    custom_g001 = fake_home / ".gemini" / "config" / "zero-rework-data" / "lessons" / "G001-page-evaluate-no-timeout-kwarg.json"
    custom_g001.parent.mkdir(parents=True)
    custom_g001.write_text('{"id": "G001", "custom_marker": true}\n', encoding="utf-8")

    # 连续运行两次安装，验证幂等与跨端保留。
    installer.install(home=fake_home, run_audit=False)
    installer.install(home=fake_home, run_audit=False)

    assert (fake_home / ".gemini" / "config" / "skills" / "zero-rework" / "SKILL.md").is_file()
    assert (fake_home / ".agents" / "skills" / "zero-rework" / "SKILL.md").is_file()
    assert json.loads(custom_g001.read_text(encoding="utf-8"))["custom_marker"] is True

    agy_merged = json.loads(agy_hooks_path.read_text(encoding="utf-8"))
    assert "other-hook" in agy_merged and "zero-rework" in agy_merged
    codex_merged = json.loads(codex_hooks_path.read_text(encoding="utf-8"))
    ups = codex_merged["hooks"]["UserPromptSubmit"]
    assert len(ups) == 2 and any("echo keep" in json.dumps(item) for item in ups)

    # 校验 Windows（含空格路径）与 POSIX 命令拼接格式。
    assert installer.format_hook_command(r"C:\Program Files\Python\python.exe", Path(r"C:\a b\lessons.py"), "hook", "codex", is_windows=True).startswith('""')
    assert "'" in installer.format_hook_command("/usr/bin/python3", Path("/Users/a b/lessons.py"), "hook", "antigravity", is_windows=False)

    # 校验 sync_lessons.py 仅同步全局 G###，绝不同步 projects/*/P###。
    proj_p = fake_home / ".gemini" / "config" / "zero-rework-data" / "projects" / "secret-proj" / "lessons" / "P001-secret.json"
    proj_p.parent.mkdir(parents=True)
    proj_p.write_text('{"id": "P001"}\n', encoding="utf-8")
    new_g = fake_home / ".gemini" / "config" / "zero-rework-data" / "lessons" / "G099-new.json"
    new_g.write_text('{"id": "G099"}\n', encoding="utf-8")

    dst_mirror = tmp_path / "repo_data_mirror"
    synced = syncer.sync_lessons(home=fake_home, dst_data=dst_mirror)
    assert "G099-new.json" in synced
    assert (dst_mirror / "G099-new.json").is_file()
    assert not (dst_mirror / "P001-secret.json").exists()


def test_guarded_dry_run_template_assets_intercept_and_assertions(tmp_path):
    """校验通用 G2/G3 干跑模板：真实图片素材生成、最后一跳拦截与三重硬门禁断言。"""
    import asyncio
    import sys
    import types

    spec = importlib.util.spec_from_file_location("zr_guarded_dry_run", SCRIPTS_DIR / "guarded_dry_run_template.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["zr_guarded_dry_run"] = mod
    spec.loader.exec_module(mod)

    assets = mod.create_realistic_media_assets(tmp_path / "assets")
    assert assets.body_image.is_file() and assets.body_image.read_bytes().startswith(b"\x89PNG")
    assert assets.cover_image.is_file() and assets.cover_image.read_bytes().startswith(b"\x89PNG")

    class _FakeRoute:
        def __init__(self, url: str, method: str, post_data: str = ""):
            self.request = types.SimpleNamespace(url=url, method=method, post_data=post_data)
            self.fulfilled = None
            self.continued = False

        async def fulfill(self, *, status: int, content_type: str, body: str):
            self.fulfilled = (status, content_type, json.loads(body))

        async def continue_(self):
            self.continued = True

    class _FakeContext:
        def __init__(self):
            self.handlers = []

        async def route(self, pattern: str, handler):
            self.handlers.append((pattern, handler))

    async def _run():
        ctx = _FakeContext()

        async def _entry():
            _, handler = ctx.handlers[-1]
            # 1) 非最终提交请求应透传 continue_()
            autosave = _FakeRoute("https://api.example.com/publish", "POST", "save=0")
            await handler(autosave)
            assert autosave.continued is True and autosave.fulfilled is None
            # 2) 最终提交请求应被拦截并回传合成 200 响应
            final_req = _FakeRoute("https://api.example.com/publish", "POST", "save=1")
            await handler(final_req)
            assert final_req.fulfilled is not None and final_req.fulfilled[0] == 200
            return {
                "outcome": "SUBMITTED",
                "reference": final_req.fulfilled[2]["data"]["id"],
                "blocked": False,
                "stages": ["upload", "checkpoint", "receipt"],
            }

        report = await mod.run_guarded_dry_run(
            ctx,
            run_entry=_entry,
            guard_pattern="**/publish*",
            is_final_submit=lambda req: "save=1" in (req.post_data or ""),
            mock_response_body={"code": 0, "data": {"id": "dryrun-9001"}},
            expected_outcome="SUBMITTED",
            require_intercept=True,
        )
        assert report.outcome == "SUBMITTED"
        assert report.reference == "dryrun-9001"
        assert len(report.intercepted_writes) == 1

        # 验证三重硬门禁在 blocked=True / 缺少拦截 / 缺少 reference 时必须报错。
        for bad in (
            mod.DryRunReport(mode="G3", outcome="SUBMITTED", reference="1", blocked=True, intercepted_writes=[{"url": "x"}]),
            mod.DryRunReport(mode="G3", outcome="SUBMITTED", reference="1", blocked=False, intercepted_writes=[]),
            mod.DryRunReport(mode="G3", outcome="SUBMITTED", reference="", blocked=False, intercepted_writes=[{"url": "x"}]),
        ):
            try:
                mod.assert_dry_run_report(bad, expected_outcome="SUBMITTED", require_intercept=True)
            except AssertionError:
                pass
            else:
                raise AssertionError(f"Expected AssertionError for {bad}")

    asyncio.run(_run())


def test_audit_invalid_date_unknown_global_tag_and_global_refs(tmp_path, monkeypatch):
    """校验 audit 可识别非法日期、未注册全局标签与全局经验误绑定单项目 refs。"""
    lessons, data_root = _load_lessons(tmp_path, monkeypatch, seed_global=True)
    bad_g = data_root / "lessons" / "G099-bad-audit.json"
    bad_g.write_text(
        json.dumps({
            "id": "G099",
            "title": "测试非法全局经验",
            "status": "active",
            "severity": "warn",
            "scope": {"tags": ["unregistered-tag"], "areas": [], "paths": []},
            "keywords": ["audit"],
            "symptom": "症状",
            "root_cause": "根因",
            "rule": "规则",
            "detect": [],
            "enforcement": {"level": "note", "refs": ["services/core/tests/fake.py"]},
            "occurrences": ["2026-12-01"],
            "last_verified": "not-a-date",
        }, ensure_ascii=False),
        encoding="utf-8",
    )
    errors, advice = lessons.audit(REPO_ROOT)
    assert any("last_verified 日期格式非法" in err for err in errors)
    assert any("unregistered-tag" in adv for adv in advice)
    assert any("CLEAN G099" in adv for adv in advice)


def test_noop_stale_state_pruning_and_hook_error_logging(tmp_path, monkeypatch, capsys):
    """校验 noop 清除同工作区收尾提醒、过期会话状态清理与钩子异常诊断日志。"""
    import os

    lessons, _ = _load_lessons(tmp_path, monkeypatch)
    ws = tmp_path / "noop_proj"
    src = ws / "app.py"
    ws.mkdir()

    assert lessons.hook_payload(json.dumps({
        "conversationId": "conv-noop",
        "workspacePaths": [str(ws)],
        "lastUserInput": "修复登录超时报错",
    }, ensure_ascii=False)) == {}
    src.write_text("print('fixed')\n", encoding="utf-8")

    # 执行 noop 后，即使代码有改动，Stop 钩子也不再打扰。
    assert lessons.main(["noop", "--workspace", str(ws), "--reason", "常规修复"]) == 0
    assert lessons.stop_hook_payload(json.dumps({
        "conversationId": "conv-noop",
        "workspacePaths": [str(ws)],
        "terminationReason": "NO_TOOL_CALL",
        "fullyIdle": True,
    })) == {}

    # 制造一个 20 天前的旧状态文件：24h 节流窗口内跳过目录遍历，超过 24h 后触发清理。
    stale_file = lessons.lesson_hooks.state_dir() / "very_old_session.json"
    stale_file.write_text("{}", encoding="utf-8")
    old_ts = stale_file.stat().st_mtime - 20 * 86400
    os.utime(stale_file, (old_ts, old_ts))
    lessons.hook_payload(json.dumps({"conversationId": "conv-fresh-1", "workspacePaths": [str(ws)], "lastUserInput": "hi"}))
    assert stale_file.exists()
    marker = lessons.lesson_hooks.state_dir() / ".last_prune"
    assert marker.is_file()
    os.utime(marker, (marker.stat().st_mtime - 25 * 3600, marker.stat().st_mtime - 25 * 3600))
    lessons.hook_payload(json.dumps({"conversationId": "conv-fresh-2", "workspacePaths": [str(ws)], "lastUserInput": "hi"}))
    assert not stale_file.exists()

    # 模拟 hook_payload 内部异常，验证返回 {} 且 last_error.log 有诊断记录。
    capsys.readouterr()
    monkeypatch.setattr(lessons, "hook_payload", lambda *_a, **_kw: (_ for _ in ()).throw(RuntimeError("boom-test")))
    monkeypatch.setattr(lessons.sys, "stdin", type("S", (), {"read": staticmethod(lambda: "{}")})())
    assert lessons.main(["hook"]) == 0
    assert capsys.readouterr().out.strip() == "{}"
    err_log = lessons.lesson_hooks.state_dir() / "last_error.log"
    assert err_log.is_file() and "RuntimeError: boom-test" in err_log.read_text(encoding="utf-8")


def test_probe_kit_network_recorder_and_write_probe_summary(tmp_path):
    """校验 NetworkRecorder 拦截/脱敏/记录响应读取错误，以及 write_probe_summary 合并落盘。"""
    import asyncio
    import types

    spec = importlib.util.spec_from_file_location("zr_probe_kit", SCRIPTS_DIR / "probe_kit.py")
    pk = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(pk)

    class _FakePage:
        def __init__(self):
            self.listeners = {}
            self.routes = []
            self.frames = []

        def on(self, event: str, cb):
            self.listeners.setdefault(event, []).append(cb)

        async def route(self, pattern: str, cb):
            self.routes.append((pattern, cb))

    class _FakeRoute:
        def __init__(self, url: str, method: str, post_data: str):
            self.request = types.SimpleNamespace(url=url, method=method, post_data=post_data)
            self.aborted = None
            self.fell_back = False

        async def abort(self, code: str = "failed"):
            self.aborted = code

        async def fallback(self):
            self.fell_back = True

    class _OkResp:
        def __init__(self, url: str, method: str, post_data: str, status: int, body_bytes: bytes):
            self.request = types.SimpleNamespace(url=url, method=method, post_data=post_data)
            self.status = status
            self._body = body_bytes

        async def body(self) -> bytes:
            return self._body

    class _BrokenResp:
        def __init__(self, url: str):
            self.request = types.SimpleNamespace(url=url, method="POST", post_data='{"a":1}')
            self.status = 200

        async def body(self) -> bytes:
            raise RuntimeError("Target page, context or browser has been closed")

    async def _run():
        page = _FakePage()
        trace = tmp_path / "trace.jsonl"
        rec = pk.NetworkRecorder(page, trace, block_patterns=[r'"action":"publish"'])
        await rec.attach()

        rec.set_phase("fill", action="autosave")
        autosave_route = _FakeRoute("https://api.example.com/save", "POST", '{"action":"draft","token":"secret-xyz"}')
        await page.routes[0][1](autosave_route)
        assert autosave_route.fell_back is True
        await page.listeners["response"][0](
            _OkResp("https://api.example.com/save", "POST", '{"action":"draft","token":"secret-xyz"}', 200, b'{"code":0,"id":"d1"}')
        )

        rec.set_phase("pre_submit", action="publish_now")
        pub_route = _FakeRoute("https://api.example.com/save", "POST", '{"action":"publish"}')
        await page.routes[0][1](pub_route)
        assert pub_route.aborted == "blockedbyclient"

        await page.listeners["response"][0](_BrokenResp("https://api.example.com/redirected"))

        rows = [json.loads(line) for line in trace.read_text(encoding="utf-8").splitlines() if line.strip()]
        assert len(rows) == 3
        assert "token" not in rows[0]["request_scalars"]
        assert rows[1]["blocked"] is True
        assert rows[2]["response_error"] == "RuntimeError"

        summary = pk.write_probe_summary(
            "demo",
            out_path=tmp_path / "probe_summary_demo.json",
            round_name="round2",
            identity={"host": "api.example.com"},
            stages={"open": [{"frame": 0, "fileInputs": [{"i": 0, "visible": False}], "editables": [], "dialogs": [], "controls": []}]},
            trace_path=trace,
            notes=["ok"],
        )
        data = json.loads(summary.read_text(encoding="utf-8"))
        assert data["rounds_completed"] == ["round2"]
        assert data["write_endpoints"][0]["discriminators"]["action"] == ['"draft"', '"publish"']

    asyncio.run(_run())


def test_two_round_probe_template_round1_awaits_pending_tasks_and_logs_errors(tmp_path):
    """校验 two_round_probe_template.run_round1 会等待异步 response 任务并记录读取异常。"""
    import asyncio
    import types

    spec = importlib.util.spec_from_file_location("zr_two_round", SCRIPTS_DIR / "two_round_probe_template.py")
    tr = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tr)

    class _FakeFrame:
        url = "https://example.com/editor"

        async def evaluate(self, _js: str, stage: str):
            return {"stage": stage, "url": self.url, "fileInputs": [], "editables": [], "dialogs": [], "controls": [], "iframes": []}

    class _FakeResp:
        def __init__(self, url: str, broken: bool):
            self.url = url
            self.status = 200
            self.request = types.SimpleNamespace(resource_type="xhr", method="GET")
            self._broken = broken

        async def text(self) -> str:
            await asyncio.sleep(0.01)
            if self._broken:
                raise RuntimeError("cache evicted")
            return '{"items":[],"total":0}'

    class _FakePage:
        def __init__(self):
            self.url = "https://example.com/editor"
            self.frames = [_FakeFrame()]
            self.listeners = {}

        def on(self, event: str, cb):
            self.listeners.setdefault(event, []).append(cb)

        def remove_listener(self, event: str, cb):
            if cb in self.listeners.get(event, []):
                self.listeners[event].remove(cb)

        async def goto(self, url: str, *, wait_until: str, timeout: int):
            self.url = url
            for cb in list(self.listeners.get("response", [])):
                cb(_FakeResp("https://example.com/api/works", broken=False))
                cb(_FakeResp("https://example.com/api/broken", broken=True))

        async def wait_for_timeout(self, _ms: int):
            await asyncio.sleep(0)

    async def _run():
        page = _FakePage()
        summary_file = await tr.run_round1(
            page,
            editor_url="https://example.com/editor",
            list_urls=[],
            out_dir=tmp_path,
            platform="demo",
        )
        data = json.loads(summary_file.read_text(encoding="utf-8"))
        assert page.listeners.get("response", []) == []
        assert any(ep["url"] == "https://example.com/api/works" and ep["top_keys"] == ["items", "total"] for ep in data["read_endpoints"])
        assert any("read_response_error:https://example.com/api/broken:RuntimeError" in n for n in data["notes"])

    asyncio.run(_run())


def test_guarded_dry_run_unroutes_fallback_and_binary_post_data(tmp_path):
    """校验干跑模板退出时自动 unroute、透传优先走 fallback、且二进制 post_data 不崩溃。"""
    import asyncio
    import sys

    spec = importlib.util.spec_from_file_location("zr_guarded_dry_run_2", SCRIPTS_DIR / "guarded_dry_run_template.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["zr_guarded_dry_run_2"] = mod
    spec.loader.exec_module(mod)

    class _BinaryReq:
        url = "https://api.example.com/upload"
        method = "POST"

        @property
        def post_data(self) -> str:
            raise UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid")

    class _RouteWithFallback:
        def __init__(self, req):
            self.request = req
            self.fell_back = False
            self.fulfilled = None

        async def fallback(self):
            self.fell_back = True

        async def fulfill(self, *, status: int, content_type: str, body: str):
            self.fulfilled = (status, content_type, json.loads(body))

    class _Ctx:
        def __init__(self):
            self.active = []
            self.unrouted = []

        async def route(self, pattern: str, handler):
            self.active.append((pattern, handler))

        async def unroute(self, pattern: str, handler):
            self.unrouted.append((pattern, handler))
            self.active = [(p, h) for p, h in self.active if (p, h) != (pattern, handler)]

    async def _run():
        ctx = _Ctx()

        async def _entry():
            _, handler = ctx.active[-1]
            # 1) 非最终提交走 fallback
            r1 = _RouteWithFallback(_BinaryReq())
            await handler(r1)
            assert r1.fell_back is True
            # 2) 最终提交为二进制载荷时安全记录为 <binary>
            r2 = _RouteWithFallback(_BinaryReq())
            r2.request.url = "https://api.example.com/publish"
            await handler(r2)
            assert r2.fulfilled is not None
            return {"outcome": "SUBMITTED", "reference": "ok-1", "blocked": False}

        report = await mod.run_guarded_dry_run(
            ctx,
            run_entry=_entry,
            guard_pattern="**/api/**",
            is_final_submit=lambda req: req.url.endswith("/publish"),
            mock_response_body={"code": 0},
            expected_outcome="SUBMITTED",
            require_intercept=True,
        )
        assert report.intercepted_writes[0]["post_data_preview"] == "<binary>"
        assert ctx.active == [] and len(ctx.unrouted) == 1

    asyncio.run(_run())


def test_install_status_uninstall_config_merge_and_sync_conflict(tmp_path):
    """校验 install.py 配置深度合并/--status/--uninstall 与 sync_lessons.py 同编号冲突检测。"""
    spec_i = importlib.util.spec_from_file_location("zr_installer_2", REPO_ROOT / "install.py")
    installer = importlib.util.module_from_spec(spec_i)
    spec_i.loader.exec_module(installer)

    spec_s = importlib.util.spec_from_file_location("zr_syncer_2", REPO_ROOT / "sync_lessons.py")
    syncer = importlib.util.module_from_spec(spec_s)
    spec_s.loader.exec_module(syncer)

    fake_home = tmp_path / "home"
    (fake_home / ".codex").mkdir(parents=True)
    # 预置旧版 _config.json 与自定义保留标签
    cfg_path = fake_home / ".gemini" / "config" / "zero-rework-data" / "lessons" / "_config.json"
    cfg_path.parent.mkdir(parents=True)
    cfg_path.write_text(json.dumps({
        "tag_aliases": {"custom-tag": ["my-alias"], "playwright": ["custom-pw"]},
        "rework_patterns": ["custom-rework"],
        "max_inject": 9,
    }, ensure_ascii=False), encoding="utf-8")

    installer.install(home=fake_home, run_audit=False)
    merged_cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    assert "windows-cli" in merged_cfg["tag_aliases"]
    assert "custom-tag" in merged_cfg["tag_aliases"]
    assert "custom-pw" in merged_cfg["tag_aliases"]["playwright"]
    assert merged_cfg["max_inject"] == 9  # 保留本机已有标量覆盖

    st = installer.check_status(home=fake_home)
    assert st["agy_synced"] is True and st["codex_synced"] is True
    assert st["agy_hook_ok"] is True and st["codex_hook_ok"] is True

    # 校验同编号不同文件名冲突：默认抛 SystemExit，--force 允许替换
    dst_mirror = tmp_path / "mirror"
    dst_mirror.mkdir()
    (dst_mirror / "G099-old-name.json").write_text('{"id":"G099"}\n', encoding="utf-8")
    (cfg_path.parent / "G099-new-name.json").write_text('{"id":"G099"}\n', encoding="utf-8")
    with pytest.raises(SystemExit):
        syncer.sync_lessons(home=fake_home, dst_data=dst_mirror, force=False, run_audit=False)
    syncer.sync_lessons(home=fake_home, dst_data=dst_mirror, force=True, run_audit=False)
    assert not (dst_mirror / "G099-old-name.json").exists()
    assert (dst_mirror / "G099-new-name.json").is_file()

    # 卸载后技能与钩子清除，但本机经验数据保留
    installer.uninstall(home=fake_home)
    assert not (fake_home / ".gemini" / "config" / "skills" / "zero-rework").exists()
    assert not (fake_home / ".agents" / "skills" / "zero-rework").exists()
    assert cfg_path.is_file()


def test_corrupted_zero_byte_state_recovery_and_atomic_write(tmp_path, monkeypatch):
    """校验 0 字节/损坏状态文件自动自愈、带 BOM 输入兼容及原子写不留临时文件。"""
    lessons, _ = _load_lessons(tmp_path, monkeypatch)
    ws = tmp_path / "recover_proj"
    ws.mkdir()

    # 1. 预置 0 字节会话状态文件，验证 hook_payload（带 UTF-8 BOM）自动自愈并正常召回
    sfile1 = lessons.lesson_hooks.state_path("conv-zero-byte")
    sfile1.write_text("", encoding="utf-8")
    out1 = lessons.hook_payload("\ufeff" + json.dumps({
        "conversationId": "conv-zero-byte",
        "workspacePaths": [str(ws)],
        "lastUserInput": "Windows Python ZoneInfo Asia/Shanghai 时区报错",
    }, ensure_ascii=False))
    assert "injectSteps" in out1
    assert "G016" in out1["injectSteps"][0]["systemMessage"]["systemMessage"]
    rebuilt = json.loads(sfile1.read_text(encoding="utf-8"))
    assert "G016" in rebuilt["shown"]

    # 2. 预置损坏 JSON 会话状态文件，验证 stop_hook_payload（带 UTF-8 BOM）不崩溃且写回合法 JSON
    sfile2 = lessons.lesson_hooks.state_path("conv-broken-json")
    sfile2.write_text("{broken", encoding="utf-8")
    out2 = lessons.stop_hook_payload("\ufeff" + json.dumps({
        "conversationId": "conv-broken-json",
        "workspacePaths": [str(ws)],
        "terminationReason": "NO_TOOL_CALL",
        "fullyIdle": True,
    }))
    assert out2 == {}
    assert isinstance(json.loads(sfile2.read_text(encoding="utf-8")), dict)
    assert list(lessons.lesson_hooks.state_dir().glob("*.tmp")) == []


def test_hook_multi_session_isolation_and_scoped_noop(tmp_path, monkeypatch):
    """校验跨会话回合基线隔离与 noop --conversation 仅作用于目标会话。"""
    lessons, _ = _load_lessons(tmp_path, monkeypatch)
    ws = tmp_path / "multi_sess"
    (ws / "a.py").parent.mkdir(parents=True, exist_ok=True)
    file_a = ws / "a.py"
    file_b = ws / "b.py"
    file_a.write_text("a = 1\n", encoding="utf-8")
    file_b.write_text("b = 1\n", encoding="utf-8")

    # 1. 会话 A 先改了 a.py，随后会话 B 开启排障新回合：基线隔离使 B 未改代码时 Stop 静默 {}。
    assert lessons.hook_payload(json.dumps({
        "conversationId": "conv-a", "workspacePaths": [str(ws)], "lastUserInput": "修复文件 A 的按钮报错",
    }, ensure_ascii=False)) == {}
    file_a.write_text("a = 2\n", encoding="utf-8")

    assert lessons.hook_payload(json.dumps({
        "conversationId": "conv-b", "workspacePaths": [str(ws)], "lastUserInput": "修复文件 B 的超时报错",
    }, ensure_ascii=False)) == {}
    assert lessons.stop_hook_payload(json.dumps({
        "conversationId": "conv-b", "workspacePaths": [str(ws)],
        "terminationReason": "NO_TOOL_CALL", "fullyIdle": True,
    })) == {}

    # 2. 会话 B 改了 b.py 后：如果只对 conv-a 执行 noop --conversation，conv-b 仍应在 Stop 时触发一次收尾提醒。
    file_b.write_text("b = 2\n", encoding="utf-8")
    assert lessons.main(["noop", "--workspace", str(ws), "--conversation", "conv-a", "--reason", "仅销账 A"]) == 0
    stop_b1 = lessons.stop_hook_payload(json.dumps({
        "conversationId": "conv-b", "workspacePaths": [str(ws)],
        "terminationReason": "NO_TOOL_CALL", "fullyIdle": True,
    }))
    assert stop_b1.get("decision") == "continue" and "b.py" in stop_b1.get("reason", "")
    # 同一改动第二次 Stop 保持静默；新改代码后对 conv-b 执行 noop --conversation 可销账。
    assert lessons.stop_hook_payload(json.dumps({
        "conversationId": "conv-b", "workspacePaths": [str(ws)],
        "terminationReason": "NO_TOOL_CALL", "fullyIdle": True,
    })) == {}
    file_b.write_text("b = 3\n", encoding="utf-8")
    assert lessons.main(["noop", "--workspace", str(ws), "--conversation", "conv-b", "--reason", "常规修复"]) == 0
    assert lessons.stop_hook_payload(json.dumps({
        "conversationId": "conv-b", "workspacePaths": [str(ws)],
        "terminationReason": "NO_TOOL_CALL", "fullyIdle": True,
    })) == {}


def test_recall_word_boundary_self_indexed_tag_path_subtokens_and_specificity(tmp_path, monkeypatch):
    """校验英文词边界防误召回、未注册标签自建索引、路径子分词与高辨识度关键词加权。"""
    lessons, data_root = _load_lessons(tmp_path, monkeypatch, seed_global=False)
    global_dir = data_root / "lessons"
    (global_dir / "_config.json").write_text(
        json.dumps({"tag_aliases": {"playwright": ["playwright"]}}, ensure_ascii=False),
        encoding="utf-8",
    )

    def _write_g(gid: str, title: str, *, tags: list[str], keywords: list[str], rule: str) -> None:
        (global_dir / f"{gid}-lesson.json").write_text(json.dumps({
            "id": gid, "title": title, "status": "active", "severity": "warn",
            "scope": {"tags": tags, "areas": [], "paths": []},
            "keywords": keywords, "symptom": title, "root_cause": title, "rule": rule,
            "detect": [], "enforcement": {"level": "note", "refs": []},
            "occurrences": ["2026-12-01"], "last_verified": "2026-12-01",
        }, ensure_ascii=False), encoding="utf-8")

    # 1. 短关键词 "go" 与 "goroutine" 仅在词边界命中（score>=2 才召回）：
    #    "google logo good goroutine" 仅命中 goroutine 得 1 分 (<2) 不召回；"go goroutine hang" 命中 2 个得 2 分召回。
    _write_g("G001", "Go 协程必须加 context 超时", tags=[], keywords=["go", "goroutine"], rule="传入 ctx")
    # 2. 未在 _config.json 注册的自定义 tag（"unlisted_stack" + "custom_tag"），借助自建索引在文本/路径中召回。
    _write_g("G002", "自定义堆栈标签自索引", tags=["unlisted_stack", "custom_tag"], keywords=[], rule="自建索引命中")
    # 3. 路径子分词：playwright/click_helper.py 切出 playwright 与 click_helper（含 click/helper）
    _write_g("G003", "Playwright 通用交互防坑", tags=["playwright"], keywords=["超时"], rule="泛化规则")
    # 4. 高辨识度错误码 / snake_case 标识符（+3 权重），同等命中下排序应高于泛化关键词（+1）。
    _write_g("G004", "Playwright TIMEOUT_ERR_422 处理", tags=["playwright"], keywords=["TIMEOUT_ERR_422"], rule="精确错误码规则")

    ws = tmp_path / "recall_proj"
    ws.mkdir()

    assert [i["id"] for i in lessons.recall(workspace=ws, text="google logo looks good goroutine")] == []
    assert [i["id"] for i in lessons.recall(workspace=ws, text="go goroutine hang")] == ["G001"]
    assert [i["id"] for i in lessons.recall(workspace=ws, text="排查 unlisted_stack 问题")] == ["G002"]
    assert [i["id"] for i in lessons.recall(workspace=ws, paths=["src/playwright/click_helper.py"])] == ["G003", "G004"]

    ranked = lessons.recall(workspace=ws, text="playwright 超时 报错 TIMEOUT_ERR_422")
    assert [i["id"] for i in ranked[:2]] == ["G004", "G003"]


def test_chinese_dedup_ignores_stop_bigrams_and_catches_real_dups(tmp_path, monkeypatch):
    """校验仅共享高频中文停用二元词的无关经验不误判重复，真实近义重复仍拦住。"""
    lessons, _ = _load_lessons(tmp_path, monkeypatch, seed_global=False)
    ws = tmp_path / "dedup_proj"
    ws.mkdir()

    assert lessons.main([
        "add", "--workspace", str(ws), "--layer", "global",
        "--title", "视频上传超时导致发布失败必须检查草稿列表回写签名",
        "--rule", "检查草稿列表接口返回值与签名", "--symptom", "提交超时失败", "--root-cause", "未回查草稿列表",
        "--tags", "playwright", "--keywords", "草稿列表,回写,签名",
    ]) == 0
    # 仅复用高频停用二元组（视频/发布/平台/弹窗/上传/超时/点击/失败/处理/页面/状态/接口/必须 等），实际讲全新机制（剪贴板图像压缩）
    assert lessons.main([
        "add", "--workspace", str(ws), "--layer", "global",
        "--title", "视频发布平台弹窗点击上传超时失败需要处理页面剪贴板位图",
        "--rule", "先压缩内存剪贴板位图后再写入", "--symptom", "剪贴板位图过大卡死", "--root-cause", "未做 PNG/JPEG 体积缩放",
        "--tags", "playwright", "--keywords", "剪贴板,位图,压缩",
    ]) == 0
    # 真正语义重复的条目仍被拦下（返回码 3）
    assert lessons.main([
        "add", "--workspace", str(ws), "--layer", "global",
        "--title", "视频上传超时发布失败必须检查草稿列表回写签名",
        "--rule", "同上", "--symptom", "同上", "--root-cause", "同上",
        "--tags", "playwright", "--keywords", "草稿列表,回写,签名",
    ]) == 3


def test_summarize_trace_urlencoded_and_secret_redaction(tmp_path):
    """校验 summarize_trace.py 可解析 form-urlencoded 请求体区分参数，并过滤敏感凭据字段。"""
    spec = importlib.util.spec_from_file_location("zr_summarize_form", SCRIPTS_DIR / "summarize_trace.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    har_path = tmp_path / "sample.har"
    har_path.write_text(json.dumps({
        "log": {
            "entries": [
                {
                    "_phase": "save_draft",
                    "_action": "save_draft",
                    "request": {
                        "method": "POST",
                        "url": "https://api.example.com/article/save?v=1",
                        "postData": {"text": "action=draft&title=hello&token=secret-1&password=pw1"},
                    },
                    "response": {"status": 200, "content": {"text": '{"code":0}'}},
                },
                {
                    "_phase": "pre_submit",
                    "_action": "publish_now",
                    "request": {
                        "method": "POST",
                        "url": "https://api.example.com/article/save?v=2",
                        "postData": {"text": "action=publish&title=hello&session_id=sess-9"},
                    },
                    "response": {"status": 200, "content": {"text": '{"code":0}'}},
                },
            ]
        }
    }, ensure_ascii=False), encoding="utf-8")

    report = mod.summarize(har_path, {"POST"})
    assert "同地址多动作冲突" in report
    assert "action=" in report and '"draft"' in report and '"publish"' in report
    assert "secret-1" not in report and "pw1" not in report and "sess-9" not in report


def test_cross_turn_troubleshoot_carry_and_reset(tmp_path, monkeypatch):
    """校验 2 轮排障惯性跨轮保留，且触发 Stop 提醒或消耗完后自动清零防后续误拦。"""
    lessons, _ = _load_lessons(tmp_path, monkeypatch, seed_global=True)
    ws = tmp_path / "carry_proj"
    ws.mkdir()
    code_file = ws / "app.py"
    code_file.write_text("v = 1\n", encoding="utf-8")

    def _hook(text: str):
        return lessons.hook_payload(json.dumps({
            "conversationId": "conv-carry",
            "workspacePaths": [str(ws)],
            "lastUserInput": text,
        }, ensure_ascii=False))

    def _stop(text: str):
        return lessons.stop_hook_payload(json.dumps({
            "conversationId": "conv-carry",
            "workspacePaths": [str(ws)],
            "lastUserInput": text,
            "terminationReason": "NO_TOOL_CALL",
            "fullyIdle": True,
        }, ensure_ascii=False))

    # 第 1 轮命中排障，第 2 轮只读查原因，第 3 轮普通指令动代码 -> Stop 必须提醒
    _hook("这里依然失败，先别改")
    assert _stop("这里依然失败，先别改") == {}
    _hook("帮我看一下")
    assert _stop("帮我看一下") == {}
    _hook("按刚才说的处理")
    code_file.write_text("v = 2\n", encoding="utf-8")
    res = _stop("按刚才说的处理")
    assert res.get("decision") == "continue"

    # 提醒过一次后惯性复位：第 4 轮正常改代码不再弹窗
    _hook("调个按钮边距")
    code_file.write_text("v = 3\n", encoding="utf-8")
    assert _stop("调个按钮边距") == {}


def test_adaptive_missed_trigger_auto_evolve_and_project_tag_registration(tmp_path, monkeypatch):
    """校验未命中词表的真入账会抓漏并攒够 3 条自进化出新词，同时自动注册项目私有标签。"""
    lessons, data_root = _load_lessons(tmp_path, monkeypatch, seed_global=False)
    (data_root / "lessons" / "_config.json").write_text(
        json.dumps({"tag_aliases": {"playwright": ["playwright"]}, "troubleshoot_patterns": ["修复"]}, ensure_ascii=False),
        encoding="utf-8",
    )
    ws = tmp_path / "evolve_proj"
    ws.mkdir()

    # 连续 3 次用内置词表之外的独特口语“又卡死翻车了”并产坑入账（无任何代码修改也不需 Stop）
    prompts = [
        ("会话A遇到又卡死翻车了快救命", "账本锁竞争导致卡死一", "加文件锁超时"),
        ("客户刚说又卡死翻车了怎么弄", "预览弹窗阻塞渲染线程二", "改异步渲染"),
        ("刚才后台又卡死翻车了快看看", "缓存句柄未释放泄漏三", "上下文及时关闭"),
    ]
    for idx, (prompt, title, rule) in enumerate(prompts, 1):
        lessons.hook_payload(json.dumps({
            "conversationId": f"conv-missed-{idx}",
            "workspacePaths": [str(ws)],
            "lastUserInput": prompt,
        }, ensure_ascii=False))
        assert lessons.main([
            "add", "--workspace", str(ws), "--layer", "project",
            "--title", title, "--rule", rule, "--symptom", "页面卡死", "--root-cause", "并发锁死",
            "--platforms", "miniapp_pay", "--keywords", f"pay_kw_{idx}",
        ]) == 0

    cfg = lessons.load_config(ws)
    assert "miniapp_pay" in cfg["project_aliases"]
    assert any("卡死翻车" in p for p in cfg["troubleshoot_patterns"]), cfg["troubleshoot_patterns"]

    # 自进化后的第 4 次再说这句口语，PreInvocation 已可命中排障词表（带进 had_troubleshoot）
    lessons.hook_payload(json.dumps({
        "conversationId": "conv-learned-hit",
        "workspacePaths": [str(ws)],
        "lastUserInput": "今天又卡死翻车了",
    }, ensure_ascii=False))
    state = lessons.lesson_hooks._read_state(lessons.lesson_hooks.state_path("conv-learned-hit"))
    assert state and state["had_troubleshoot"] is True and state["matched_learned"]


def test_adaptive_false_alarm_circuit_breaker_and_capacity_eviction(tmp_path, monkeypatch):
    """校验误报达阈值自动熔断移入忽略名单，以及超出 20 词上限时自动淘汰低效旧词。"""
    lessons, data_root = _load_lessons(tmp_path, monkeypatch, seed_global=False)
    ws = tmp_path / "breaker_proj"
    ws.mkdir()
    src = ws / "worker.py"
    src.write_text("n = 1\n", encoding="utf-8")
    proj_dir = data_root / "projects" / ws.name / "lessons"

    # 1. 手动加一个容易误报的动态词“加个封面”，连续 3 次被 noop 销账后自动熔断屏蔽
    assert lessons.main(["evolve", "--workspace", str(ws), "--add", "加个封面"]) == 0
    for round_idx in range(1, 4):
        lessons.hook_payload(json.dumps({
            "conversationId": "conv-fa",
            "workspacePaths": [str(ws)],
            "lastUserInput": f"第{round_idx}次需求：加个封面按钮",
        }, ensure_ascii=False))
        src.write_text(f"n = {round_idx + 1}\n", encoding="utf-8")
        assert lessons.main(["noop", "--workspace", str(ws), "--conversation", "conv-fa", "--reason", "正常需求"]) == 0

    cfg_after_trip = lessons.load_config(ws)
    assert "加个封面" not in cfg_after_trip["learned_patterns"]
    assert "加个封面" in cfg_after_trip["suppressed_patterns"]

    # 2. 塞满 20 个动态词并给 19 个设为高命中，1 个设为低效；加入第 21 个时应精准淘汰低效词
    for i in range(19):
        lessons.lesson_adaptive.add_learned_pattern(proj_dir, f"高频词{i:02d}", today="2026-12-01")
    lessons.lesson_adaptive.add_learned_pattern(proj_dir, "低效废词", today="2025-01-01")
    pcfg = json.loads((proj_dir / "_config.json").read_text(encoding="utf-8"))
    for i in range(19):
        pcfg["learned_patterns"][f"高频词{i:02d}"]["confirmed"] = 5
    pcfg["learned_patterns"]["低效废词"]["confirmed"] = 0
    pcfg["learned_patterns"]["低效废词"]["false_alarm"] = 2
    (proj_dir / "_config.json").write_text(json.dumps(pcfg, ensure_ascii=False, indent=2), encoding="utf-8")

    ok, evicted = lessons.lesson_adaptive.add_learned_pattern(proj_dir, "第21个新词", today="2026-12-05")
    assert ok is True and evicted == "低效废词"
    final_learned = lessons.load_config(ws)["learned_patterns"]
    assert len(final_learned) == 20 and "第21个新词" in final_learned and "低效废词" not in final_learned


def test_adaptive_evolve_promote_and_audit_hint(tmp_path, monkeypatch):
    """校验高置信项目动态词会在 audit 提示晋升，且 evolve --promote 可升入全局词表。"""
    lessons, data_root = _load_lessons(tmp_path, monkeypatch, seed_global=False)
    (data_root / "lessons" / "_config.json").write_text(
        json.dumps({"rework_patterns": [], "troubleshoot_patterns": []}, ensure_ascii=False),
        encoding="utf-8",
    )
    ws = tmp_path / "promote_proj"
    ws.mkdir()
    assert lessons.main(["evolve", "--workspace", str(ws), "--add", "白屏卡住"]) == 0
    for idx in range(3):
        lessons.hook_payload(json.dumps({
            "conversationId": f"conv-prom-{idx}",
            "workspacePaths": [str(ws)],
            "lastUserInput": f"第{idx}次打开直接白屏卡住",
        }, ensure_ascii=False))
        assert lessons.main([
            "add", "--workspace", str(ws), "--layer", "project", "--force",
            "--title", f"白屏卡住场景{idx}", "--rule", "检查资源异常", "--symptom", "白屏卡住", "--root-cause", "脚本超时",
            "--tags", "playwright", "--keywords", f"kw_prom_{idx}",
        ]) == 0

    _errors, advice = lessons.audit(ws)
    assert any("PROMOTE_PATTERN '白屏卡住'" in item for item in advice), advice

    assert lessons.main(["evolve", "--workspace", str(ws), "--promote", "白屏卡住"]) == 0
    gcfg = json.loads((data_root / "lessons" / "_config.json").read_text(encoding="utf-8"))
    assert "白屏卡住" in gcfg["troubleshoot_patterns"]
    assert "白屏卡住" not in lessons.load_config(ws)["learned_patterns"]






