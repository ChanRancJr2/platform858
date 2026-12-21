# Run from a PowerShell process with no database connection settings.
[CmdletBinding()]
param([switch]$WithLabs, [switch]$Offline, [switch]$WithVector, [switch]$WithBge, [switch]$WithLexical, [switch]$WithQwen, [switch]$WithAgent)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root 'backend\.venv\Scripts\python.exe'

function Invoke-CheckedProcess([string]$Program, [string[]]$Arguments) {
    Write-Host "==> $Program $Arguments"
    & $Program @Arguments
    if ($LASTEXITCODE -ne 0) { throw "$Program failed ($LASTEXITCODE)" }
}

if ($env:DATABASE_URL -or $env:REDIS_URL -or $env:DOCKER_HOST -or
    (Get-ChildItem Env: | Where-Object Name -Like 'PG*')) {
    throw 'Unexpected external service configuration. Use a clean terminal.'
}

if ($WithAgent) {
    $WithVector = $true
    $Offline = $true
}
if ($WithBge -or $WithLexical -or $WithQwen) {
    throw 'Local inference retired. Use -WithAgent -Offline for synthetic verification.'
}
$oldEnv = $env:APP858_ENV
$oldLab = $env:APP858_LAB
Push-Location $root
try {
    $env:APP858_ENV = 'test'
    $env:APP858_LAB = $null
    $sync = @('sync', '--locked', '--no-python-downloads')
    $ci = @('ci', '--ignore-scripts', '--no-audit', '--no-fund')
    if ($Offline) { $sync += '--offline'; $ci += '--offline' }
    Set-Location -LiteralPath (Join-Path $root 'backend')
    Invoke-CheckedProcess 'uv' $sync
    Set-Location -LiteralPath (Join-Path $root 'web')
    Invoke-CheckedProcess 'npm.cmd' $ci
    Invoke-CheckedProcess 'npm.cmd' @('run', 'build')
    Invoke-CheckedProcess 'npm.cmd' @('test')
    Set-Location -LiteralPath (Join-Path $root 'backend')
    Invoke-CheckedProcess $python @('-X','utf8','-m','pytest','--tb=short')
    if ($WithLabs -or $WithVector) {
        $env:APP858_LAB = 'disposable'
        Invoke-CheckedProcess $python @('-X','utf8','-m','pytest','--tb=short','-s',
            'tests/postgres_lab.py','tests/redis_lab.py','tests/material_lab.py','tests/impact_lab.py',
            'tests/report_lab.py','tests/retrieval_lab.py')
    }
    if ($WithVector) {
        Invoke-CheckedProcess $python @('-X','utf8','-m','pytest','--tb=short','-s','tests/vector_lab.py','tests/call_lab.py','tests/generation_lab.py','tests/platform_lab.py','tests/campaign_lab.py','tests/desk_lab.py','tests/sourcing_lab.py','tests/studio_lab.py','tests/rights_lab.py','tests/reception_lab.py','tests/evaluation_lab.py','tests/teaching_lab.py')
    }
    if ($WithAgent) {
        Invoke-CheckedProcess (Get-Process -Id $PID).Path @('-NoProfile', '-File',
            (Join-Path $root 'scripts/check-agent.ps1'))
    }
    Write-Host "Checks passed. Disposable labs requested: $($WithLabs -or $WithVector). Vector: $WithVector"
} finally {
    $env:APP858_ENV = $oldEnv
    $env:APP858_LAB = $oldLab
    Pop-Location
}
