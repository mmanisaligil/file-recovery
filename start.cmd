@echo off
title File recovery
cd /d "%~dp0"
set PY=python
python --version >nul 2>&1 || set PY=py -3
%PY% --version >nul 2>&1
if errorlevel 1 (
  echo Python 3 was not found. Install it from https://www.python.org/downloads/ and start again.
  pause
  exit /b 1
)
%PY% -B -m recovery %*
if errorlevel 1 pause
