@echo off
setlocal
cd /d "%~dp0"

set "BUILD_VENV=.venv-build"
if not exist "%BUILD_VENV%\Scripts\python.exe" (
  echo [ImgVault] Build venv not found. Nuitka cannot use the Microsoft Store Python.
  echo [ImgVault] Create a build venv with python.org Python 3.13:
  echo [ImgVault]   py -3.13 -m venv %BUILD_VENV%
  echo [ImgVault]   %BUILD_VENV%\Scripts\python.exe -m pip install -r requirements.txt "nuitka>=2.7" ordered-set ziglang
  exit /b 1
)

set "PATH=%CD%\%BUILD_VENV%\Lib\site-packages\ziglang;%PATH%"
set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8

echo [ImgVault] Building standalone executable with Nuitka...
"%BUILD_VENV%\Scripts\python.exe" -m nuitka --mode=standalone --zig --assume-yes-for-downloads --enable-plugin=pyside6 --include-package=imgvault --nofollow-import-to=tests --windows-console-mode=disable --windows-icon-from-ico=assets\imgvault.ico --company-name=ImgVault --product-name=ImgVault --file-version=1.1.0.0 --product-version=1.1.0.0 --file-description="ImgVault image compressor" --copyright=ImgVault --output-dir=dist --output-filename=ImgVault.exe --remove-output --quiet imgvault\__main__.py

if errorlevel 1 (
  echo.
  echo [ImgVault] Build failed.
  exit /b 1
)

if exist "dist\ImgVault.dist" rmdir /s /q "dist\ImgVault.dist"
if exist "dist\__main__.dist" move /y "dist\__main__.dist" "dist\ImgVault.dist" >nul

echo.
echo [ImgVault] Build finished: dist\ImgVault.dist\ImgVault.exe
echo [ImgVault] Distribute the whole ImgVault.dist folder, not the exe alone.
exit /b 0