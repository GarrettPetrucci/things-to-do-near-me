@echo off
setlocal
cd /d "%~dp0"
if errorlevel 1 goto failed
python launch_app.py
if errorlevel 1 goto failed
exit /b 0

:failed
echo.
echo Startup failed. Read the message above before closing this window.
pause
exit /b 1
