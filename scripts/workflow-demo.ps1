# Timed rehearsal only. Requires the existing offline build environment.
[CmdletBinding()]
param(
    [ValidateRange(1,15)][int]$Minutes = 10,
    [ValidatePattern('^p07-[a-z0-9-]+$')][string]$CourseRun,
    [switch]$Smoke,
    [ValidateSet('Marketing','Tutoring','Exam')][string]$Scene = 'Marketing'
)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
if ($env:DATABASE_URL -or $env:REDIS_URL -or $env:DOCKER_HOST -or
    (Get-ChildItem Env: | Where-Object Name -Like 'PG*')) {
    throw 'Unexpected external service configuration. Use a clean terminal.'
}
$variables = @('APP858_DEMO_SCENE','APP858_ENV','APP858_LAB','APP858_COURSE_RUN','APP858_DEMO_SECONDS','APP858_DEMO_SMOKE')
$previous = @{}
foreach ($name in $variables) {
    $previous[$name] = [Environment]::GetEnvironmentVariable($name)
}
Push-Location -LiteralPath $root
try {
    $env:APP858_DEMO_SCENE = $Scene.ToLowerInvariant()
    $env:APP858_ENV = 'test'
    $env:APP858_LAB = 'disposable'
    $env:APP858_COURSE_RUN = $CourseRun
    $env:APP858_DEMO_SECONDS = if ($Smoke) { '2' } else { [string]($Minutes*60) }
    $env:APP858_DEMO_SMOKE = if ($Smoke) { '1' } else { '0' }
    Set-Location -LiteralPath (Join-Path $root 'web')
    npm.cmd run build
    if ($LASTEXITCODE -ne 0) { throw 'Existing offline web build required.' }
    Set-Location -LiteralPath (Join-Path $root 'backend')
    & .\.venv\Scripts\python.exe -X utf8 -m pytest -s --tb=short tests/desk_demo.py
    if ($LASTEXITCODE -ne 0) { throw 'Rehearsal failed.' }
} finally {
    foreach ($name in $variables) {
        [Environment]::SetEnvironmentVariable($name, $previous[$name])
    }
    Pop-Location
}
