@echo off
rem Desktop AI Office Assistant - one-click start from the source code.
rem First run: creates .venv, installs the libraries and downloads the AI models (internet, about 8 GB,
rem 20-40 minutes). Every later run starts the app at once and works offline (except the online features).
setlocal
cd /d "%~dp0"
title Desktop AI Office Assistant

set "PY="
py -3.12 -c "import sys" >nul 2>&1 && set "PY=py -3.12"
if not defined PY python -c "import sys; sys.exit(0 if sys.version_info[:2] == (3, 12) else 1)" >nul 2>&1 && set "PY=python"
if not defined PY (
  echo.
  echo  Python 3.12 is needed and was not found.
  echo  Install it from https://www.python.org/downloads/release/python-31210/
  echo  ^(tick "Add python.exe to PATH"^), then run this file again.
  echo.
  pause
  exit /b 1
)

rem Windows refuses paths over 260 characters, and some library files sit about 120 characters deep in .venv
%PY% -c "import os, sys; sys.exit(1 if len(os.getcwd()) > 110 else 0)"
if errorlevel 1 (
  echo.
  echo  This folder's path is too long for Windows to install the libraries:
  echo    %CD%
  echo  Move the folder somewhere short, for example C:\OfficeAssistant, and run run.bat from there.
  echo.
  pause
  exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
  echo [1/3] Creating the Python environment ...
  %PY% -m venv .venv || goto :failed
)

if not exist ".venv\setup-complete.txt" (
  echo [2/3] Installing the libraries - this needs the internet and takes a while the first time ...
  ".venv\Scripts\python.exe" -m pip install --upgrade pip || goto :failed
  ".venv\Scripts\python.exe" -m pip install -r requirements.txt --extra-index-url https://download.pytorch.org/whl/cu130 || goto :failed
  echo [3/3] Downloading the AI models ^(detection, summarizer, translator^) ...
  ".venv\Scripts\python.exe" tools\fetch_models.py || goto :failed
  echo done> ".venv\setup-complete.txt"
)

echo Starting Desktop AI Office Assistant ...
".venv\Scripts\python.exe" main.py
exit /b %errorlevel%

:failed
echo.
echo  Setup stopped with an error ^(see the messages above^). Check the internet connection and run
echo  this file again: finished steps are not repeated.
echo.
pause
exit /b 1
