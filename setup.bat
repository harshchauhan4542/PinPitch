@echo off
title Outreach Engine setup
cd /d "%~dp0"
echo.
echo  Setting up Outreach Engine for local development...
where python >nul 2>nul || (echo  Python is not installed. Get it from https://www.python.org/downloads/ and tick "Add python.exe to PATH". & pause & exit /b 1)
if not exist ".venv" python -m venv .venv
".venv\Scripts\python.exe" -m pip install --upgrade pip -q
".venv\Scripts\python.exe" -m pip install -r requirements-dev.txt -q || (echo  Installing failed. Check your internet connection and run setup.bat again. & pause & exit /b 1)
if not exist ".env" copy ".env.example" ".env" >nul
echo.
echo  Done. Add GOOGLE_PLACES_KEY (and GEMINI_KEY) to .env, then double-click start.bat.
echo.
pause
