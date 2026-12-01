# Local optional connector. Never changes the app's dependency environment.
$ErrorActionPreference = 'Stop'
$projectPath = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$venvPath = Join-Path $projectPath '.local-tools\paper-search'
$pythonPath = Join-Path $venvPath 'Scripts\python.exe'
if (-not (Test-Path -LiteralPath $pythonPath)) {
    uv venv $venvPath --python (Join-Path $projectPath 'backend\.venv\Scripts\python.exe')
    if ($LASTEXITCODE -ne 0) { throw 'Connector environment creation failed' }
}
uv pip install --python $pythonPath 'paper-search-mcp @ git+https://github.com/bbutlerau/paper-search-mcp.git@e3d70462c17e450f3d5fefdc98e66d5b1a5a82ba'
if ($LASTEXITCODE -ne 0) { throw 'Connector dependency installation failed' }
Write-Output 'Installed isolated read-only paper-search-mcp runtime.'
