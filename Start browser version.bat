@echo off
REM Browser version of the SF Migration Toolkit (same projects as the desktop app).
REM Run "Start SF Migration.bat" once first to set everything up.
cd /d "%~dp0"
title SF Migration Toolkit (browser)
if not exist "%~dp0.venv\Scripts\python.exe" (
  echo Please run "Start SF Migration.bat" once first.
  pause & exit /b 1
)
"%~dp0.venv\Scripts\python.exe" -m sfmig.webapp
pause
