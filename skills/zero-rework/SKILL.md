---
name: zero-rework
description: >-
  跨项目零返工工程规程与双层经验记忆：外部页面/接口先探针取证、二次失败立即止损、单测替身严格对齐真实签名、
  交付前走真实主入口受保护干跑，并在开工前自动召回与排障收尾自动沉淀全局/项目双层经验。
---

# 零返工工程规程（Zero-Rework）

反复返工的根源只有三个：**凭猜测写代码、用同样凭猜测编造的假数据跑测试、把用户当测试员一层层试错**。
本规程将开发收敛为**实测取证 → 一次写对 → 真实主入口自测**，并维护「全局共性（`G###`）+ 项目私有（`P###`）」双层经验库——所有经验统一存放在本机全局数据目录，**零污染任何业务仓库**，支持 Antigravity 与 OpenAI Codex 双端共享复用。

## 五条工程铁律

1. **严禁盲猜选择器、接口与协议字段**：凡涉及外部网页、第三方接口、跨进程通信或底层框架 API，所有 URL、请求方法、区分字段、响应结构、DOM 选择器与函数签名，必须来自实测探针或源码签名核验，不得凭印象猜测。
2. **绝不拿用户当测试员**：未通过交付门禁 G1–G5 前，严禁告知用户“已修好，请测试”。因缺少登录态、验证码拦截或无真实环境无法执行的门禁，必须在交付说明中如实列为“未验证项”。
3. **两振熔断止损，禁止盲改第三次**：同一功能连续两次未修好，或用户反馈“还是不行 / 依然存在 / 又失败了”，立即切换至 **Workflow B（两振止损）**；未定位出确切故障边界前，严禁继续打猜测性补丁。
4. **生产与账号安全底线**：
   - 探针默认只读，干跑验证必须在最后一跳本地拦截外部写操作，严禁向线上环境发出真实公开提交或脏数据；
   - 严禁抢占正在运行任务的浏览器配置目录或文件锁，操作前先确认资源空闲；
   - 验证过程中若在测试账号后台产生了草稿或上传文件，必须在交付说明中列出，方便用户清理。
5. **禁止静默吞掉异常**：探针、守卫与边界调用捕获宽泛异常时，必须记录失败原因（日志或诊断字段），严禁写出无日志的 `except Exception: return None` 掩盖真实故障（见全局经验 G001、G002）。

## 工作流分流

| 场景 | 适用流程 |
| --- | --- |
| 涉及外部网页、浏览器自动化、请求拦截/回执守卫、登录探针或第三方接口对接 | **Workflow A** |
| 同一问题失败 ≥ 2 次，或用户明确反馈“还是不行 / 依然存在 / 又失败了” | **Workflow B** |
| 纯项目内部前端、后端或桌面端逻辑修改，不涉及外部黑盒系统 | **Workflow C** |

## Workflow A：先探针取证、一次写对、走真实主入口干跑

### A1. 召回经验并核对现有证据（2 分钟）

- 先召回匹配经验：`python "$HOME/.gemini/config/skills/zero-rework/scripts/lessons.py" recall --tags <技术栈标签> --files <拟改文件> --text "<任务描述>"`（全局生命周期钩子通常已在对话开始时自动注入匹配项）。逐条核对落实；若某条不适用需说明原因。
- 先读现有运行日志与报错堆栈，定位报错发生的准确模块、选择器或接口状态码。
- 逐行通读将要扩展或调用的基类、路由编排器与主入口函数，理清提交检查点（Checkpoint）**之前**与**之后**的状态流转和拦截规则。

### A2. 跑一次只读实测探针（5–10 分钟，多目标可并行）

在项目仓库外的临时目录编写探针脚本，复用 [scripts/probe_kit.py](scripts/probe_kit.py)：

```python
from probe_kit import dump_inventory, NetworkRecorder
rec = NetworkRecorder(page, "trace.jsonl", block_patterns=[r"/publish", r'"action":"submit"'])
await rec.attach()
rec.set_phase("open");  print(await dump_inventory(page, "open"))
rec.set_phase("fill");  # 执行填写步骤...
rec.set_phase("upload");  # 打开上传或导入菜单后再次 dump_inventory...
rec.set_phase("save_draft", action="save_draft");  # 触发保存草稿...
rec.set_phase("pre_submit", action="publish_now");  # 触发最终提交（已被本地拦截，不会真实外发）...
```

随后运行 [scripts/summarize_trace.py](scripts/summarize_trace.py) 分析 `trace.jsonl`，逐条消解风险告警，并对照[实测探测核对清单](references/probe-checklist.md)排查隐藏/诱饵上传框、富文本状态模型、二次确认弹窗、遮挡浮层、动态卸载节点、跨域限制与 `HttpOnly` 凭据。

### A3. 动工前锁定四道设计关

- **证据关**：每个选择器、接口地址与请求区分字段均能追溯到探针输出的具体记录。
- **主链路推演关**：将“保存草稿”与“正式提交”等多动作分别代入真实路由/拦截器推演一遍，确认命中顺序、前置写请求放行规则与异常中断行为。
- **动态交互关**：用后即卸载的输入框在循环内逐次重开重取；选完标签主动关闭遮挡浮层；上传后处理裁剪确认窗；点击后的状态轮询兼容页面跳转销毁。
- **测试替身关**：离线测试夹具直接复制抓包中的真实请求/响应结构（含前置自动保存请求）；单测替身（Fake/Mock）严禁使用 `**kwargs` 吞掉未知参数，必须严格镜像真实库函数签名。

