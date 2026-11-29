@echo off
setlocal
cd /d "%~dp0"
set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8

if not exist ".venv\Scripts\python.exe" (
  echo [ImgVault] Creating virtual environment...
  python -m venv --system-site-packages .venv
  if errorlevel 1 goto :error
)

".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 goto :error

".venv\Scripts\python.exe" -m imgvault
echo.
echo [ImgVault] exited with code %errorlevel%.
pause
exit /b 0

:error
echo.
echo [ImgVault] Setup failed.
pause
exit /b 1
