@echo off
REM Builds a single-file FlowScanner.exe (no Python needed to run it afterwards).
setlocal
cd /d "%~dp0"

set "PY=py"
where py >nul 2>nul || set "PY=python"
%PY% --version >nul 2>nul || (
    echo Python 3 is required to BUILD the exe. Install it with:  winget install -e --id Python.Python.3.12
    pause
    exit /b 1
)

echo Installing PyInstaller...
%PY% -m pip install --upgrade pyinstaller || goto :fail

echo Building FlowScanner.exe ...
%PY% -m PyInstaller --noconfirm --clean --onefile --windowed --name FlowScanner --icon assets\app.ico --add-data "assets\app.ico;assets" --add-data "assets\app.png;assets" flow_scanner.py || goto :fail

copy /y "dist\FlowScanner.exe" "%~dp0FlowScanner.exe" >nul
rmdir /s /q build 2>nul
del /q FlowScanner.spec 2>nul

echo.
echo  Done!  FlowScanner.exe is in this folder:
echo    %~dp0FlowScanner.exe
echo  You can move it anywhere (e.g. your Desktop) and double-click to run.
echo.
pause
exit /b 0

:fail
echo.
echo  Build failed - see the messages above.
pause
exit /b 1