### A4. 交付前五道自测门禁

| 门禁 | 通过标准 |
| --- | --- |
| **G1** 离线回归 | 项目单元与集成测试通过，多动作分支均走过真实路由/状态机 |
| **G2** 安全写验证 | 若目标系统支持无副作用的草稿/预检接口，走真实主入口跑通并验真返回回执 |
| **G3** 受保护主入口干跑 | 走**真实业务主入口**完整跑通正式提交流程，仅在网络发出的最后一跳拦截外部写请求并喂回抓包同构响应。详见[受保护干跑指南](references/guarded-dry-run.md) |
| **G4** 工作区整洁 | 临时探针脚本留在项目仓库外，业务仓库零残留杂物，`lessons.py scan` 零错误 |
| **G5** 分层经验归档 | 若排障或探测中解决了可复用的反直觉陷阱，按“共性入全局 `global`、私有入项目 `project`”归档并跑通 `lessons.py audit` |

注意：仅验证到“按钮可点击”或试探点击不报错，**不等于**通过 G3。

## Workflow B：两振熔断止损（二次失败强制切换）

1. **立即停手**：未用证据锁定失败边界前，禁止继续修改业务代码。
2. **一句话定性漏测原因**：明确上一轮自测为何没拦住（例如：“自测绕过了主入口，未触发路由守卫冲突”或“单测替身放过了真实 API 不支持的参数”）。
3. **实测故障边界**：采集报错堆栈、网络抓包与失败瞬间的界面/状态快照，列出“已证实事实 / 待验证假设”对照表。
4. **按类根治**：同步检查同模块其他分支是否有同类缺陷，补齐能复现该故障的回归单测，再完整通过 G1–G5。
5. **沉淀并升级防线**：在收尾时更新经验库——若属已知经验复发，执行 `lessons.py hit <编号>` 并将其防线向静态扫描、单测或底座代码升级；若属新规律，按全局/项目分层执行 `lessons.py add`。

## Workflow C：纯项目内部改动

修改前先核对项目规范、全部调用方、基类契约、数据序列化与现有测试；改动后运行项目回归测试与构建校验，严禁在单测中使用宽泛吞参替身掩盖接口不匹配。

## 双层经验库分流准则（全部外置本机数据目录，零污染业务仓库）

经验库统一由 `$HOME/.gemini/config/skills/zero-rework/scripts/lessons.py` 管理，详细规范见[双层经验闭环说明](references/learning-loop.md)：

| 经验类型 | 存放路径 | 编号前缀 | 判断标准 |
| --- | --- | --- | --- |
| **跨项目共性经验** | `$HOME/.gemini/config/zero-rework-data/lessons/` | `G###` | 框架/语言 API 陷阱、浏览器与 HTTP 通用机制、富文本/上传框/弹窗共性规律、路由幂等与测试替身铁律——换个项目还会遇到 |
| **单项目私有经验** | `$HOME/.gemini/config/zero-rework-data/projects/<项目名>/lessons/` | `P###` | 绑定特定业务站点类名、私有接口路径、特定外部平台怪癖或单项目内部业务规则——按当前工作区目录名自动加载，绝不串味到其他项目，也不污染业务仓库 Git |

常用命令（支持 `--workspace <目录>` 指定目标项目，默认自动识别当前工作区）：

- 事前召回：`python "$HOME/.gemini/config/skills/zero-rework/scripts/lessons.py" recall --tags playwright,modal-overlay --text "点击超时"`
- 新增经验：`python "$HOME/.gemini/config/skills/zero-rework/scripts/lessons.py" add --layer auto|global|project --title ... --rule ... --symptom ... --root-cause ... --tags ... --paths ... --keywords ...`
- 复发记次：`python "$HOME/.gemini/config/skills/zero-rework/scripts/lessons.py" hit G001 --note "..."`
- 免打扰跳过：`python "$HOME/.gemini/config/skills/zero-rework/scripts/lessons.py" noop --reason "常规排障修复，无新增复用陷阱"`
- 静态扫描与巡检：`python "$HOME/.gemini/config/skills/zero-rework/scripts/lessons.py" scan --fail-on error`、`audit`

## 交付报告规范

- **已验证项**：列明已通过的测试与门禁，严格区分**离线测试、本地界面/服务验证与真实外部环境结果**。
- **未验证项**：列明未执行的验证环节及客观原因。
- **测试残留说明**：若有在外部测试环境中留下的草稿或测试数据，逐项列出以便清理。
- **经验复盘**：说明本次应用的经验编号，以及新增（`G###`/`P###`）、复发记次（`hit`）或无需新增（`noop`）的结论；若属返工修复，附上“一句话漏测原因”。

## 参考文档与工具

- [references/probe-checklist.md](references/probe-checklist.md)：外部页面与接口实测探测清单。
- [references/guarded-dry-run.md](references/guarded-dry-run.md)：G3 真实主入口受保护干跑模式与排障对照表。
- [references/learning-loop.md](references/learning-loop.md)：双层经验库、Antigravity/Codex 双端钩子与防线升级规范。
- [scripts/lessons.py](scripts/lessons.py) 与 [scripts/lesson_hooks.py](scripts/lesson_hooks.py)：双层经验管理 CLI 与双端生命周期钩子。
- [scripts/probe_kit.py](scripts/probe_kit.py)：页面节点清单导出与分阶段脱敏网络抓包器。
- [scripts/summarize_trace.py](scripts/summarize_trace.py)：抓包汇总与前置写请求/同地址多动作冲突分析器。
