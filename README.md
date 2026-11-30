# zero-rework 跨项目零返工工程技能

面向前端、后端、桌面端、浏览器自动化及第三方接口集成的通用工程技能，同时兼容 **Antigravity** 与 **OpenAI Codex**，让 AI 做到「实测先于猜测、两振熔断止损、真实入口受保护干跑」，并通过双层经验库实现**越用越顺、跨项目共享且零污染任何业务仓库**。

## 架构特点

- **独立仓库、零污染业务代码**：技能与经验库全部外置在本机全局目录，不在任何业务仓库内创建 `.agents/`、脚本或测试文件。
- **全局 + 项目双层经验库**：
  - **全局共性库（`G###`）**：`$HOME\.gemini\config\zero-rework-data\lessons\`，存放框架 API 陷阱、浏览器/DOM/CORS/Cookie 机制、幂等守卫与单测替身准则，按技术栈精准召回，纯后端项目绝不被塞前端规则。
  - **项目私有库（`P###`）**：`$HOME\.gemini\config\zero-rework-data\projects\<项目名>\lessons\`，按当前工作区目录名自动匹配加载，仅对对应项目生效，绝不跨项目串味。
- **Antigravity & OpenAI Codex 双端生命周期钩子**：
  - **事前自动召回**：Antigravity `PreInvocation` / Codex `UserPromptSubmit` 按提示词与新改文件路径自动注入匹配经验，同回合绝不翻页刷屏。
  - **排障收尾复盘**：仅在发生过返工或排障修复且修改了源码却未归档时，于回合结束前温和提醒一次分级沉淀（日常顺利对话静默返回 `{}` 零打扰）。

## 目录结构

```text
zero-rework-skill/
├── skills/zero-rework/           # 通用技能本体（安装到 Antigravity 与 Codex 全局目录）
│   ├── SKILL.md                  # 零返工主规程（中文菜单描述 + 完整工作流）
│   ├── references/               # 探测清单、G3 受保护干跑指南、双层经验闭环说明
│   └── scripts/                  # lessons.py、lesson_hooks.py、probe_kit.py、summarize_trace.py
├── data/lessons/                 # 跨项目全局共性经验基线（G001–G013 与全局 _config.json）
├── tests/                        # 独立回归测试套件（覆盖双端钩子、跨项目隔离与抓包分析）
├── install.ps1                   # Windows 幂等一键安装脚本（Antigravity + Codex 双端）
└── sync-lessons.ps1              # 将本机新沉淀的 G### 共性经验同步回本仓库便于 git push
```

## 换新电脑两行安装命令（Windows PowerShell）

```powershell
git clone https://github.com/zhixuewuyou-arch/zero-rework-skill.git D:\Skills\zero-rework-skill
powershell -ExecutionPolicy Bypass -File D:\Skills\zero-rework-skill\install.ps1
```

安装脚本会自动完成以下动作（重复执行安全幂等，绝不覆盖已有其他钩子或本机已积累经验）：
1. 安装技能到 Antigravity（`$HOME\.gemini\config\skills\zero-rework`）与 OpenAI Codex（`$HOME\.agents\skills\zero-rework`）；
2. 增量合并 `$HOME\.gemini\config\hooks.json`，若本机存在 `$HOME\.codex` 则同步增量合并 `$HOME\.codex\hooks.json`；
3. 增量初始化 `$HOME\.gemini\config\zero-rework-data\lessons\`。

## 日常使用方式

- **Antigravity**：在任意项目对话框输入 `/zero-rework`（或直接描述排障/开发任务），开工前钩子会自动召回匹配的 `G###`/`P###` 经验，排障收尾会自动提醒分级归档。
- **OpenAI Codex**：打开任意项目正常提问或调用 `zero-rework` 技能，`UserPromptSubmit` 与 `Stop` 钩子自动通过同一份本机全局经验库协同工作。
- **手动查询与巡检**：
  ```powershell
  python "$HOME\.gemini\config\skills\zero-rework\scripts\lessons.py" list
  python "$HOME\.gemini\config\skills\zero-rework\scripts\lessons.py" recall --text "Playwright 弹窗遮挡"
  python "$HOME\.gemini\config\skills\zero-rework\scripts\lessons.py" audit
  python "$HOME\.gemini\config\skills\zero-rework\scripts\lessons.py" scan --fail-on error
  ```

## 将本机新沉淀的全局经验同步上云

平时排障新沉淀到本机的全局共性经验（`G###`）默认保存在 `$HOME\.gemini\config\zero-rework-data\lessons\`，定期执行同步脚本即可推回远程仓库（私有项目 `projects\*` 不会被同步）：

```powershell
powershell -ExecutionPolicy Bypass -File D:\Skills\zero-rework-skill\sync-lessons.ps1
cd D:\Skills\zero-rework-skill
git add data/lessons && git commit -m "同步新增全局共性经验" && git push
```

## 运行本仓库自测

```powershell
python -m pytest -q D:\Skills\zero-rework-skill\tests
```
