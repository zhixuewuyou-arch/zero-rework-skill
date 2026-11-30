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


