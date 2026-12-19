@echo off
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "LOGDIR=%EU4_LOG_DIR%"
if not defined LOGDIR if defined LOCALAPPDATA set "LOGDIR=%LOCALAPPDATA%\EU4CoalitionOverlay\logs"
if not defined LOGDIR if defined TEMP set "LOGDIR=%TEMP%\EU4CoalitionOverlay\logs"
if defined LOGDIR if not exist "%LOGDIR%" mkdir "%LOGDIR%" >nul 2>nul
set "PYW=%~dp0runtime\python\pythonw.exe"
if exist "%PYW%" goto run
where pythonw.exe >nul 2>nul
if not errorlevel 1 (
  set "PYW=pythonw.exe"
  goto run
)
echo pythonw was not found. Use the bundled runtime\python or install Python 3 with tkinter, Pillow and NumPy.
if defined LOGDIR echo [%DATE% %TIME%] [ERROR] [bootstrap] launcher.python_missing pythonw.exe not found in bundled runtime or PATH>>"%LOGDIR%\bootstrap.log"
exit /b 1

:run
start "" "%PYW%" -m eu4overlay %* >nul 2>nul
exit /b 0
