@echo off
cd /d "%~dp0"
set "ALTAIR_PYTHON=py -3"
py -3 --version >nul 2>nul
if errorlevel 1 set "ALTAIR_PYTHON=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
%ALTAIR_PYTHON% --version >nul 2>nul
if errorlevel 1 (echo Install Python 3.11 or newer, then retry. & pause & exit /b 1)
%ALTAIR_PYTHON% -m venv .venv
if errorlevel 1 (pause & exit /b 1)
.venv\Scripts\python.exe -m pip install -r requirements.txt
if errorlevel 1 (pause & exit /b 1)
echo Setup complete. Run start.bat.
pause
