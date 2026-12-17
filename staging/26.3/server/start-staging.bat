@echo off
setlocal
cd /d "%~dp0"
title Pear staging - Minecraft 26.3 / Paper

set "JAVA_EXE="
if defined PEAR_JAVA_HOME if exist "%PEAR_JAVA_HOME%\bin\java.exe" set "JAVA_EXE=%PEAR_JAVA_HOME%\bin\java.exe"

if not defined JAVA_EXE (
    for /d %%R in ("%LOCALAPPDATA%\PearLauncher\runtimes\temurin-25*") do (
        for /d %%V in ("%%~fR\*") do if exist "%%~fV\bin\java.exe" set "JAVA_EXE=%%~fV\bin\java.exe"
    )
)

if not defined JAVA_EXE set "JAVA_EXE=java"

"%JAVA_EXE%" -version 2>&1 | findstr /C:"25." >nul
if errorlevel 1 (
    echo Java 25 was not found. Install Java 25 or set PEAR_JAVA_HOME to its JDK/JRE folder.
    echo Example: set PEAR_JAVA_HOME=C:\path\to\jdk-25
    goto :finish
)

if not exist "paper.jar" (
    echo paper.jar is missing. Run: python scripts/prepare_staging.py
    goto :finish
)

findstr /I /R /C:"^eula=true$" "eula.txt" >nul 2>nul
if errorlevel 1 (
    echo Read the Minecraft EULA and set eula=true in eula.txt only if you accept it.
    goto :finish
)

echo Starting Pear staging server - Minecraft 26.3 / Paper
"%JAVA_EXE%" -Xms1G -Xmx3G -jar paper.jar nogui

:finish
pause
endlocal
