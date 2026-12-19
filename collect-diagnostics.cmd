@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
set "PY=%~dp0runtime\python\python.exe"
if not exist "%PY%" set "PY=python"
"%PY%" -m eu4overlay.diagnostics --redact %*
if errorlevel 1 (
  echo Failed to create diagnostics bundle. See the error above.
  if "%~1"=="" pause
  exit /b 1
)
if "%~1"=="" pause
exit /b 0
