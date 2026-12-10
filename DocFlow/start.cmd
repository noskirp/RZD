@echo off
setlocal
cd /d "%~dp0"
chcp 65001 >nul
if exist ".venv\Scripts\python.exe" goto install
py -3 -c "import sys;sys.exit(sys.version_info < (3,10))" >nul 2>nul
if not errorlevel 1 (
  py -3 -m venv .venv
  goto install
)
python -c "import sys;sys.exit(sys.version_info < (3,10))" >nul 2>nul
if not errorlevel 1 (
  python -m venv .venv
  goto install
)
winget install --id Python.Python.3.12 -e --scope user --accept-package-agreements --accept-source-agreements
if errorlevel 1 goto fail
"%LocalAppData%\Programs\Python\Python312\python.exe" -m venv .venv
:install
if not exist ".venv\Scripts\python.exe" goto fail
".venv\Scripts\python.exe" -c "import fastapi, uvicorn, lxml, httpx, python_multipart; from docflow.server import app_factory" >nul 2>nul
if not errorlevel 1 goto start
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 goto fail
:start
".venv\Scripts\python.exe" run.py --open %*
if errorlevel 1 goto fail
exit /b 0
:fail
echo Запуск не выполнен. Проверьте наличие Python 3.10+ или winget и доступ к PyPI при первой установке.
pause
exit /b 1
