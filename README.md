# zero-rework 跨项目零返工工程技能

面向前端、后端、桌面端、浏览器自动化及第三方接口对接的通用工程技能，同时兼容 **Windows / macOS / Linux** 与 **Antigravity / OpenAI Codex**，通过「先探针取证 → 两振熔断止损 → 真实主入口受保护干跑 + 双层自动记忆库」避免反复返工，且**零污染任何业务仓库**。

---

## 一、给 AI 智能体的一键安装指令（不用敲命令，直接复制发给 AI）

在另一台电脑（Windows / macOS / Linux）打开 **Antigravity** 或 **OpenAI Codex**，直接复制下面这段话发给 AI，即可全自动完成克隆、双端安装、钩子增量合并与自检：

```text
请帮我把跨项目工程技能仓库 https://github.com/zhixuewuyou-arch/zero-rework-skill.git 安装到本机全局环境（如果本机还没有就克隆到常用工具目录，例如 Windows 放到 D:\Skills\zero-rework-skill，macOS/Linux 放到 ~/Skills/zero-rework-skill；如果已有该目录请先 git pull 更新到最新）。然后用本机 Python 3 运行仓库根目录的 install.py 完成 Antigravity 与 Codex 双端技能安装、hooks.json 增量合并（严禁覆盖已有其他钩子）以及全局经验库增量初始化，最后运行仓库自带自检确认全部通过，并向我汇报安装路径、钩子生效状态与当前经验条数。
```

## 二、给 AI 的一键同步经验指令（把新攒的全局经验推上云端）

平时排障新沉淀的全局共性经验（`G###`）会自动保存在本机全局目录。想备份到 Git 仓库同步给其他电脑时，直接对 AI 说下面这句话即可（项目私有 `P###` 经验不会被同步，安全隔离）：

```text
请运行本地 zero-rework-skill 仓库里的 sync_lessons.py，把本机新沉淀或更新的全局共性经验（仅 G### 与全局 _config.json，绝不同步 projects 下的私有项目经验）同步回仓库的 data/lessons/ 目录，运行一次 lessons.py audit 确认 0 错误后，帮我 git commit 并推送到 origin/main，最后汇报本次新增或更新了哪些经验条目。
```

---

## 三、架构特点与目录结构

- **独立外置、业务仓库零残留**：技能本体与双层经验库全部外置在本机全局目录，不在任何业务项目里创建 `.agents/` 或配置脚本。
- **全局 + 项目双层经验库**：
  - **全局共性库（`G###`）**：`~/.gemini/config/zero-rework-data/lessons/`，按技术栈与工程领域标签精准召回，纯后端项目绝不被灌入前端 DOM 规则。
  - **项目私有库（`P###`）**：`~/.gemini/config/zero-rework-data/projects/<项目名>/lessons/`，按当前工作区目录名自动匹配加载，跨项目零串味。
- **Antigravity & OpenAI Codex 双端生命周期钩子**：
  - **事前自动召回**：Antigravity `PreInvocation` / Codex `UserPromptSubmit` 按提示词与新改文件路径自动注入匹配经验，同回合绝不翻页刷屏。
  - **排障收尾复盘**：仅在发生过返工或排障修复且修改了源码却未归档时，于回合结束前温和提醒一次分级沉淀；日常顺利对话静默返回 `{}` 零打扰。

```text
zero-rework-skill/
├── install.py                    # 跨平台纯 Python 幂等一键安装脚本（Windows / macOS / Linux）
├── sync_lessons.py               # 跨平台纯 Python 全局共性经验回写同步脚本
├── install.ps1                   # Windows PowerShell 快捷封装（内部调用 install.py）
├── sync-lessons.ps1              # Windows PowerShell 快捷封装（内部调用 sync_lessons.py）
├── skills/zero-rework/           # 通用技能本体（安装到 Antigravity 与 Codex 全局目录）
│   ├── SKILL.md                  # 零返工主规程（中文菜单描述 + 完整工作流）
│   ├── references/               # 探测清单、G3 受保护干跑指南、双层经验闭环说明
│   └── scripts/                  # lessons.py、lesson_hooks.py、probe_kit.py、summarize_trace.py
├── data/lessons/                 # 跨项目全局共性经验基线（G001–G013 与全局 _config.json）
└── tests/                        # 独立回归测试套件（覆盖双端钩子、跨项目隔离、安装与同步）
```

---

## 四、手动命令行方式（备选）

### 跨平台安装（Windows / macOS / Linux 通用）

```bash
git clone https://github.com/zhixuewuyou-arch/zero-rework-skill.git ~/Skills/zero-rework-skill
python3 ~/Skills/zero-rework-skill/install.py
```

Windows PowerShell 也支持直接运行：

```powershell
git clone https://github.com/zhixuewuyou-arch/zero-rework-skill.git D:\Skills\zero-rework-skill
python D:\Skills\zero-rework-skill\install.py
# 或使用快捷封装：powershell -ExecutionPolicy Bypass -File D:\Skills\zero-rework-skill\install.ps1
```

### 日常用法与常用查询

- **Antigravity**：在任意项目对话框输入 `/zero-rework`（或直接描述开发/排障任务），钩子会自动事前召回、排障收尾自动提醒归档。
- **OpenAI Codex**：打开任意项目正常对话或调用 `zero-rework`，`UserPromptSubmit` 与 `Stop` 钩子自动共享同一份本机经验库。
- **手动查询与自检**：
  ```bash
  python ~/.gemini/config/skills/zero-rework/scripts/lessons.py list
  python ~/.gemini/config/skills/zero-rework/scripts/lessons.py recall --text "Playwright 弹窗遮挡"
  python ~/.gemini/config/skills/zero-rework/scripts/lessons.py audit
  python ~/.gemini/config/skills/zero-rework/scripts/lessons.py scan --fail-on error
  ```

### 运行本仓库测试

```bash
python -m pytest -q tests
```
