# 异机备份（Windows 计划任务用）：把 backend/data/backups 里的每日备份
# 同步到另一台机器/网盘目录，并按保留份数清理。备份文件包含全部用户材料，
# 异机存放位置必须由使用者自行管控访问权限。
#
# 注册每日 03:00 运行（管理员 PowerShell，一次）：
#   schtasks /Create /TN "LogicWriter 异机备份" /SC DAILY /ST 03:00 ^
#     /TR "powershell -NoProfile -ExecutionPolicy Bypass -File D:\LogicWriter\deploy\offsite_backup.ps1"
param(
    [string]$Destination = '\\NAS\backup\logicwriter',  # 异机目标目录（UNC 或盘符路径）
    [int]$Keep = 30                                      # 目标目录保留份数
)
$ErrorActionPreference = 'Stop'
$source = Join-Path $PSScriptRoot '..\backend\data\backups'
if (-not (Test-Path $source)) { throw "本地备份目录不存在：$source" }
if (-not (Test-Path $Destination)) { New-Item -ItemType Directory -Path $Destination -Force | Out-Null }

# 只复制当天的自动备份与恢复前快照，按时间戳命名避免互相覆盖
$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
Get-ChildItem $source -Filter 'workspace-*.sqlite3' |
    Where-Object { $_.LastWriteTime -gt (Get-Date).AddDays(-1) } |
    ForEach-Object { Copy-Item $_.FullName (Join-Path $Destination "$stamp-$($_.Name)") }

# 清理过期副本（按文件名时间戳倒序保留 Keep 份）
Get-ChildItem $Destination -Filter '*-workspace-*.sqlite3' |
    Sort-Object Name -Descending |
    Select-Object -Skip $Keep |
    ForEach-Object { Remove-Item $_.FullName -Force }

Write-Host "异机备份完成：$Destination"
