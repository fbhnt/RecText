@echo off
setlocal
set "APP_DIR=%~dp0"
if "%APP_DIR:~-1%"=="\" set "APP_DIR=%APP_DIR:~0,-1%"
cd /d "%APP_DIR%"
if not exist "%APP_DIR%\runtime\python.exe" (
    echo [ERROR] runtime\python.exe not found in %APP_DIR%
    pause
    exit /b 1
)
if exist "%APP_DIR%\tools" set "PATH=%APP_DIR%\tools;%PATH%"
set "QSG_RHI_BACKEND=d3d11"
echo Starting RecText (debug console)...
"%APP_DIR%\runtime\python.exe" "%APP_DIR%\desktop\app.py"
echo.
echo Process exited with code %ERRORLEVEL%
pause
