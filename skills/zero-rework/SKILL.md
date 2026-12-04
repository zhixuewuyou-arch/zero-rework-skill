---
name: zero-rework
description: >-
  跨项目零返工工程规程与双层经验记忆：外部页面/接口先探针取证（单平台硬限两轮即止损）、二次失败立即止损、
  单测替身严格对齐真实签名、交付前走真实主入口受保护干跑，并在开工前自动召回与排障收尾自动沉淀全局/项目双层经验。
---

# 零返工工程规程（Zero-Rework）

核心目标：**实测取证 → 两轮止损 → 一次写对 → 真实主入口自测**。双层经验库（全局 `G###` + 项目 `P###`）统一外置本机数据目录，**零污染业务仓库**，Antigravity 与 Codex 双端共享。

## 五条工程铁律

1. **严禁盲猜核心契约，也严禁无限探针**：外部网页/接口的 URL、方法、区分字段、回执字段与核心选择器必须来自实测或源码核验；**单平台浏览器探针硬上限 2 轮**，Round 2 后强制止损进入编码，个别非核心边缘字段直接采用保守默认值并标注 `# TODO(verify-on-live)`。
2. **绝不拿用户当测试员**：未通过交付门禁 G1–G5 前，严禁宣称“已修好，请测试”；受环境限制无法执行的项必须如实列为“未验证项”。
3. **两振熔断止损**：同一问题失败 ≥ 2 次，或用户反馈“还是不行 / 又失败了”，立即切入 **Workflow B**，锁定确切边界前禁止继续盲改。
4. **生产与账号安全底线**：
   - 探针默认只读，正式提交必须在最后一跳本地拦截，**严禁向真实平台发出未拦截的公开写请求**；
   - 严禁抢占运行中的浏览器 Profile 或文件锁（静默探针优先复制 Profile 快照到临时目录）；
   - 测试账号后台若产生草稿或上传文件，交付时必须逐项列出以便清理。
5. **禁止静默吞异常**：探针、守卫与边界调用捕获宽泛异常时必须记录原因，禁止无日志 `except Exception: return None`（见 G001、G002）。

## 工作流分流与多平台会话策略

| 场景 | 适用流程 |
| --- | --- |
| 涉及外部网页、浏览器自动化、请求拦截/回执守卫、登录探针或第三方接口 | **Workflow A** |
| 同一问题失败 ≥ 2 次，或用户明确反馈“还是不行 / 依然存在 / 又失败了” | **Workflow B** |
| 纯项目内部前端、后端或桌面端逻辑修改（不涉及外部黑盒系统） | **Workflow C** |

> **免检放行条款（减负）**：纯本地/前端字段映射、样式、正则与字数校验等不涉及外部页面或外部写接口的改动，直接走 **Workflow C**，跳过探针与真机干跑，仅跑单测与构建即可；但若是修复真实线上缺陷，收尾仍可顺手记一条项目经验（`P###`）。

> **多平台防上下文滚雪球建议**：对接 ≥ 2 个外部平台时，推荐采用**「单平台单会话」**，或**「探针落盘精简摘要 `probe_summary_<platform>.json` 后，新开干净会话直接读摘要编码」**；严禁把大段原始 HTML 或上千行未过滤日志读入会话上下文。

## Workflow A：两轮探针取证 → 一次写对 → 受保护干跑

### A1. 经验召回与基线核对（2 分钟）

- 召回匹配经验：`python "$HOME/.gemini/config/skills/zero-rework/scripts/lessons.py" recall --tags <标签> --files <拟改文件> --text "<任务描述>"`（钩子通常已自动注入，逐条核对落实）。
- 通读待扩展基类、回执守卫与主入口编排，理清提交检查点（Checkpoint）**之前**与**之后**的放行与拦截边界。

### A2. 两轮硬上限只读探针（复用模板，禁止挤牙膏拆轮）

