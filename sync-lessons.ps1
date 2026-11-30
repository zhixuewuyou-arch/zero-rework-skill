<#
.SYNOPSIS
    将本机全局经验库中新沉淀或更新的 G### 共性经验同步回本仓库 data\lessons\，方便 git commit & push。
.DESCRIPTION
    只同步全局共性经验（G###-*.json 与全局 _config.json），绝不同步任何业务项目的私有经验（projects\*\P###）。
#>
[CmdletBinding()]
param()

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$DstData = Join-Path $RepoRoot "data\lessons"
$SrcData = Join-Path $HOME ".gemini\config\zero-rework-data\lessons"

if (-not (Test-Path $SrcData)) {
    Write-Warning "本机尚未初始化全局经验目录：$SrcData，请先运行 .\install.ps1"
    exit 1
}

New-Item -ItemType Directory -Force -Path $DstData | Out-Null
$Synced = 0
Get-ChildItem -Path $SrcData -File -Filter "G*.json" | ForEach-Object {
    $target = Join-Path $DstData $_.Name
    $needCopy = (-not (Test-Path $target)) -or (
        (Get-FileHash $_.FullName -Algorithm SHA256).Hash -ne (Get-FileHash $target -Algorithm SHA256).Hash
    )
    if ($needCopy) {
        Copy-Item -Path $_.FullName -Destination $target -Force
        Write-Host "已同步全局经验：$($_.Name)"
        $Synced++
    }
}

$SrcCfg = Join-Path $SrcData "_config.json"
$DstCfg = Join-Path $DstData "_config.json"
if ((Test-Path $SrcCfg) -and (
    (-not (Test-Path $DstCfg)) -or
    (Get-FileHash $SrcCfg -Algorithm SHA256).Hash -ne (Get-FileHash $DstCfg -Algorithm SHA256).Hash
)) {
    Copy-Item -Path $SrcCfg -Destination $DstCfg -Force
    Write-Host "已同步全局配置：_config.json"
    $Synced++
}

if ($Synced -eq 0) {
    Write-Host "仓库 data\lessons\ 已与本机全局共性经验库完全一致，无新增变更。"
} else {
    Write-Host ""
    Write-Host "共同步 $Synced 个文件回仓库（私有项目经验 projects\* 未同步，安全隔离）。"
    Write-Host "当前仓库变更状态："
    git -C $RepoRoot status --short
    Write-Host "确认无误后可执行：git add data/lessons && git commit -m '同步新增全局共性经验' && git push"
}
