@echo off
setlocal

set "PYTHON=python"
if exist ".venv\Scripts\python.exe" set "PYTHON=.venv\Scripts\python.exe"
if exist ".venv\bin\python.exe" set "PYTHON=.venv\bin\python.exe"

"%PYTHON%" -m pip install -r requirements-build.txt
if errorlevel 1 exit /b %errorlevel%

"%PYTHON%" -m PyInstaller --noconfirm --clean --onefile --windowed --name ForjaNobre3D --icon=ForjaNobre3D.ico --add-data "VERSION;." --add-data "forja_nobre_logo.png;." --add-data "forja_nobre_logo_small.png;." --add-data "forja_nobre_logo_pdf.jpg;." calculadora_precificacao.py
if errorlevel 1 exit /b %errorlevel%

echo Executavel criado em dist\ForjaNobre3D.exe
