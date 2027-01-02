@echo off
REM Health Dashboard Starter Script for Windows (uv-based).

REM Run from the project directory, wherever the script was called from.
REM setlocal gives a calling terminal its own directory and variables back.
setlocal
cd /d "%~dp0.." || exit /b 1

REM Cleanup problematic NUL file if it exists (Windows filesystem bug)
if exist "nul" del /F /Q "\\?\%CD%\nul" 2>NUL

echo ============================================================
echo   CrawlLama Health Dashboard Starter
echo ============================================================
echo.

REM uv manages the environment from pyproject.toml + uv.lock.
where uv >NUL 2>NUL
if errorlevel 1 (
    echo [ERROR] uv is not installed!
    echo.
    echo Installation guide: https://docs.astral.sh/uv/getting-started/installation/
    echo Then provision the environment:
    echo   setup.bat
    echo.
    pause
    exit /b 1
)

echo Starting Health Dashboard...
echo.

REM "uv run" ensures the .venv exists and matches uv.lock before launching.
uv run python scripts\health-dashboard.py
set "DASH_EXIT=%ERRORLEVEL%"

REM If dashboard exits with error
if not "%DASH_EXIT%"=="0" (
    echo.
    echo ============================================================
    echo Dashboard exited with an error.
    echo ============================================================
    echo.
    pause
    exit /b %DASH_EXIT%
)

echo.
echo ============================================================
echo Dashboard closed successfully.
echo ============================================================
echo.
