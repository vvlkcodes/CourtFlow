@echo off
setlocal
cd /d "%~dp0"

where python >nul 2>nul
if errorlevel 1 (
  echo Python was not found. Install Python 3 and select "Add Python to PATH" during setup.
  pause
  exit /b 1
)

set "COURTFLOW_VENV=%LOCALAPPDATA%\CourtFlow\.venv"
if not exist "%COURTFLOW_VENV%\Scripts\python.exe" (
  echo Preparing CourtFlow's local Python environment...
  python -m venv "%COURTFLOW_VENV%"
  if errorlevel 1 (
    echo Could not create the local environment.
    pause
    exit /b 1
  )
)

"%COURTFLOW_VENV%\Scripts\python.exe" -c "import flask, jwt, pymysql" >nul 2>nul
if errorlevel 1 (
  echo Installing CourtFlow dependencies. This is only needed on first launch...
  "%COURTFLOW_VENV%\Scripts\python.exe" -m pip install -r requirements.txt
  if errorlevel 1 (
    echo Dependency installation failed. Check your internet connection and try again.
    pause
    exit /b 1
  )
)

echo Starting CourtFlow at http://127.0.0.1:5000
start "CourtFlow server - close this window to stop" /min "%COURTFLOW_VENV%\Scripts\python.exe" "%~dp0app.py"
timeout /t 2 /nobreak >nul
start "" "http://127.0.0.1:5000"
echo CourtFlow opened in your browser. Keep the minimized CourtFlow server window running.
pause
