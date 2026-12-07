@echo off
setlocal EnableExtensions EnableDelayedExpansion
chcp 65001 >nul
cd /d "%~dp0"

set "AUTO_YES=0"
if /i "%~1"=="--yes" set "AUTO_YES=1"
if /i "%~1"=="-y" set "AUTO_YES=1"

echo ============================================================
echo   Transcursor - Prerequisites Installer / Установка компонентов
echo ============================================================
echo Folder: %~dp0
echo.

where curl.exe >nul 2>&1
if errorlevel 1 (
    echo [ERROR] curl.exe not found. Windows 10 1803+ / Windows 11 is required.
    goto :fail
)

:: ------------------------------------------------------------
:: 1. Microsoft Visual C++ 2015-2022 Redistributable (x64)
:: ------------------------------------------------------------
echo [1/4] Checking Visual C++ Redistributable (x64)...
set "VC_OK=0"
reg query "HKLM\SOFTWARE\Microsoft\VisualStudio\14.0\VC\Runtimes\x64" /v Installed 2>nul | find "0x1" >nul && set "VC_OK=1"
if "!VC_OK!"=="1" (
    echo       OK: already installed.
) else (
    echo       Downloading Microsoft Visual C++ Redistributable x64...
    set "VC_EXE=%TEMP%\transcursor_vc_redist.x64.exe"
    curl.exe -fL --retry 3 --progress-bar "https://aka.ms/vs/17/release/vc_redist.x64.exe" -o "!VC_EXE!"
    if errorlevel 1 (
        echo [ERROR] Failed to download vc_redist.x64.exe
        goto :fail
    )
    echo       Installing Visual C++ Redistributable ^(x64^)...
    start /wait "" "!VC_EXE!" /install /passive /norestart
    set "VC_RC=!ERRORLEVEL!"
    del /f /q "!VC_EXE!" >nul 2>&1
    if not "!VC_RC!"=="0" if not "!VC_RC!"=="3010" if not "!VC_RC!"=="1638" (
        echo [WARNING] vc_redist exited with code !VC_RC! ^(continuing^).
    ) else (
        echo       OK: installed.
    )
)
echo.

:: ------------------------------------------------------------
:: 2. NLLB-200 distilled 1.3B (int8 CTranslate2) model (~1.34 GB)
:: ------------------------------------------------------------
echo [2/4] Checking translation model ^(models\nllb-1.3b^)...
set "MODEL_DIR=%~dp0models\nllb-1.3b"
set "HF_BASE=https://huggingface.co/OpenNMT/nllb-200-distilled-1.3B-ct2-int8/resolve/main"
if not exist "!MODEL_DIR!" mkdir "!MODEL_DIR!"

for %%F in (
    config.json
    generation_config.json
    shared_vocabulary.json
    special_tokens_map.json
    tokenizer_config.json
    tokenizer.json
    model.bin
) do (
    call :download_model_file "%%F"
    if errorlevel 1 goto :fail
)
echo       OK: model files ready.
echo.

:: ------------------------------------------------------------
:: 3. Optional NVIDIA CUDA cuBLAS 12 DLLs (for GPU acceleration)
:: ------------------------------------------------------------
echo [3/4] Checking NVIDIA GPU / CUDA acceleration...
set "HAS_NVIDIA=0"
where nvidia-smi.exe >nul 2>&1 && set "HAS_NVIDIA=1"
if "!HAS_NVIDIA!"=="0" if exist "%SystemRoot%\System32\nvidia-smi.exe" set "HAS_NVIDIA=1"
if "!HAS_NVIDIA!"=="0" (
    for /f "usebackq delims=" %%G in (`powershell -NoProfile -Command "try { if (Get-CimInstance Win32_VideoController -ErrorAction Stop | Where-Object { $_.Name -match 'NVIDIA' }) { '1' } else { '0' } } catch { '0' }" 2^>nul`) do set "HAS_NVIDIA=%%G"
)

if "!HAS_NVIDIA!"=="0" (
    echo       No NVIDIA GPU detected. CPU mode will be used automatically.
) else (
    if exist "%~dp0cuda\cublas64_12.dll" (
        echo       OK: cuda\cublas64_12.dll already present.
    ) else (
        where cublas64_12.dll >nul 2>&1
        if not errorlevel 1 (
            echo       OK: cublas64_12.dll found in system PATH.
        ) else (
            set "DO_CUDA=Y"
            if "!AUTO_YES!"=="0" (
                echo       NVIDIA GPU detected!
                set /p "DO_CUDA=      Download CUDA cuBLAS 12 DLLs ^(~350 MB^) for fast GPU translation? [Y/n]: "
            )
            if /i "!DO_CUDA!"=="" set "DO_CUDA=Y"
            if /i "!DO_CUDA!"=="Y" (
                call :install_cublas
                if errorlevel 1 (
                    echo [WARNING] CUDA download failed. Transcursor will still run on CPU.
                )
            ) else (
                echo       Skipped CUDA download ^(CPU mode will be used^).
            )
        )
    )
)
echo.

