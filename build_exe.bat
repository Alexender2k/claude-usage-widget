@echo off
chcp 65001 >nul
title Build Claude Usage Widget -^> EXE
echo.
echo  ============================================
echo   Claude Usage Widget  -  portable .exe build
echo  ============================================
echo.

rem -- this .bat must sit NEXT TO claude_usage_widget.pyw, its two modules
rem    (claude_usage_core.py, claude_usage_win32.py) and the .ico --
cd /d "%~dp0"
for %%F in (claude_usage_widget.pyw claude_usage_core.py claude_usage_win32.py) do (
    if not exist "%%F" (
        echo [ERROR] %%F not found next to this .bat - keep the three source
        echo         files together ^(PyInstaller bundles the modules into the exe^).
        pause & exit /b 1
    )
)

rem -- a running widget locks ClaudeUsageWidget.exe: the final replace fails --
tasklist /fi "imagename eq ClaudeUsageWidget.exe" 2>nul | find /i "ClaudeUsageWidget.exe" >nul
if not errorlevel 1 (
    echo [!] ClaudeUsageWidget.exe is currently RUNNING. Close it first,
    echo     or the freshly built exe cannot replace the old one.
    echo.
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

rem -- find Python: try 'python', then the 'py -3' launcher (no nested-if
rem    re-expansion: %VAR% inside a parenthesized block is expanded at parse
rem    time, which made the old fallback dead code) --
set "PY="
python --version >nul 2>nul && set "PY=python"
if not defined PY py -3 --version >nul 2>nul && set "PY=py -3"
if not defined PY (
    echo [ERROR] Python is not installed. Get it from https://www.python.org/downloads/
    echo         and tick "Add Python to PATH" during install.
    pause & exit /b 1
)
echo [1/4] Python found:
%PY% --version

echo [2/4] Installing dependencies (pillow, pystray, psutil, pyinstaller)...
if exist "requirements.txt" (
    %PY% -m pip install --quiet -r requirements.txt
) else (
    %PY% -m pip install --upgrade --quiet pillow pystray psutil pyinstaller
)
if errorlevel 1 (
    echo [ERROR] pip install failed. Check your internet connection.
    pause & exit /b 1
)

echo [3/4] Verifying runtime dependencies...
%PY% -c "import tkinter, PIL, pystray, psutil" 2>nul
if errorlevel 1 (
    echo [ERROR] A runtime dependency is missing or broken. Run:
    echo         %PY% -m pip install -r requirements.txt
    pause & exit /b 1
)

echo [4/4] Building the executable (takes ~1 minute)...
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

if exist "ClaudeUsageWidget.exe" del "ClaudeUsageWidget.exe" 2>nul
move /y "dist\ClaudeUsageWidget.exe" "ClaudeUsageWidget.exe" >nul
if errorlevel 1 (
    echo.
    echo [ERROR] Could not replace ClaudeUsageWidget.exe - is the widget
    echo         still running? Close it, then copy the fresh build from
    echo         dist\ClaudeUsageWidget.exe manually - it was NOT deleted.
    pause & exit /b 1
)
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
