@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo Optional: connect HireMe (needs Google Chrome and a free HireMe account).
echo A Chrome window will open. Log in there, then close it.
echo.
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check playwright
".venv\Scripts\python.exe" -m tools.site_login hiremetech
echo.
echo Done. The next refresh will include HireMe jobs.
pause
