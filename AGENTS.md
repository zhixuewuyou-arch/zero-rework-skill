# zero-rework-skill 仓库执行规范

本仓库是 `zero-rework` 跨项目工程技能与全局经验基线的源码仓库。AI 助手在本仓库执行用户的一句话指令时，直接按以下约定操作：

1. **安装或更新本机环境**：运行 `python install.py`（自动使用系统基础 Python，跨平台安装 Antigravity 与 Codex 双端技能、增量合并 `_config.json` 与双端 `hooks.json`，绝不覆盖本机已有经验与其他钩子）。
2. **检查版本与状态**：运行 `python install.py --status`，如实汇报双端版本号、文件同步状态、钩子 Python 路径及尚未同步的本机新经验。
3. **同步本机全局经验回仓库**：运行 `python sync_lessons.py`（仅同步 `G###` 与全局 `_config.json`，**严禁同步 `projects/*` 项目私有经验**）；确认 `audit` 零错误后，再按用户确认提交并推送。
4. **卸载技能与钩子**：运行 `python install.py --uninstall`（移除双端技能与对应钩子，保留本机积累的经验库数据）。
5. **仓库开发底线**：修改脚本或模板后，必须运行 `python -m pytest -q tests` 与 `python skills/zero-rework/scripts/lessons.py audit` 确认全部通过；全局 `G###` 经验禁止包含任何具体业务项目路径、账号或私有接口细节。
