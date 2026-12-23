@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
set "PYTHONUTF8=1"
if not exist ".local\engine\Scripts\python.exe" (
  echo Please run Install-858.cmd first.
  if not defined ACADEMY_NO_PAUSE pause
  exit /b 1
)
".local\engine\Scripts\python.exe" -X utf8 "scripts\desktop.py" start %*
set "result=%errorlevel%"
if not "%result%"=="0" if not defined ACADEMY_NO_PAUSE pause
exit /b %result%
