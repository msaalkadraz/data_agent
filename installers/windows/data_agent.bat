@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\data_agent.exe" (
    call "%~dp0install_windows.bat"
    exit /b %errorlevel%
)
"%~dp0.venv\Scripts\data_agent.exe" %*
