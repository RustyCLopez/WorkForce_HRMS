@echo off
setlocal
cd /d "%~dp0"
if not exist ".env" (
    echo Configure .env with your MySQL connection before starting WorkForce.
    echo See README.md for the XAMPP setup steps.
    pause
    exit /b 1
)
if not exist ".venv\Scripts\python.exe" (
    echo Preparing your local Python environment...
    python -m venv .venv
    if errorlevel 1 goto :failed
)
".venv\Scripts\python.exe" -c "import flask, flask_sqlalchemy, flask_login, flask_migrate, pymysql, flask_wtf, qrcode, reportlab, PIL" >nul 2>&1
if errorlevel 1 (
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt
    if errorlevel 1 goto :failed
)
".venv\Scripts\python.exe" -m flask --app app check-db --connection-only
if errorlevel 1 goto :failed
".venv\Scripts\python.exe" -m flask --app app db upgrade
if errorlevel 1 goto :failed
".venv\Scripts\python.exe" -m flask --app app check-db
if errorlevel 1 goto :failed
echo.
echo WorkForce - Human Resource Management System
echo Open http://127.0.0.1:5000 in your browser.
echo.
echo Keep this window open. Press Ctrl+C to stop the local server.
echo.
".venv\Scripts\python.exe" run.py %*
if errorlevel 1 goto :failed
exit /b 0
:failed
echo.
echo Local setup could not finish. Read the error above and README.md.
pause
exit /b 1
