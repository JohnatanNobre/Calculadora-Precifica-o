@echo off
setlocal

call build_exe.bat
if errorlevel 1 exit /b %errorlevel%

set "ISCC=%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe"
if not exist "%ISCC%" set "ISCC=%ProgramFiles%\Inno Setup 6\ISCC.exe"
if not exist "%ISCC%" set "ISCC=%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe"
if not exist "%ISCC%" (
    echo Inno Setup 6 nao encontrado. Instale o Inno Setup 6 e tente novamente.
    exit /b 1
)

set /p APP_VERSION=<VERSION
if not defined APP_VERSION (
    echo Nao foi possivel ler a versao do arquivo VERSION.
    exit /b 1
)

if not exist "dist\installer" mkdir "dist\installer"
"%ISCC%" /DAppVersion=%APP_VERSION% installer.iss
if errorlevel 1 exit /b %errorlevel%

echo Instalador criado em dist\installer\ForjaNobre3D-Setup-%APP_VERSION%.exe
