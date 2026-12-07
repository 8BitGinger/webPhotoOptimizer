@echo off
cd /d "%~dp0"

REM Use the first Python that has everything the app needs (see check_setup.py).
REM pythonw/pyw run the GUI without leaving a console window open.
python check_setup.py >nul 2>nul
if not errorlevel 1 if errorlevel 0 (
    start "" pythonw gui.py
    exit /b 0
)
py check_setup.py >nul 2>nul
if not errorlevel 1 if errorlevel 0 (
    start "" pyw gui.py
    exit /b 0
)

REM Something is missing: setup.ps1 offers to install it, then starts the GUI
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0setup.ps1"
if errorlevel 1 (
    echo.
    pause
    exit /b 1
)
