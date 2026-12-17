@echo off
REM ==========================================================================
REM  SF Migration Toolkit - double-click to start.
REM  First start: creates a private Python environment in the .venv folder
REM  and installs the libraries (needs internet once, about 1-3 minutes).
REM  Next starts: opens the desktop app straight away.
REM ==========================================================================
setlocal EnableExtensions
cd /d "%~dp0"
title SF Migration Toolkit
set "VENV=%~dp0.venv"
set "VPY=%VENV%\Scripts\python.exe"

if exist "%VENV%\installed.ok" if exist "%VPY%" goto start

echo.
echo  SF Migration Toolkit - first-time setup
echo  ---------------------------------------
echo  This happens only once. Please keep this window open.
echo.

REM ---- find Python 3.10+ (the "py" launcher first, then "python") ----
set "PY="
py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3,10) else 1)" >nul 2>nul && set "PY=py -3"
if not defined PY (
  python -c "import sys; sys.exit(0 if sys.version_info >= (3,10) else 1)" >nul 2>nul && set "PY=python"
)
if not defined PY (
  echo  [!] Python 3.10 or newer was not found on this computer.
  echo.
  echo      1. The Python download page will open now.
  echo      2. Install Python 3.12 and TICK "Add python.exe to PATH" on the first screen.
  echo      3. Then double-click "Start SF Migration" again.
  echo.
  start "" "https://www.python.org/downloads/windows/"
  pause
  exit /b 1
)
for /f "delims=" %%v in ('%PY% -c "import sys; print(sys.version.split()[0])"') do set "PYVER=%%v"
echo  Using Python %PYVER%

if not exist "%VPY%" (
  echo  Creating private environment...
  %PY% -m venv "%VENV%"
  if errorlevel 1 goto fail
)

echo  Installing libraries (PySide6, pandas, openpyxl, ...)...
"%VPY%" -m pip install --disable-pip-version-check -q --upgrade pip
"%VPY%" -m pip install --disable-pip-version-check -q -r "%~dp0requirements-app.txt"
if errorlevel 1 goto fail
echo ok> "%VENV%\installed.ok"
echo  Setup complete.
echo.

:start
REM Desktop app (PySide6). pythonw = no console window.
"%VPY%" -c "import PySide6" >nul 2>nul || (
  echo  Adding PySide6...
  "%VPY%" -m pip install --disable-pip-version-check -q -r "%~dp0requirements-app.txt" || goto fail
)
start "" "%VENV%\Scripts\pythonw.exe" -m sfmig.desktop
exit /b 0

:fail
echo.
echo  [!] Setup failed. Common causes:
echo      - No internet, or a company proxy blocks pip.
echo        Ask IT to allow pypi.org and files.pythonhosted.org, or set HTTPS_PROXY.
echo      - Antivirus blocked the .venv folder.
echo  Delete the ".venv" folder and try again after fixing the cause.
pause
exit /b 1
