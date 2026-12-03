# 全局 + 项目双层经验自进化闭环说明

AI 在新对话中会遗忘上次排障踩过的坑，但持久化的结构化经验库不会。为兼顾**跨项目通用复用**、**单项目私有隔离**与**业务仓库零污染**，`zero-rework` 采用全外置双层经验存储架构：

## 一、双层目录与隔离职责

| 层级 | 存储位置 | 编号格式 | 适用内容 | 维护方式 |
| --- | --- | --- | --- | --- |
| **第 1 层：全局共性库** | `$HOME/.gemini/config/zero-rework-data/lessons/` | `G001`, `G002`… | 跨项目通用的框架/语言 API 陷阱、浏览器与 HTTP/CORS 机制、富文本/文件上传/弹窗遮挡共性规律、幂等守卫与单测替身准则 | 本机所有项目与 Antigravity / Codex 共享；可运行 `sync_lessons.py` 同步回 `zero-rework-skill` 仓库做 Git 备份 |
| **第 2 层：项目局部库** | `$HOME/.gemini/config/zero-rework-data/projects/<项目名>/lessons/`（按需创建） | `P001`, `P002`… | 强绑定特定外部站点类名、私有接口地址、特定平台怪癖或当前项目内部业务规则 | 按当前工作区目录名自动匹配加载，绝不泄漏到其他项目，也不在业务仓库内留任何配置文件 |

- 任何业务项目无需创建 `.agents/` 或配置文件；只有向该项目写入私有经验时，`lessons.py add --layer project` 才会在 `$HOME/.gemini/config/zero-rework-data/projects/<项目名>/lessons/` 下按需建目录。
- 执行 `recall`、`scan`、`list`、`show`、`audit` 时，工具自动识别当前项目根目录与目录名，合并读取「全局 `G###` + 当前项目 `P###`（若存在）」。

## 二、Antigravity 与 OpenAI Codex 双端四通道生效机制

| 通道 | 触发时机 | 双端运行机制 |
| --- | --- | --- |
| **事前精准召回（Recall）** | 每轮新用户消息提交前 | Antigravity 通过 `$HOME/.gemini/config/hooks.json` 的 `PreInvocation` 注入 `injectSteps`；Codex 通过 `$HOME/.codex/hooks.json` 的 `UserPromptSubmit` 注入 `hookSpecificOutput.additionalContext`。按技术栈别名、关键词与新改文件路径评分，仅 `score >= 2` 才召回，同轮绝不翻页刷屏 |
| **排障收尾沉淀（Closeout）** | 仅发生过返工或排障修复的回合结束前 | Antigravity `Stop` 返回 `{"decision": "continue", "reason": "..."}`；Codex `Stop` 返回 `{"decision": "block", "reason": "..."}`（遵守 `stop_hook_active` 防循环）。日常顺利对话与纯问答一律静默返回 `{}` 零打扰 |
| **静态扫描门禁（Gate）** | 手动自检或回归前 | 运行 `lessons.py scan --fail-on error`（兼容 Git 仓库与未初始化 Git 的纯目录），自动拦截已知代码级反模式 |
| **健康度巡检（Audit）** | 新增经验时及定期维护 | 运行 `lessons.py audit`：全局 `G###` 校验字段、可召回性与正则，项目 `P###` 额外按当前工作区根目录校验关联源码与测试引用是否存在 |

## 三、如何选择全局还是项目层（`--layer` 分流法则）

运行 `lessons.py add` 时支持 `--layer auto|global|project`（默认 `auto`）：

1. **存全局（`--layer global`）**：问自己一句——“下个月我新开一个完全不同的前端/后端/自动化项目，用同样的技术栈还会踩这个坑吗？”若答案是**会**，脱敏去掉当前项目的专有模块名与业务站点名，提炼为通用规则存入全局库。
2. **存项目（`--layer project`）**：若规则里包含具体业务网站域名/CSS 类名、私有 API 路径或本项目独有模块契约，一律存入项目库，保持全局库纯净。
3. **无需沉淀（`lessons.py noop --reason "..."`）**：若本次排障只是拼写笔误、普通需求变更或一次性配置问题，运行 `noop` 标记已复盘，严禁往经验库塞凑数废话。

## 四、通用技术栈与领域标签规范

全局经验统一使用技术栈与工程领域标签（写入 `scope.tags`），严禁使用 `*` 无条件通配：

- `playwright`：Playwright / Patchright 自动化 API 签名、上下文请求、定位器与等待机制
- `browser-dom`：前端 DOM 交互、动态节点挂载与可见性判定
- `http-cors`：跨源资源共享（CORS）、同源策略与跨子域接口调用
- `auth-cookie`：Cookie 属性（`HttpOnly` / `SameSite`）、登录态保持与编码解析
- `rich-editor`：富文本与受控编辑器状态同步（Draft.js / ProseMirror / Slate / iframe 等）
- `file-upload`：文件上传控件定位、隐藏 `input[type=file]` 与诱饵控件识别
- `modal-overlay`：裁剪确认窗、新手引导遮罩与下拉浮层指针遮挡
- `state-lifecycle`：组件动态卸载重建、页面跳转销毁竞态与前置状态依赖
- `idempotency-guard`：请求拦截守卫、同地址多动作路由消歧、检查点与防重放
- `test-double`：单元测试 Fake / Mock / Stub 签名对齐与真实抓包夹具规范
- `error-handling`：异常捕获粒度、禁止静默吞错与可观测诊断日志
- `e2e-verification`：真实业务主入口受保护干跑与交付前门禁纪律
- `windows-cli`：Windows 命令行（`cmd /c` / PowerShell / 钩子路径）及隔离沙盒桌面交互规律
- `python-runtime`：Python 运行时环境、虚拟环境依赖边界与跨平台时区/编码陷阱
- `react-ui`：React 渲染异常、Portal 定位层与受控表单输入校验规律
- `static-analysis`：AST 子类全检、跨模块未定义符号扫描与编译期静态门禁

## 五、五级防线加固阶梯

| 等级 | 含义 | 目标 |
| --- | --- | --- |
| `code` | 架构或公共封装已从根源上杜绝该类问题 | 最强防线，无需人工记忆 |
| `test` | 回归单测一旦退化立即失败 | 持久守护业务与组件契约 |
| `check` | 配置 `detect` 正则，由 `lessons.py scan` 自动检出 | 静态拦截典型错误写法 |
| `checklist` | 纳入实测探测清单逐项核对 | 防止外部对接遗漏隐蔽环节 |
| `note` | 刚记录的文字备忘 | 观察期，复发 ≥ 2 次时 `audit` 自动提示 `PROMOTE` 升级 |

对经过人工审阅确需保留的特殊兜底代码，可在同行或上一行标注注释 `lesson-ok: G005 <保留原因>`（或 `P001`）显式豁免静态扫描。
