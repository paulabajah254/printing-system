@echo off
title Registration Printing System
cd /d "%~dp0"

python -c "import flask, docx, openpyxl, pypdf, yaml, comtypes" >nul 2>nul
if errorlevel 1 (
    echo Installing required packages, please wait...
    python -m pip install --disable-pip-version-check -r requirements.txt
)

python app.py
if errorlevel 1 (
    echo.
    echo The system could not start. Is it already running?
    echo If so, open http://localhost:8756
)
echo.
pause
