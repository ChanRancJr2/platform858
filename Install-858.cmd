@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
set "PYTHONUTF8=1"
python3.12 -X utf8 "scripts\install.py" %*
set "result=%errorlevel%"
if not defined ACADEMY_NO_PAUSE pause
exit /b %result%
