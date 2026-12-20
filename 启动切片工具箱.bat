@echo off
setlocal
cd /d "%~dp0"
set "runtime=%USERPROFILE%\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe"
if exist "%runtime%" (
    "%runtime%" main.py %*
) else (
    python main.py %*
)
if errorlevel 1 pause
