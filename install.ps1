<#
.SYNOPSIS
    zero-rework 跨项目技能一键幂等安装脚本（同时支持 Antigravity 与 OpenAI Codex）。
.DESCRIPTION
    1. 自动探测本机可用的全局 Python 解释器绝对路径；
    2. 将 skills\zero-rework 同步安装至：
       - Antigravity: $HOME\.gemini\config\skills\zero-rework
       - OpenAI Codex: $HOME\.agents\skills\zero-rework
    3. 增量合并 $HOME\.gemini\config\hooks.json（绝不覆盖已有其他钩子）；
    4. 检测到 $HOME\.codex 目录存在时，自动增量合并 $HOME\.codex\hooks.json；
    5. 增量初始化 $HOME\.gemini\config\zero-rework-data\lessons\（仅补齐缺失文件，绝不覆盖本机已沉淀经验）。
#>
[CmdletBinding()]
param()

$ErrorActionPreference = "Stop"
$OutputEncoding = [System.Text.UTF8Encoding]::new($false)
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
$RepoRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$SrcSkill = Join-Path $RepoRoot "skills\zero-rework"
$SrcData = Join-Path $RepoRoot "data\lessons"

function Resolve-HostPython {
    foreach ($candidate in @("python", "python3")) {
        $cmd = Get-Command $candidate -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($cmd -and $cmd.Source -and ($cmd.Source -notlike "*WindowsApps*")) {
            $resolved = & $cmd.Source -c "import sys; print(sys.executable)" 2>$null
            if ($LASTEXITCODE -eq 0 -and $resolved) { return $resolved.Trim() }
        }
    }
    $pyCmd = Get-Command "py" -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($pyCmd) {
        $resolved = & $pyCmd.Source -3 -c "import sys; print(sys.executable)" 2>$null
        if ($LASTEXITCODE -eq 0 -and $resolved) { return $resolved.Trim() }
    }
    throw "未找到本机全局 Python 3 解释器，请先安装 Python 3 并加入 PATH。"
}

function Copy-SkillTree([string]$Source, [string]$Target) {
    if (Test-Path $Target) {
        Remove-Item -Path $Target -Recurse -Force
    }
    New-Item -ItemType Directory -Force -Path $Target | Out-Null
    Copy-Item -Path (Join-Path $Source "*") -Destination $Target -Recurse -Force
    Get-ChildItem -Path $Target -Recurse -Directory -Filter "__pycache__" -ErrorAction SilentlyContinue |
        Remove-Item -Recurse -Force -ErrorAction SilentlyContinue
}

$PythonExe = Resolve-HostPython
Write-Host "[1/5] 已识别本机 Python：$PythonExe"

$AgySkillDir = Join-Path $HOME ".gemini\config\skills\zero-rework"
$CodexSkillDir = Join-Path $HOME ".agents\skills\zero-rework"
Copy-SkillTree $SrcSkill $AgySkillDir
Copy-SkillTree $SrcSkill $CodexSkillDir
Write-Host "[2/5] 已安装技能目录："
Write-Host "      - Antigravity: $AgySkillDir"
Write-Host "      - OpenAI Codex: $CodexSkillDir"

$GlobalLessonsDir = Join-Path $HOME ".gemini\config\zero-rework-data\lessons"
New-Item -ItemType Directory -Force -Path $GlobalLessonsDir | Out-Null
$AddedCount = 0
$SkippedCount = 0
Get-ChildItem -Path $SrcData -File -Filter "*.json" | ForEach-Object {
    $dest = Join-Path $GlobalLessonsDir $_.Name
    if (-not (Test-Path $dest)) {
        Copy-Item -Path $_.FullName -Destination $dest
        $AddedCount++
    } else {
        $SkippedCount++
    }
}
Write-Host "[3/5] 全局经验库增量初始化完成：$GlobalLessonsDir（新增 $AddedCount 个，保留本机已有 $SkippedCount 个）"

$AgyLessonsScript = Join-Path $AgySkillDir "scripts\lessons.py"
$CodexLessonsScript = Join-Path $CodexSkillDir "scripts\lessons.py"
$AgyHooksPath = Join-Path $HOME ".gemini\config\hooks.json"
$CodexDir = Join-Path $HOME ".codex"
$CodexHooksPath = Join-Path $CodexDir "hooks.json"

# 使用 Python 通过标准输入执行无 BOM UTF-8 JSON 增量合并（规避 PS 5.1 -c 引号转义与 ConvertTo-Json 深度截断）。
$MergeScript = @'
import json, sys
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
python_exe, agy_script, codex_script, agy_hooks_path, codex_dir, codex_hooks_path = sys.argv[1:7]

def cmd_str(exe: str, script: str, subcmd: str, client: str) -> str:
    # 兼容 Windows cmd /c：无空格路径裸写；含空格路径最外层再包一层双引号，防止 cmd /c 剥离首尾引号。
    if " " not in exe and " " not in script:
        return f"{exe} {script} {subcmd} --client {client}"
    return f'""{exe}" "{script}" {subcmd} --client {client}"'

def load_json(path: Path) -> dict:
    if not path.is_file():
        return {}
    raw = path.read_text(encoding="utf-8-sig").strip()
    return json.loads(raw) if raw else {}

def save_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

# 增量合并 Antigravity 全局 hooks.json
agy_path = Path(agy_hooks_path)
agy_data = load_json(agy_path)
agy_data["zero-rework"] = {
    "PreInvocation": [{"type": "command", "command": cmd_str(python_exe, agy_script, "hook", "antigravity"), "timeout": 8}],
    "Stop": [{"type": "command", "command": cmd_str(python_exe, agy_script, "stop-hook", "antigravity"), "timeout": 8}],
}
save_json(agy_path, agy_data)
print(f"[4/5] 已增量合并 Antigravity 钩子：{agy_path}")

# 若存在 ~/.codex，则增量合并 OpenAI Codex hooks.json
if Path(codex_dir).is_dir():
    cpath = Path(codex_hooks_path)
    cdata = load_json(cpath)
    hooks = cdata.setdefault("hooks", {})
    for event_name, subcmd in (("UserPromptSubmit", "hook"), ("Stop", "stop-hook")):
        entries = [
            item for item in hooks.get(event_name, [])
            if "zero-rework" not in json.dumps(item, ensure_ascii=False)
        ]
        entries.append({
            "hooks": [{
                "type": "command",
                "command": cmd_str(python_exe, codex_script, subcmd, "codex"),
                "timeout": 8,
            }],
        })
        hooks[event_name] = entries
    save_json(cpath, cdata)
    print(f"[5/5] 已检测到 .codex 目录并增量合并 Codex 钩子：{cpath}")
else:
    print("[5/5] 未检测到 .codex 目录，跳过 Codex 钩子配置。")
'@

$MergeScript | & $PythonExe - $PythonExe $AgyLessonsScript $CodexLessonsScript $AgyHooksPath $CodexDir $CodexHooksPath
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host ""
Write-Host "运行安装后自检（audit）..."
& $PythonExe $AgyLessonsScript audit --workspace $RepoRoot
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
Write-Host "安装全部完成！在任意项目中重启或新开 Antigravity / Codex 对话即可生效。"