在业务仓库外的临时目录复用 [scripts/two_round_probe_template.py](scripts/two_round_probe_template.py) 与 [scripts/probe_kit.py](scripts/probe_kit.py)（含 `dump_inventory`、`NetworkRecorder`、`write_probe_summary`），**每平台严格限制最多 2 轮**：

- **登录态准备（串行逐个扫码）**：
  - 若宿主软件已有原生账号入口（且沙盒桌面弹窗对用户不可见，见 G014），优先复用已登录 Profile 快照静默运行；
  - 若确需人工扫码登录多个平台，**默认串行逐个弹窗**（扫完一个 → 采集完身份并自动关窗 → 再弹下一个），严禁多平台并发弹窗导致二维码批量过期。
- **Round 1（登录态 + 整页全量快照）**：一次抓取身份接口/可信落点域名、编辑页全量表单/按钮/上传框（含隐藏框）DOM 清单、草稿与作品列表只读接口，落盘 `probe_summary_<platform>.json`。
- **Round 2（合并流程 + 受拦截提交）**：在**单个脚本**内串联素材上传、表单填写、封面/声明弹窗、草稿与正式发布接口拦截（`block_patterns` 必配），更新 `probe_summary_<platform>.json` 并用 [scripts/summarize_trace.py](scripts/summarize_trace.py) 消解风险告警。
- **强制止损红线**：**严禁出现 Stage 2F / 2G / 2H / 2J 式逐字段拆轮重跑**。Round 2 结束后立即进入 A3 编码；个别非核心边缘字段若未 100% 捕获，采用保守默认值并留 `# TODO(verify-on-live)`，禁止为单个边缘字段再开浏览器。
- **精简落盘规范**：编码阶段只读取 `probe_summary_<platform>.json` 与 `summarize_trace.py` 汇总表（仅含接口路径、核心选择器、请求/响应关键字段与拦截结果），不向模型灌入原始 HTML 或全量长日志。

核对细节见 [实测探测核对清单](references/probe-checklist.md)。

### A3. 动工前四道设计关

- **证据关**：核心选择器、接口路径、请求区分字段与响应回执字段均追溯自 `probe_summary_<platform>.json`。
- **守卫推演关**：将 `save_draft` 与 `publish_now` 代入真实路由守卫推演——放行检查点前自动保存/初始化请求；同 URL 多动作按实例预期动作动态裁剪监听规则（G009、G010）。
- **动态交互关**：处理微前端 `expect_file_chooser` 上传、非 `<button>` 确认控件、二次确认弹窗、遮挡浮层收起、用后即卸载节点重取及跳转竞态。
- **测试替身关**：离线单测夹具复制抓包真实结构；Fake/Mock 严禁使用 `**kwargs` 吞参，必须严格镜像真实库签名（G011）。

### A4. 交付前五道自测门禁

| 门禁 | 通过标准 |
| --- | --- |
| **G1** 离线回归 | 单元/集成测试与构建全过，多动作分支均走过真实路由守卫与状态机 |
| **G2** 安全写验证 | 若支持无副作用草稿/预检且具备已登录环境，走真实主入口验真回执 |
| **G3** 受保护干跑 | 复用 [scripts/guarded_dry_run_template.py](scripts/guarded_dry_run_template.py) 走**真实业务主入口**（含真实本地配图与封面数据，禁止空骨架假数据），仅在最后一跳拦截外发写请求并断言 `blocked=False`、`outcome=SUBMITTED`、`reference` 非空（见 [受保护干跑指南](references/guarded-dry-run.md)）。**严禁用离线 mock 单测冒充真机 G2/G3 交付**；若受环境限制未跑真机 G2/G3，必须在交付报告首行显式标注「未跑真机 G2/G3」 |
| **G4** 工作区整洁 | 临时探针留仓库外，业务仓库零杂物，`lessons.py scan --fail-on error` 零错误 |
| **G5** 经验归档 | 将可复用反直觉陷阱按 `global` / `project` 分层执行 `lessons.py add` 或 `hit` / `noop`，并通过 `lessons.py audit` |

