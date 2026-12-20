# Invoked by check.ps1 in a separate PowerShell process.
param([switch]$WithLexical, [switch]$WithQwen)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
if ($env:APP858_ENV -ne 'test' -or $env:APP858_LAB -ne 'disposable') {
    throw 'Run check.ps1 -WithBge.'
}
$root = Split-Path -Parent $PSScriptRoot
if (-not $env:APP858_BGE_HOME) {
    $env:APP858_BGE_HOME = Join-Path $root '.local\p064'
}
$homeDir = (Resolve-Path -LiteralPath $env:APP858_BGE_HOME).Path
$env:APP858_BGE_HOME = $homeDir
$env:UV_PROJECT_ENVIRONMENT = Join-Path $root '.local\p064\.venv'
$env:HF_HUB_OFFLINE = '1'
$env:HF_HUB_DISABLE_TELEMETRY = '1'
$env:TOKENIZERS_PARALLELISM = 'false'
$python = Join-Path $env:UV_PROJECT_ENVIRONMENT 'Scripts\python.exe'
Set-Location -LiteralPath (Join-Path $root 'backend')
$hashes = @(Get-Content -LiteralPath 'requirements-embedding-win.txt' | ForEach-Object {
    if ($_ -notmatch ' --hash=sha256:([a-f0-9]{64})$') { throw 'Invalid wheel lock' }
    $Matches[1]
})
$wheels = @(Get-ChildItem -LiteralPath (Join-Path $homeDir 'wheels') -File -Filter '*.whl' |
    Get-FileHash -Algorithm SHA256 | ForEach-Object { $_.Hash.ToLowerInvariant() })
if ($hashes.Count -ne $wheels.Count -or (Compare-Object $hashes $wheels)) {
    throw 'Wheel cache differs from the locked set'
}
& uv sync --locked --offline --no-python-downloads --inexact
if ($LASTEXITCODE) { throw 'Base sync failed' }
& uv pip install --python $python --offline --no-index --find-links (Join-Path $homeDir 'wheels') --no-deps --require-hashes -r requirements-embedding-win.txt
if ($LASTEXITCODE) { throw 'Embedding wheels missing or damaged' }
& uv pip check --python $python
if ($LASTEXITCODE) { throw 'Dependency check failed' }
& $python -X utf8 -m pytest --tb=short -s tests/embedding_lab.py
if ($LASTEXITCODE) { throw 'Embedding lab failed' }

if ($WithLexical) {
    if (-not $env:APP858_LEX_HOME) { $env:APP858_LEX_HOME = Join-Path $root '.local/p065' }
    & $python -X utf8 -m pytest --tb=short -s tests/lexical_lab.py
    if ($LASTEXITCODE) { throw 'Lexical comparison failed' }
}

if ($WithQwen) {
    if (-not $env:APP858_QWEN_HOME) { $env:APP858_QWEN_HOME = Join-Path $root '.local/p066' }
    & $python -X utf8 -m pytest --tb=short -s tests/qwen_lab.py
    if ($LASTEXITCODE) { throw 'Local CPU generation failed' }
}
