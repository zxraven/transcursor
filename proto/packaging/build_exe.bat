@echo off
setlocal EnableExtensions
cd /d "%~dp0"

set "DIST_APP=..\dist\Transcursor"
set "STAGE=..\dist\_preserve_tmp"

if exist "%DIST_APP%\Transcursor.exe" (
    python -c "import sys; open(sys.argv[1], 'r+b').close()" "%DIST_APP%\Transcursor.exe" 2>nul
    if errorlevel 1 (
        echo [ERROR] Transcursor.exe is currently running. Exit it from the system tray and try again.
        exit /b 1
    )
)

:: Preserve already-downloaded models/, cuda/, and user settings.ini inside dist\Transcursor across rebuilds
if exist "%STAGE%" rmdir /s /q "%STAGE%"
if exist "%DIST_APP%\models" (
    mkdir "%STAGE%" 2>nul
    move "%DIST_APP%\models" "%STAGE%\models" >nul
)
if exist "%DIST_APP%\cuda" (
    mkdir "%STAGE%" 2>nul
    move "%DIST_APP%\cuda" "%STAGE%\cuda" >nul
)
if exist "%DIST_APP%\settings.ini" (
    mkdir "%STAGE%" 2>nul
    move "%DIST_APP%\settings.ini" "%STAGE%\settings.ini" >nul
)

echo Building Transcursor.exe via PyInstaller...
python -m PyInstaller --clean --noconfirm --distpath ..\dist --workpath ..\build Transcursor.spec
set "RC=%ERRORLEVEL%"

if exist "%STAGE%\models" (
    if not exist "%DIST_APP%" mkdir "%DIST_APP%"
    move "%STAGE%\models" "%DIST_APP%\models" >nul
)
if exist "%STAGE%\cuda" (
    if not exist "%DIST_APP%" mkdir "%DIST_APP%"
    move "%STAGE%\cuda" "%DIST_APP%\cuda" >nul
)
if exist "%STAGE%\settings.ini" (
    if not exist "%DIST_APP%" mkdir "%DIST_APP%"
    move "%STAGE%\settings.ini" "%DIST_APP%\settings.ini" >nul
)
if exist "%STAGE%" rmdir /s /q "%STAGE%"

if not "%RC%"=="0" (
    echo Build failed!
    exit /b %RC%
)

if exist ..\build (
    rmdir /s /q ..\build
)

copy /y install_prerequisites.bat "%DIST_APP%\install_prerequisites.bat" >nul

echo.
echo Done: proto\dist\Transcursor\Transcursor.exe
echo Run proto\dist\Transcursor\install_prerequisites.bat on a fresh PC to install VC++ Redist, models, and optional CUDA DLLs.
endlocal
