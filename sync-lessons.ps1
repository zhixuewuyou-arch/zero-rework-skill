<#
.SYNOPSIS
    Windows 快捷封装：自动定位本机 Python 3 并调用跨平台 sync_lessons.py。
#>
[CmdletBinding()]
param(
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$ForwardArgs
)

$ErrorActionPreference = "Stop"
$OutputEncoding = [System.Text.UTF8Encoding]::new($false)
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
$RepoRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$SyncPy = Join-Path $RepoRoot "sync_lessons.py"

foreach ($candidate in @("python", "python3")) {
    $cmd = Get-Command $candidate -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($cmd -and $cmd.Source -and ($cmd.Source -notlike "*WindowsApps*")) {
        $resolved = & $cmd.Source -c "import sys; print(sys.executable)" 2>$null
        if ($LASTEXITCODE -eq 0 -and $resolved) {
            & $resolved.Trim() $SyncPy @ForwardArgs
            exit $LASTEXITCODE
        }
    }
}
$pyCmd = Get-Command "py" -ErrorAction SilentlyContinue | Select-Object -First 1
if ($pyCmd) {
    & $pyCmd.Source -3 $SyncPy @ForwardArgs
    exit $LASTEXITCODE
}
throw "未找到本机全局 Python 3 解释器，请先安装 Python 3 并加入 PATH。"