:: ------------------------------------------------------------
:: 4. Self-check Transcursor.exe
:: ------------------------------------------------------------
echo [4/4] Verifying Transcursor.exe...
if exist "%~dp0Transcursor.exe" (
    start /wait "" "%~dp0Transcursor.exe" --check
    if errorlevel 1 (
        echo [ERROR] Transcursor.exe --check failed! See lookup_tray.log for details.
        goto :fail
    )
    if exist "%~dp0lookup_tray.log" (
        set "LOG_FILE=%~dp0lookup_tray.log"
        for /f "usebackq delims=" %%L in (`powershell -NoProfile -Command "[Console]::OutputEncoding=[Text.UTF8Encoding]::new(); Get-Content -LiteralPath $env:LOG_FILE -Encoding UTF8 -Tail 1" 2^>nul`) do echo       %%L
    )
    echo       OK: Transcursor.exe is ready.
) else (
    echo       Transcursor.exe not found in this folder ^(model setup complete^).
)

echo.
echo ============================================================
echo   Done. Run Transcursor.exe to start the translator.
echo   Готово. Запусти Transcursor.exe для старта переводчика.
echo ============================================================
if "!AUTO_YES!"=="0" pause
exit /b 0

:: ------------------------------------------------------------
:download_model_file
set "FNAME=%~1"
set "DEST=!MODEL_DIR!\!FNAME!"
set "PART=!DEST!.part"
set "MIN_BYTES=10"
if /i "!FNAME!"=="model.bin" set "MIN_BYTES=100000000"

if exist "!DEST!" (
    for %%A in ("!DEST!") do set "FSIZE=%%~zA"
    if !FSIZE! GEQ !MIN_BYTES! (
        echo       [OK] !FNAME!
        exit /b 0
    )
    del /f /q "!DEST!" >nul 2>&1
)

echo       Downloading !FNAME!...
curl.exe -fL -C - --retry 3 --progress-bar "!HF_BASE!/!FNAME!" -o "!PART!"
if errorlevel 1 (
    echo [ERROR] Failed to download !FNAME!
    exit /b 1
)
move /y "!PART!" "!DEST!" >nul
exit /b 0

:: ------------------------------------------------------------
:install_cublas
echo       Resolving latest nvidia-cublas-cu12 wheel from PyPI...
set "WHL_URL="
for /f "usebackq delims=" %%U in (`powershell -NoProfile -Command "$r = Invoke-RestMethod 'https://pypi.org/pypi/nvidia-cublas-cu12/json'; ($r.urls | Where-Object { $_.filename -like '*win_amd64.whl' } | Select-Object -First 1).url"`) do set "WHL_URL=%%U"
if "!WHL_URL!"=="" (
    echo [ERROR] Could not resolve nvidia-cublas-cu12 URL from PyPI.
    exit /b 1
)
set "WHL_FILE=%TEMP%\transcursor_cublas_cu12.whl"
echo       Downloading cuBLAS 12 wheel...
curl.exe -fL -C - --retry 3 --progress-bar "!WHL_URL!" -o "!WHL_FILE!"
if errorlevel 1 (
    echo [ERROR] Failed to download cuBLAS wheel.
    exit /b 1
)
set "CUDA_DIR=%~dp0cuda"
if not exist "!CUDA_DIR!" mkdir "!CUDA_DIR!"
echo       Extracting cublas DLLs into cuda\...
powershell -NoProfile -Command "Add-Type -AssemblyName System.IO.Compression.FileSystem; $z = [System.IO.Compression.ZipFile]::OpenRead($env:WHL_FILE); try { foreach ($e in $z.Entries) { if ($e.FullName -like 'nvidia/cublas/bin/*.dll') { $out = Join-Path $env:CUDA_DIR $e.Name; [System.IO.Compression.ZipFileExtensions]::ExtractToFile($e, $out, $true); Write-Host ('      Extracted ' + $e.Name) } } } finally { $z.Dispose() }"
set "EX_RC=!ERRORLEVEL!"
del /f /q "!WHL_FILE!" >nul 2>&1
if not "!EX_RC!"=="0" exit /b 1
if not exist "%~dp0cuda\cublas64_12.dll" (
    echo [ERROR] cublas64_12.dll was not extracted.
    exit /b 1
)
echo       OK: CUDA cuBLAS 12 ready in cuda\.
exit /b 0

:: ------------------------------------------------------------
:fail
echo.
echo Installation failed. Check internet connection and try again.
if "!AUTO_YES!"=="0" pause
exit /b 1
