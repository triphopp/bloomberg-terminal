@echo off
:: ceres - start everything.
:: Thin wrapper around ceres.exe (the real launcher, tools\launcher).
:: Builds the exe on first run if it is not there yet.
setlocal
cd /d "%~dp0"

if not exist "ceres.exe" (
    echo  Launcher not built yet - building...
    call "tools\launcher\build.bat" || (
        echo.
        echo  Build failed. Falling back to the PowerShell launcher.
        powershell -NoProfile -ExecutionPolicy Bypass -File "scripts\win\start.ps1"
        exit /b
    )
)

start "" "ceres.exe" %*
endlocal
