@echo off
REM ==========================================================================
REM  OPTIONAL: build a standalone "SF Migration Toolkit.exe" for colleagues
REM  who do not have Python. Run "Start SF Migration.bat" once first.
REM  Result: dist\SF Migration Toolkit\  (zip that folder and share it)
REM ==========================================================================
setlocal
cd /d "%~dp0"
set "VPY=%~dp0.venv\Scripts\python.exe"
if not exist "%VPY%" (
  echo Please run "Start SF Migration.bat" once first, then run this again.
  pause & exit /b 1
)
echo Installing PyInstaller...
"%VPY%" -m pip install --disable-pip-version-check -q pyinstaller
if errorlevel 1 goto fail

echo Building... (2-5 minutes)
"%VPY%" -m PyInstaller --noconfirm --clean --windowed --name "SF Migration Toolkit" ^
  --add-data "sfmig\webapp\static;sfmig\webapp\static" ^
  --collect-submodules sfmig ^
  --hidden-import openpyxl --hidden-import xlrd --hidden-import pdfplumber --hidden-import docx ^
  --hidden-import ftfy --hidden-import rapidfuzz --hidden-import charset_normalizer ^
  app_launcher.py
if errorlevel 1 goto fail

echo Copying samples, custom rules and templates next to the exe...
xcopy /e /i /y samples "dist\SF Migration Toolkit\samples" >nul
xcopy /e /i /y custom_rules "dist\SF Migration Toolkit\custom_rules" >nul
xcopy /e /i /y templates "dist\SF Migration Toolkit\templates" >nul
copy /y "START HERE.txt" "dist\SF Migration Toolkit\" >nul

echo.
echo Done: dist\SF Migration Toolkit\SF Migration Toolkit.exe
echo Zip the whole "dist\SF Migration Toolkit" folder to share it.
explorer "dist\SF Migration Toolkit"
pause
exit /b 0

:fail
echo Build failed - see messages above.
pause
exit /b 1
