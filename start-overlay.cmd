@echo off
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "PYW=%~dp0runtime\python\pythonw.exe"
if exist "%PYW%" goto run
set "PYW=%USERPROFILE%\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\pythonw.exe"
if exist "%PYW%" goto run
where pythonw >nul 2>nul
if not errorlevel 1 (
  set "PYW=pythonw"
  goto run
)
echo pythonw was not found. This overlay needs the bundled runtime\python or Python 3 with tkinter.
exit /b 1

:run
start "" "%PYW%" -m eu4overlay %* >nul 2>nul
exit /b 0
