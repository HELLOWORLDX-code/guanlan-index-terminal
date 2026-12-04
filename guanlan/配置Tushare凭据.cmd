@echo off
setlocal DisableDelayedExpansion
set "GUANLAN_PY=E:\观澜指数估值软件\guanlan\runtime\python\python.exe"
set "GUANLAN_PROVISION=E:\观澜指数估值软件\guanlan\provision_tushare_credential.py"

if not exist "%GUANLAN_PY%" (
  echo Controlled Python runtime is unavailable.
  pause
  exit /b 1
)
if not exist "%GUANLAN_PROVISION%" (
  echo Credential provisioner is unavailable.
  pause
  exit /b 1
)

echo Guanlan local credential setup
echo Your token will not be shown or written to a command history.
echo It is encrypted for the current Windows user in the E: runtime directory.
"%GUANLAN_PY%" -B "%GUANLAN_PROVISION%"
set "GUANLAN_EXIT=%ERRORLEVEL%"
if not "%GUANLAN_EXIT%"=="0" echo Credential setup did not complete.
pause
exit /b %GUANLAN_EXIT%
