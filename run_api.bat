@echo off
REM CrawlLama API Server - Windows
REM Runs the FastAPI server via uv (auto-syncs the environment + the `api` extra).
REM Options are passed on to app.py: run_api.bat --no-ui starts the REST API only.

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

echo ========================================
echo CrawlLama API Server
echo ========================================
echo Starting FastAPI server...
REM app.py reads the port from CRAWLLAMA_PORT, then PORT, then 8000.
set "API_PORT=8000"
if defined PORT set "API_PORT=%PORT%"
if defined CRAWLLAMA_PORT set "API_PORT=%CRAWLLAMA_PORT%"
set "NO_UI="
for %%a in (%*) do if /i "%%~a"=="--no-ui" set "NO_UI=1"
if defined NO_UI (
    echo Web UI: off ^(--no-ui^)
) else (
    echo Web UI: http://localhost:%API_PORT%/  ^(turn off with --no-ui^)
)
echo API Documentation: http://localhost:%API_PORT%/docs
echo.
echo Press Ctrl+C to stop the server
echo ========================================
echo.

REM --extra api ensures fastapi/uvicorn/starlette are present.
uv run --extra api python app.py %*
set "API_EXIT=%ERRORLEVEL%"

REM Keep window open if error occurred
if errorlevel 1 (
    echo.
    echo An error occurred. Press any key to exit...
    pause >NUL
)
REM /b keeps a calling terminal open and hands the exit code to the caller.
exit /b %API_EXIT%
