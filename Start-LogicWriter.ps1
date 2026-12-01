param([switch]$NoBrowser)
$ErrorActionPreference = 'Stop'
$projectDir = $PSScriptRoot
$backendDir = Join-Path $projectDir 'backend'
$dataDir = Join-Path $backendDir 'data'
$logDir = Join-Path $dataDir 'logs'
$runtimeDir = Join-Path $dataDir '.runtime'
New-Item -ItemType Directory -Path $logDir, $runtimeDir -Force | Out-Null
$address = 'http://127.0.0.1:8000'
try {
    $runningApp = Invoke-RestMethod "$address/api/v1/system/health" -TimeoutSec 2
    if ($runningApp.app -eq 'LogicWriter') {
        Write-Host 'LogicWriter is ready at http://127.0.0.1:8000'
        if (-not $NoBrowser) { Start-Process $address }
        exit 0
    }
} catch { }
if (Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue) {
    throw 'Port 8000 is occupied. Close the other service before starting LogicWriter.'
}
$pythonPath = Join-Path $backendDir '.venv/Scripts/python.exe'
Push-Location $backendDir
try {
    if (-not (Test-Path -LiteralPath $pythonPath)) {
        Write-Host 'Preparing the local runtime...'
        & python -m venv .venv
        if ($LASTEXITCODE -ne 0) { throw 'Python 3.10 or newer is required.' }
    }
    $requirementsPath = Join-Path $backendDir 'requirements.txt'
    $fingerprintPath = Join-Path $runtimeDir 'requirements.sha256'
    $fingerprint = (Get-FileHash -LiteralPath $requirementsPath -Algorithm SHA256).Hash
    $previousFingerprint = if (Test-Path -LiteralPath $fingerprintPath) { Get-Content -LiteralPath $fingerprintPath -Raw } else { '' }
    # Back up the current DB before dependency/schema changes.
    if (Test-Path -LiteralPath (Join-Path $dataDir 'logicwriter.db')) {
        & $pythonPath tools/maintenance.py --backup
        if ($LASTEXITCODE -ne 0) { throw 'Backup failed. Startup stopped to preserve the existing database.' }
    }
    if ($previousFingerprint.Trim() -ne $fingerprint) {
        Write-Host 'Installing project dependencies. Details are saved in backend/data/logs/install.log'
        $installProcess = Start-Process -FilePath $pythonPath -ArgumentList @('-m','pip','install','-r','requirements.txt') -WorkingDirectory $backendDir -WindowStyle Hidden -Wait -PassThru -RedirectStandardOutput (Join-Path $logDir 'install.log') -RedirectStandardError (Join-Path $logDir 'install-error.log')
        if ($installProcess.ExitCode -ne 0) { throw 'Dependency installation failed. See backend/data/logs/install-error.log' }
        Set-Content -LiteralPath $fingerprintPath -Value $fingerprint -Encoding ascii
    }
    & $pythonPath tools/maintenance.py --prepare
    if ($LASTEXITCODE -ne 0) { throw 'Database preparation failed. The previous backup is in backend/data/backups.' }
    # --proxy-headers：反代终止 TLS 时按 X-Forwarded-Proto 设置安全 Cookie（仅信任本机反代）。
    $serverProcess = Start-Process -FilePath $pythonPath -ArgumentList @('-m','uvicorn','app.main:app','--host','127.0.0.1','--port','8000','--proxy-headers','--forwarded-allow-ips','127.0.0.1') -WorkingDirectory $backendDir -WindowStyle Hidden -PassThru -RedirectStandardOutput (Join-Path $logDir 'server.log') -RedirectStandardError (Join-Path $logDir 'server-error.log')
    Set-Content -LiteralPath (Join-Path $runtimeDir 'server.pid') -Value $serverProcess.Id -Encoding ascii
    $ready = $false
    for ($attempt = 0; $attempt -lt 40; $attempt++) {
        if ($serverProcess.HasExited) { throw 'The server exited. See backend/data/logs/server-error.log' }
        Start-Sleep -Milliseconds 500
        try {
            $health = Invoke-RestMethod "$address/api/v1/system/health" -TimeoutSec 1
            if ($health.app -eq 'LogicWriter') { $ready = $true; break }
        } catch { }
    }
    if (-not $ready) { throw 'Startup timed out. See backend/data/logs/server-error.log' }
    Write-Host 'LogicWriter is ready at http://127.0.0.1:8000'
    if (-not $NoBrowser) { Start-Process $address }
} finally { Pop-Location }
