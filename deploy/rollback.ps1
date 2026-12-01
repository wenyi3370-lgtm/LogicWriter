# 升级回滚（Windows）：停止服务 → 用升级前备份恢复数据库 → 重启服务。
# 前提：升级由 Start-LogicWriter.ps1 / run.bat 触发（其会在依赖变化时
# 自动把升级前数据库备份到 backend/data/backups/workspace-<date>.sqlite3）。
# 用法：powershell -NoProfile -ExecutionPolicy Bypass -File deploy\rollback.ps1 [-BackupFile path]
param(
    [string]$BackupFile = ''
)
$ErrorActionPreference = 'Stop'
$backend = Join-Path $PSScriptRoot '..\backend'
$dataDir = Join-Path $backend 'data'
$backups = Join-Path $dataDir 'backups'
$python = Join-Path $backend '.venv\Scripts\python.exe'

# 1) 停止正在运行的服务
$pidFile = Join-Path $dataDir '.runtime\server.pid'
if (Test-Path $pidFile) {
    $serverPid = Get-Content $pidFile -Raw
    try { Stop-Process -Id $serverPid -Force -ErrorAction Stop; Write-Host "已停止服务进程 $serverPid" }
    catch { Write-Host "pid 文件中的进程已不存在" }
    Remove-Item $pidFile -Force -ErrorAction SilentlyContinue
} else {
    Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue |
        ForEach-Object { Stop-Process -Id $_.OwningProcess -Force; Write-Host "已停止占用 8000 端口的进程 $($_.OwningProcess)" }
}
Start-Sleep -Seconds 1

# 2) 选择备份文件：显式指定 > 最新的 workspace-*.sqlite3
if (-not $BackupFile) {
    $BackupFile = Get-ChildItem $backups -Filter 'workspace-*.sqlite3' |
        Sort-Object LastWriteTime -Descending | Select-Object -First 1 -ExpandProperty FullName
}
if (-not $BackupFile -or -not (Test-Path $BackupFile)) { throw "找不到可用备份：$backups" }
Write-Host "使用备份：$BackupFile"

# 3) 恢复数据库（restore_bytes 自带完整性校验与恢复前再备份）
$restoreCode = @"
import sys
sys.path.insert(0, r'$backend')
from app.repositories import db
from app.services import maintenance
result = maintenance.restore(open(r'$BackupFile', 'rb').read())
print('restored:', result)
"@
$restoreCode | & $python -
if ($LASTEXITCODE -ne 0) { throw '恢复失败，数据库未被改动。' }

# 4) 重启服务并做健康检查
& (Join-Path $PSScriptRoot '..\Start-LogicWriter.ps1') -NoBrowser
if ($LASTEXITCODE -ne 0) { throw '重启失败，请查看 backend/data/logs/server-error.log' }
Write-Host '回滚完成，服务已在 http://127.0.0.1:8000 就绪。'
