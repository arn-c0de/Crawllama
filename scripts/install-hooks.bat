@echo off
set SCRIPT_DIR=%~dp0
cd /d "%SCRIPT_DIR%.." || exit /b 1

echo Installing Git hooks...
REM Any failing copy aborts: a final check would see only the last "copy".
REM Copy bash hooks (for Git Bash / Unix-style environments)
copy .git-hooks\pre-commit .git\hooks\pre-commit || goto :failed
copy .git-hooks\pre-push .git\hooks\pre-push || goto :failed

REM Copy Windows batch hooks (for native Windows/git.exe)
copy .git-hooks\pre-commit.bat .git\hooks\pre-commit.bat || goto :failed
copy .git-hooks\pre-push.bat .git\hooks\pre-push.bat || goto :failed

echo Git hooks installed successfully!
exit /b 0

:failed
echo Failed to install Git hooks.
exit /b 1
