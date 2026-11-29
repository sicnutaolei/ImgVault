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

".venv\Scripts\python.exe" -c "import numpy, zstandard, send2trash, PySide6, PIL" >nul 2>&1
if errorlevel 1 (
  echo [ImgVault] Installing dependencies...
  ".venv\Scripts\python.exe" -m pip install -r requirements.txt
  if errorlevel 1 (
    echo [ImgVault] Default index failed, retrying with Aliyun mirror...
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt -i https://mirrors.aliyun.com/pypi/simple/
    if errorlevel 1 goto :error
  )
)

start "" ".venv\Scripts\pythonw.exe" -m imgvault
exit /b 0

:error
echo.
echo [ImgVault] Setup failed. Run run_debug.bat for details.
pause
exit /b 1