## Workflow B：两振熔断止损

1. **立即停手**：锁定失败边界前禁止继续打补丁。
2. **一句话定性漏测原因**：说明上轮自测为何没拦住。
3. **单次实测边界（必抽真实失败载荷）**：优先从本机运行日志与持久化任务数据库提取**本次实际失败任务的真实参数（含缺省字段与历史兼容结构）**喂给 [scripts/guarded_dry_run_template.py](scripts/guarded_dry_run_template.py) 原样复现，抓取报错堆栈、网络记录与页面提示（如 toast 拒收），列出“已证实 / 待验证”；禁止只用理想全量测试数据自测。
4. **按类根治（前置检查与兼容性兜底）**：必填项与空槽位检查必须在提交检查点（Checkpoint）之前完成拦截，避免点提交后被平台前端拒收而误入 `UNKNOWN`；排查同类分支并补齐复现单测后重过 G1–G5。
5. **升级防线**：已知复发执行 `lessons.py hit <编号>` 并上移防线；新规律按分层 `lessons.py add`。

## Workflow C：纯项目内部改动

核对项目规范、调用方、基类契约与现有测试 → 实现改动 → 跑通项目回归与构建校验，禁止宽泛吞参替身。

## 双层经验库分流（外置本机数据目录）

由 `$HOME/.gemini/config/skills/zero-rework/scripts/lessons.py` 统一管理（详见 [双层经验闭环说明](references/learning-loop.md)）：

| 类型 | 路径 | 前缀 | 判定标准 |
| --- | --- | --- | --- |
| **跨项目共性** | `$HOME/.gemini/config/zero-rework-data/lessons/` | `G###` | 框架/浏览器/HTTP 通用陷阱、守卫与测试替身铁律 |
| **单项目私有** | `$HOME/.gemini/config/zero-rework-data/projects/<项目名>/lessons/` | `P###` | 绑定特定业务站点、私有接口或特定平台怪癖 |

常用命令：`recall`、`add --layer auto|global|project ...`、`hit <ID>`、`noop --reason "..."`、`evolve`、`scan --fail-on error`、`audit`。

## 交付报告规范

- **已验证项 / 未验证项**：严格区分**离线测试、本地界面/服务验证与真实平台结果**。
- **测试残留说明**：逐项列出测试账号后台留下的草稿 ID/标题以便清理。
- **经验复盘**：列出本次命中、新增（`G###`/`P###`）或 `noop` 结论。

## 参考文档与工具

- [references/probe-checklist.md](references/probe-checklist.md)：两轮探针核对清单与止损规则。
- [references/guarded-dry-run.md](references/guarded-dry-run.md)：G3 真实主入口受保护干跑模板与排障表。
- [references/learning-loop.md](references/learning-loop.md)：双层经验库与双端生命周期钩子规范。
- [scripts/two_round_probe_template.py](scripts/two_round_probe_template.py)：两轮合并探针可直接复用模板（内置拦截守卫、DOM 采样与精简摘要输出）。
- [scripts/guarded_dry_run_template.py](scripts/guarded_dry_run_template.py)：通用 G2/G3 真实主入口受保护干跑模板（内置真实图片素材生成、最后一跳写拦截与三重硬断言）。
- [scripts/probe_kit.py](scripts/probe_kit.py)：节点清单导出、脱敏抓包器与 `write_probe_summary` 摘要生成器。
- [scripts/summarize_trace.py](scripts/summarize_trace.py)：抓包汇总与前置写请求/同地址多动作冲突分析器。
- [scripts/lessons.py](scripts/lessons.py)、[scripts/lesson_hooks.py](scripts/lesson_hooks.py) 与 [scripts/lesson_adaptive.py](scripts/lesson_adaptive.py)：双层经验 CLI、双端钩子与项目动态词表自进化引擎。
