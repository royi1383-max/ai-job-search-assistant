@echo off
chcp 65001 >nul
setlocal
set PYTHONUTF8=1
cd /d "%~dp0"
echo.
echo === Job search - installation ===
echo.
set "PY="
py -3 -c "import sys" >nul 2>&1 && set "PY=py -3"
if not defined PY python -c "import sys" >nul 2>&1 && set "PY=python"
if not defined PY (
  echo Python not found - installing Python 3.12 ^(one time^)...
  winget install -e --id Python.Python.3.12 --silent --accept-package-agreements --accept-source-agreements
  if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" set PY="%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
)
if not defined PY (
  echo.
  echo Could not install Python automatically. Opening the download page.
  echo Install Python 3.12, tick "Add python.exe to PATH", then run Install.bat again.
  start https://www.python.org/downloads/
  pause
  exit /b 1
)
%PY% setup_local.py
if errorlevel 1 (
  echo.
  echo Installation failed. Send the text above to whoever sent you this.
)
echo.
pause
