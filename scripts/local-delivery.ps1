# Windows / Docker Desktop. No service reuse, host mount, model call, cloud account or automatic image pull.
[CmdletBinding()]
param(
    [ValidateSet('Check','Prepare','Build','Smoke','Rehearse','QueuePrepare','QueueCheck','Queue')]
    [string]$Action = 'Check',
    [string]$MediaTool
)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root 'backend\.venv\Scripts\python.exe'
if ($env:DATABASE_URL -or $env:REDIS_URL -or $env:DOCKER_HOST -or $env:DOCKER_CONTEXT -or
    $env:PYTHONPATH -or $env:PYTHONOPTIMIZE -or (Get-ChildItem Env: | Where-Object Name -Like 'PG*')) {
    throw 'A clean terminal without external database or runtime settings is required.'
}
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    throw 'Prepare the locked Windows environment first. See DEVELOPMENT.md.'
}
$previous = @{}
foreach ($name in @('APP858_ENV','APP858_FFMPEG','APP858_LAB','APP858_COURSE_RUN')) {
    $previous[$name] = [Environment]::GetEnvironmentVariable($name)
}
function Invoke-DeliveryStep([string[]]$Options) {
    & $python -X utf8 -u -m @Options
    if ($LASTEXITCODE -ne 0) { throw "Delivery step failed ($LASTEXITCODE)." }
}
Push-Location -LiteralPath $root
try {
    $env:APP858_ENV = 'test'
    $env:APP858_LAB = $null
    $env:APP858_COURSE_RUN = $null
    Set-Location -LiteralPath (Join-Path $root 'backend')
    if ($Action -eq 'QueuePrepare') {
        Invoke-DeliveryStep @('delivery.broker', '--fetch')
    } elseif ($Action -eq 'QueueCheck') {
        Invoke-DeliveryStep @('delivery.broker')
    } elseif ($Action -eq 'Queue') {
        Invoke-DeliveryStep @('delivery.queue_exercise')
    } elseif ($Action -eq 'Prepare') {
        Invoke-DeliveryStep @('delivery.build', '--fetch')
    } elseif ($Action -eq 'Check') {
        Invoke-DeliveryStep @('delivery.build')
    } elseif ($Action -eq 'Build') {
        Set-Location -LiteralPath (Join-Path $root 'web')
        npm.cmd --offline run build
        if ($LASTEXITCODE -ne 0) { throw 'Existing offline web dependencies required.' }
        Set-Location -LiteralPath (Join-Path $root 'backend')
        Invoke-DeliveryStep @('delivery.image')
    } else {
        if ($MediaTool) { $env:APP858_FFMPEG = (Resolve-Path -LiteralPath $MediaTool).Path }
        if ($Action -eq 'Rehearse' -and -not $env:APP858_FFMPEG) {
            throw 'The approved offline media decoder is required for the full exercise.'
        }
        Invoke-DeliveryStep @('delivery.rehearsal', $Action.ToLowerInvariant())
    }
} finally {
    foreach ($name in $previous.Keys) {
        [Environment]::SetEnvironmentVariable($name, $previous[$name])
    }
    Pop-Location
}
