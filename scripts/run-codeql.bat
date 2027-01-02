@echo off
REM CodeQL Scan Script for Crawllama

set SCRIPT_DIR=%~dp0
cd /d "%SCRIPT_DIR%.." || exit /b 1
REM The analysis writes into reports\, which a fresh checkout does not have.
if not exist reports mkdir reports

echo Starting CodeQL scan for Crawllama...
echo.

REM Create database
echo Creating CodeQL database...
codeql database create codeql-db --language=python --source-root=. --overwrite
if %ERRORLEVEL% neq 0 (
    echo Error creating database
    exit /b 1
)

echo.
REM Run analysis
echo Running security and quality analysis...
codeql database analyze codeql-db codeql/python-queries:codeql-suites/python-security-and-quality.qls --format=sarif-latest --output=reports\codeql-results.sarif --download
if %ERRORLEVEL% neq 0 (
    echo Error running analysis
    exit /b 1
)

echo.
echo Analysis complete! Results saved to reports\codeql-results.sarif
echo.
echo To view results in VS Code, install the CodeQL extension and open the SARIF file.
echo.
pause
