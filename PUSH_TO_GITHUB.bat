@echo off
setlocal EnableExtensions
set "REPO=https://github.com/vvlkcodes/CourtFlow.git"
set "WORK=%TEMP%\CourtFlow-github-push"
echo CourtFlow - one-click GitHub upload
echo Repository: %REPO%
echo.
where git >nul 2>&1
if errorlevel 1 (
  echo ERROR: Git for Windows is not installed or not available in PATH.
  echo Install it from https://git-scm.com/download/win, then run this file again.
  pause
  exit /b 1
)
if exist "%WORK%" rmdir /s /q "%WORK%"
echo Cloning the repository...
git clone "%REPO%" "%WORK%"
if errorlevel 1 goto :failed
echo Copying CourtFlow source. Secrets and runtime data are excluded...
robocopy "%~dp0." "%WORK%" /E /XD .git __pycache__ .venv venv .pytest_cache /XF .env *.db *.sqlite *.sqlite3 *.zip *.tar *.tar.gz *.log *.pyc
if errorlevel 8 goto :failed
pushd "%WORK%"
git add -A
git diff --cached --quiet
if not errorlevel 1 (
  echo No changes to upload.
  popd
  exit /b 0
)
git commit -m "Add CourtFlow application with Supabase PostgreSQL support"
if errorlevel 1 goto :failed_in_work
echo Uploading project to GitHub...
git push -u origin main
if errorlevel 1 goto :failed_in_work
echo.
echo SUCCESS: Full CourtFlow source uploaded.
echo https://github.com/vvlkcodes/CourtFlow
popd
pause
exit /b 0
:failed_in_work
popd
:failed
echo.
echo Upload failed. Review the Git error above and try again.
pause
exit /b 1
