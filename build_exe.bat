@echo off
chcp 65001 >nul
title Build Claude Usage Widget -^> EXE
echo.
echo  ============================================
echo   Claude Usage Widget  -  portable .exe build
echo  ============================================
echo.

rem -- this .bat must sit NEXT TO claude_usage_widget.pyw (+ the .ico) --
cd /d "%~dp0"
if not exist "claude_usage_widget.pyw" (
    echo [ERROR] claude_usage_widget.pyw not found next to this .bat
    pause & exit /b 1
)

set "ICON_ARGS="
if exist "claude_usage_widget.ico" (
    set "ICON_ARGS=--icon claude_usage_widget.ico --add-data claude_usage_widget.ico;."
    echo [i] Icon found: it will be embedded in the exe and shown in the taskbar.
) else (
    echo [i] claude_usage_widget.ico not found - building without a custom icon.
)

rem -- copyright + description embedded into the exe (Properties -^> Details) --
set "VER_ARGS="
if exist "version_info.txt" (
    set "VER_ARGS=--version-file version_info.txt"
    echo [i] version_info.txt found: copyright and description will be embedded.
) else (
    echo [i] version_info.txt not found - building without embedded version info.
)

set "PY=python"
%PY% --version >nul 2>nul
if errorlevel 1 (
    set "PY=py -3"
    %PY% --version >nul 2>nul
    if errorlevel 1 (
        echo [ERROR] Python is not installed. Get it from https://www.python.org/downloads/
        echo         and tick "Add Python to PATH" during install.
        pause & exit /b 1
    )
)
echo [1/3] Python found:
%PY% --version

echo [2/3] Installing / updating PyInstaller...
%PY% -m pip install --upgrade --quiet pyinstaller
if errorlevel 1 (
    echo [ERROR] PyInstaller install failed. Check your internet connection.
    pause & exit /b 1
)

echo [3/3] Building the executable (takes ~1 minute)...
%PY% -m PyInstaller --onefile --noconsole --clean ^
    --name ClaudeUsageWidget ^
    %VER_ARGS% ^
    --hidden-import tkinter ^
    --exclude-module numpy ^
    %ICON_ARGS% ^
    claude_usage_widget.pyw
if errorlevel 1 (
    echo [ERROR] Build failed. See the messages above.
    pause & exit /b 1
)

if exist "ClaudeUsageWidget.exe" del "ClaudeUsageWidget.exe"
move /y "dist\ClaudeUsageWidget.exe" "ClaudeUsageWidget.exe" >nul
rmdir /s /q build dist 2>nul
del /q ClaudeUsageWidget.spec 2>nul

echo.
echo  ============================================
echo   DONE!  -^>  ClaudeUsageWidget.exe
echo  ============================================
echo.
echo  - Runs on any Windows 10/11, NO Python required.
echo  - Copyright + description are embedded: right-click the exe -^>
echo    Properties -^> Details (Company, File description, Copyright).
echo  - The icon is embedded: you'll see it on the exe file,
echo    in the taskbar and in Alt+Tab.
echo  - First run: Windows SmartScreen may warn (unsigned exe):
echo    "More info" -^> "Run anyway".
echo  - Whoever runs it must have Claude Code logged in on THEIR
echo    machine (it reads THEIR account, not yours).
echo.
pause
