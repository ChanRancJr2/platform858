# D85. Run manually from the repository root. No downloads, no existing databases.
$ErrorActionPreference = 'Stop'
$oldEnv = $env:APP858_ENV
$oldLab = $env:APP858_LAB
Push-Location (Join-Path $PSScriptRoot '..\backend')
try {
    $env:APP858_ENV = 'test'
    $env:APP858_LAB = 'disposable'
    & .\.venv\Scripts\python.exe -X utf8 -m pytest -q -s --tb=short tests/redis_practice.py
    if ($LASTEXITCODE -ne 0) { throw 'Practice failed. Check the first failed step.' }
} finally {
    $env:APP858_ENV = $oldEnv
    $env:APP858_LAB = $oldLab
    Pop-Location
}
