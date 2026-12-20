# Opens a local masked form. No credentials in arguments or environment variables.
$ErrorActionPreference = 'Stop'
$backend = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '../backend')).Path
$python = (Resolve-Path -LiteralPath (Join-Path $backend '.venv/Scripts/pythonw.exe')).Path
Start-Process -FilePath $python -WorkingDirectory $backend -ArgumentList '-X','utf8','-m','app.cloud_setup' -WindowStyle Normal
