@echo off
setlocal
cd /d "%~dp0"

echo Building Transcursor.exe via PyInstaller...
python -m PyInstaller --clean --noconfirm Transcursor.spec
if errorlevel 1 (
    echo Build failed!
    exit /b 1
)

if exist settings.ini (
    copy /y settings.ini dist\Transcursor\settings.ini >nul
)

echo.
echo Done: proto\dist\Transcursor\Transcursor.exe
echo Copy your models\ folder next to Transcursor.exe (e.g. dist\Transcursor\models\nllb-1.3b) to run standalone.
endlocal
