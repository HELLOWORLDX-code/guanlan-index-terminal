@echo off
setlocal EnableExtensions
set "APP_DIR=%~dp0"
set "PYTHON_EXE="

if exist "C:\Program Files\Python310\python.exe" set "PYTHON_EXE=C:\Program Files\Python310\python.exe"
if not defined PYTHON_EXE if exist "C:\Users\YOUR_USER\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe" set "PYTHON_EXE=C:\Users\YOUR_USER\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe"
if not defined PYTHON_EXE where py >nul 2>nul && set "PYTHON_EXE=py"

if not defined PYTHON_EXE (
  echo Python runtime was not found. Please install Python 3.10 or later.
  pause
  exit /b 1
)
if not exist "%APP_DIR%guanlan_app.py" (
  echo guanlan_app.py was not found beside this launcher.
  pause
  exit /b 1
)

pushd "%APP_DIR%" || exit /b 1
if /i "%PYTHON_EXE%"=="py" (
  start "Guanlan Index Valuation Terminal" py -3 "%APP_DIR%guanlan_app.py"
) else (
  start "Guanlan Index Valuation Terminal" "%PYTHON_EXE%" "%APP_DIR%guanlan_app.py"
)
popd
endlocal