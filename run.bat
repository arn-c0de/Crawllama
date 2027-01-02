@echo off
REM CrawlLama Run Script - Windows
REM Runs CrawlLama via uv (auto-syncs the environment from uv.lock).

REM Run from the project directory, wherever the script was called from.
REM setlocal gives a calling terminal its own directory and variables back.
setlocal
cd /d "%~dp0" || exit /b 1

REM Cleanup problematic NUL file if it exists (Windows filesystem bug)
if exist "nul" del /F /Q "\\?\%CD%\nul" 2>NUL

where uv >NUL 2>NUL
if errorlevel 1 (
    echo ERROR: uv is not installed!
    echo Installation guide: https://docs.astral.sh/uv/getting-started/installation/
    echo Then run setup.bat to provision the environment.
    echo.
    pause
    exit /b 1
)

REM "uv run" ensures the .venv exists and matches uv.lock before launching.
uv run python main.py %*
REM /b keeps a calling terminal open and hands the exit code to the caller.
exit /b %ERRORLEVEL%
