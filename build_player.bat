@echo off
setlocal
cd /d "%~dp0"

set "DIST=%~dp0dist\PearLauncher-Player"
set "WORK=%~dp0build\PearLauncher-Player"

python -m PyInstaller --noconfirm --clean --distpath "%DIST%" --workpath "%WORK%" "%~dp0PearLauncher-Player.spec"
if errorlevel 1 (
    echo.
    echo A compilacao do Pear Launcher Player falhou.
    exit /b 1
)

echo.
echo PearLauncher-Player.exe criado em "%DIST%".
