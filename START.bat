@echo off
setlocal enabledelayedexpansion
title Warehouse Tenant Radar

echo.
echo  ======================================
echo    Warehouse Tenant Radar - Setup
echo  ======================================
echo.

:: -------------------------------------------------------
:: 1. Check for Python — auto-install if missing
:: -------------------------------------------------------
where python >nul 2>nul
if %errorlevel% neq 0 (
    echo  Python not found. Installing automatically...
    echo.

    :: Download Python installer using PowerShell (built into every Windows 10/11)
    set "PY_INSTALLER=%TEMP%\python-installer.exe"
    set "PY_URL=https://www.python.org/ftp/python/3.11.9/python-3.11.9-amd64.exe"

    echo  Downloading Python 3.11...
    powershell -Command "Invoke-WebRequest -Uri '%PY_URL%' -OutFile '%PY_INSTALLER%'" 2>nul
    if not exist "%PY_INSTALLER%" (
        echo  [ERROR] Download failed. Please install Python manually:
        echo    https://www.python.org/downloads/
        pause
        exit /b 1
    )

    echo  Installing Python (this takes ~2 minutes)...
    echo  A permissions prompt may appear — click Yes.
    "%PY_INSTALLER%" /passive InstallAllUsers=0 PrependPath=1 Include_pip=1 Include_launcher=1

    if %errorlevel% neq 0 (
        echo  [ERROR] Python install failed. Please install manually:
        echo    https://www.python.org/downloads/
        pause
        exit /b 1
    )

    del "%PY_INSTALLER%" >nul 2>nul

    :: Refresh PATH so we can find python immediately
    set "PATH=%LOCALAPPDATA%\Programs\Python\Python311\;%LOCALAPPDATA%\Programs\Python\Python311\Scripts\;%PATH%"

    where python >nul 2>nul
    if %errorlevel% neq 0 (
        echo.
        echo  Python installed but not on PATH yet.
        echo  Please close this window and double-click START.bat again.
        pause
        exit /b 0
    )

    echo  Python installed successfully.
    echo.
)

:: Show Python version
for /f "tokens=2 delims= " %%v in ('python --version 2^>^&1') do set PYVER=%%v
echo  Found Python %PYVER%

:: -------------------------------------------------------
:: 2. Create virtual environment (first run only)
:: -------------------------------------------------------
if not exist ".venv" (
    echo.
    echo  Creating virtual environment... (first run only, takes ~1 min)
    python -m venv .venv
    if %errorlevel% neq 0 (
        echo  [ERROR] Failed to create virtual environment.
        pause
        exit /b 1
    )
)

:: -------------------------------------------------------
:: 3. Activate venv and install dependencies
:: -------------------------------------------------------
call .venv\Scripts\activate.bat

:: Check if streamlit is installed (proxy for "deps already installed")
python -c "import streamlit" >nul 2>nul
if %errorlevel% neq 0 (
    echo.
    echo  Installing dependencies... (first run only, takes ~2 min)
    pip install --quiet -r requirements.txt
    if %errorlevel% neq 0 (
        echo  [ERROR] Failed to install dependencies.
        pause
        exit /b 1
    )
    echo  Dependencies installed.
)

:: -------------------------------------------------------
:: 4. Create .env if missing
:: -------------------------------------------------------
if not exist ".env" (
    echo.
    echo  Creating .env from template...
    copy .env.example .env >nul
    echo  NOTE: Edit .env to add your RAPIDAPI_KEY for live job data.
    echo        The app works without it (news data still flows).
)

:: -------------------------------------------------------
:: 5. Initialize database and seed sample data
:: -------------------------------------------------------
echo.
echo  Initializing database...
python -c "from radar.db.database import init_db; init_db()"

:: Seed if database is fresh (no companies yet)
python -c "import sqlite3,os; db=os.path.join('data','radar.db'); c=sqlite3.connect(db); r=c.execute('SELECT COUNT(*) FROM companies').fetchone()[0]; c.close(); exit(0 if r>0 else 1)" >nul 2>nul
if %errorlevel% neq 0 (
    echo  Seeding sample data...
    python main.py --seed
)

:: -------------------------------------------------------
:: 6. Launch dashboard
:: -------------------------------------------------------
echo.
echo  ======================================
echo    Launching dashboard...
echo    Opening http://localhost:8501
echo  ======================================
echo.
echo  (Press Ctrl+C to stop)
echo.

:: Open browser after a short delay
start "" /b cmd /c "timeout /t 3 /nobreak >nul && start http://localhost:8501"

:: Run Streamlit
streamlit run radar/dashboard/app.py --server.port 8501 --server.headless true --theme.base dark --browser.gatherUsageStats false

endlocal
