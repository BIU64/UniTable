@echo off
setlocal
cd /d "%~dp0"

if "%UNITABLE_DATA_DIR%"=="" set "UNITABLE_DATA_DIR=%USERPROFILE%\UniTableData"
if "%UNITABLE_PORT%"=="" set "UNITABLE_PORT=8768"

where py >nul 2>&1
if %errorlevel%==0 (
  set "PY_CMD=py -3"
) else (
  set "PY_CMD=python"
)

%PY_CMD% -c "import sys; assert sys.version_info >= (3, 10)" >nul 2>&1
if not %errorlevel%==0 (
  echo [UniTable] Python 3.10 or newer is required: https://www.python.org/downloads/
  pause
  exit /b 1
)

echo [UniTable] Starting workbench at http://127.0.0.1:%UNITABLE_PORT%
echo [UniTable] Data directory: %UNITABLE_DATA_DIR%
%PY_CMD% server.py --host 127.0.0.1 --port %UNITABLE_PORT% --data-dir "%UNITABLE_DATA_DIR%" --open %*
