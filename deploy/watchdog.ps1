# LogicWriter 看门狗：周期性运行监测探针，服务不可达（退出码 2）时自动拉起。
# 配合 Windows 计划任务常驻（每分钟触发一次本脚本的单次模式亦可，见下）。
#
# 常驻模式（本脚本自循环）：
#   schtasks /Create /TN "LogicWriter 看门狗" /SC ONSTART /RU SYSTEM ^
#     /TR "powershell -NoProfile -ExecutionPolicy Bypass -File D:\LogicWriter\deploy\watchdog.ps1"
# 单次模式（计划任务每 5 分钟触发，脚本跑一轮即退出）：
#   schtasks /Create /TN "LogicWriter 看门狗" /SC MINUTE /MO 5 /RU SYSTEM ^
#     /TR "powershell -NoProfile -ExecutionPolicy Bypass -File D:\LogicWriter\deploy\watchdog.ps1 -Once"
param(
    [switch]$Once,                # 单次检查后退出（供计划任务高频触发）
    [int]$IntervalSeconds = 60,   # 常驻模式检查间隔
    [int]$MaxRestarts = 5,        # 一小时内最多重启次数（防崩溃循环）
    [string]$Url = 'http://127.0.0.1:8000'
)
$ErrorActionPreference = 'Continue'
$deploy = $PSScriptRoot
$project = Join-Path $deploy '..'
$python = Join-Path $project 'backend\.venv\Scripts\python.exe'
$monitor = Join-Path $deploy 'monitor.py'
$stateFile = Join-Path $env:TEMP 'logicwriter-watchdog-restarts.txt'
$log = Join-Path $project 'backend\data\logs\watchdog.log'

function Write-Log([string]$message) {
    "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') $message" | Add-Content -Path $log
}

function Test-RestartBudget {
    # 一小时内重启次数限制：防止应用启动即崩导致的无限重启循环
    $cutoff = (Get-Date).AddHours(-1)
    $recent = @(Get-Content $stateFile -ErrorAction SilentlyContinue |
        ForEach-Object { [datetime]$_ } | Where-Object { $_ -gt $cutoff })
    if ($recent.Count -ge $MaxRestarts) {
        Write-Log "重启预算已用尽（1 小时内 $($recent.Count) 次），本次跳过重启。请人工检查 backend/data/logs/server-error.log"
        return $false
    }
    $recent += Get-Date
    Set-Content -Path $stateFile -Value ($recent | ForEach-Object { $_.ToString('o') })
    return $true
}

function Invoke-Check {
    & $python $monitor --url $Url --json *>> $log
    return $LASTEXITCODE
}

function Start-Service {
    if (-not (Test-RestartBudget)) { return }
    Write-Log "服务不可达（monitor 退出码 2），执行拉起。"
    & powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $project 'Start-LogicWriter.ps1') -NoBrowser *>> $log
}

do {
    $code = Invoke-Check
    if ($code -eq 2) { Start-Service }
    elseif ($code -eq 1) { Write-Log "监测发现异常（退出码 1），服务可达但不健康，不自动重启。" }
    if ($Once) { break }
    Start-Sleep -Seconds $IntervalSeconds
} while (-not $Once)
