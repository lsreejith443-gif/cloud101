@echo off
setlocal
cd /d "%~dp0"
set "runtime=%USERPROFILE%\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe"
if exist "%runtime%" (
  "%runtime%" controller.py 8787 --open
) else (
  python controller.py 8787 --open
)
if errorlevel 1 pause
