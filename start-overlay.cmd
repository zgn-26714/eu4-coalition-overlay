@echo off
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "LOGDIR=%EU4_LOG_DIR%"
if not defined LOGDIR if defined LOCALAPPDATA set "LOGDIR=%LOCALAPPDATA%\EU4CoalitionOverlay\logs"
if not defined LOGDIR if defined TEMP set "LOGDIR=%TEMP%\EU4CoalitionOverlay\logs"
if defined LOGDIR if not exist "%LOGDIR%" mkdir "%LOGDIR%" >nul 2>nul
set "PYW=%~dp0runtime\python\pythonw.exe"
set "BOOTSTRAP=%~dp0bootstrap.ps1"
set "READY=%~dp0runtime\.bootstrap-complete"
if not exist "%BOOTSTRAP%" goto check_bundled
if exist "%READY%" if exist "%PYW%" if exist "%~dp0runtime\node\node.exe" goto run
goto bootstrap

:check_bundled
if exist "%PYW%" goto run
where pythonw.exe >nul 2>nul
if not errorlevel 1 (
  set "PYW=pythonw.exe"
  goto run
)
echo pythonw was not found. Use the bundled runtime\python or install Python 3 with tkinter, Pillow and NumPy.
if defined LOGDIR echo [%DATE% %TIME%] [ERROR] [bootstrap] launcher.python_missing pythonw.exe not found in bundled runtime or PATH>>"%LOGDIR%\bootstrap.log"
exit /b 1

:bootstrap
set "PS=%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe"
if not exist "%PS%" set "PS=powershell.exe"
"%PS%" -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%BOOTSTRAP%"
set "BOOTSTRAP_RC=%ERRORLEVEL%"
if not "%BOOTSTRAP_RC%"=="0" exit /b %BOOTSTRAP_RC%
goto check_bundled

:run
start "" "%PYW%" -m eu4overlay %* >nul 2>nul
exit /b 0
