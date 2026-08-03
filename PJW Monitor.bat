@echo off
REM ---------------------------------------------------------------------------
REM  PJW Monitor - live FER telemetry dashboard
REM  Double-click this file. It uses the model-zoo virtual environment's Python,
REM  so no system-wide Python installation is required.
REM
REM  The board must be RUNNING (boot-from-flash, boot switch LEFT).
REM ---------------------------------------------------------------------------
setlocal

set "VENV_PY=C:\Users\alexi\Desktop\stm32ai-modelzoo-services\.venv\Scripts\pythonw.exe"
set "VENV_PY_CONSOLE=C:\Users\alexi\Desktop\stm32ai-modelzoo-services\.venv\Scripts\python.exe"
set "MONITOR=%~dp0pjw.py"

if not exist "%MONITOR%" (
  echo ERROR: cannot find "%MONITOR%"
  pause
  exit /b 1
)

REM pythonw.exe launches without a console window; fall back to python.exe
if exist "%VENV_PY%" (
  start "" "%VENV_PY%" "%MONITOR%" monitor %*
) else if exist "%VENV_PY_CONSOLE%" (
  start "" "%VENV_PY_CONSOLE%" "%MONITOR%" monitor %*
) else (
  echo ERROR: no Python found in the model-zoo venv:
  echo   %VENV_PY_CONSOLE%
  echo Create it with:  uv venv --python 3.12.9
  pause
  exit /b 1
)

endlocal
