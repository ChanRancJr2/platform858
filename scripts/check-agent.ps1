# Invoked by check.ps1 in a child process with a disposable lab only.
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
if ($env:APP858_LAB -ne 'disposable' -or $env:APP858_ENV -ne 'test') { throw 'Use check.ps1 -WithAgent' }
$root = Split-Path -Parent $PSScriptRoot
$homeDir = $env:APP858_AGENT_HOME
if (-not $homeDir) { $homeDir = Join-Path $root '.local/p067' }
$wheels = (Resolve-Path -LiteralPath (Join-Path $homeDir 'wheels')).Path
Set-Location -LiteralPath (Join-Path $root 'backend')
$env:UV_PROJECT_ENVIRONMENT = Join-Path $root '.local/agent-check'
$python = Join-Path $env:UV_PROJECT_ENVIRONMENT 'Scripts/python.exe'
$env:LANGCHAIN_TRACING = 'false'
$env:LANGSMITH_TRACING = 'false'
$env:LANGCHAIN_TRACING_V2 = 'false'
$env:LANGGRAPH_STRICT_MSGPACK = 'true'
if (Get-ChildItem Env: | Where-Object Name -Match '^(LANGSMITH|LANGCHAIN)_(API_KEY|ENDPOINT)$') {
    throw 'Use a terminal without tracing credentials or endpoint overrides.'
}
uv sync --offline --locked --no-python-downloads
if ($LASTEXITCODE) { throw 'Base sync failed' }
uv pip install --python $python --offline --no-deps --require-hashes --no-index --find-links $wheels -r requirements-agent-win.txt
if ($LASTEXITCODE) { throw 'Agent wheel check failed' }
uv pip check --python $python
if ($LASTEXITCODE) { throw 'Agent dependency check failed' }
& $python -X utf8 -m pytest --tb=short -s tests/agent_lab.py
if ($LASTEXITCODE) { throw 'Agent lab failed' }
