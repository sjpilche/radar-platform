@echo off
setlocal enabledelayedexpansion
title Finance Lead Radar

echo.
echo  ========================================
echo    Finance Lead Radar
echo  ========================================
echo.

:: -------------------------------------------------------
:: 1. Check for Python
:: -------------------------------------------------------
where python >nul 2>nul
if %errorlevel% neq 0 (
    echo  [ERROR] Python not found. Please install Python 3.11+:
    echo    https://www.python.org/downloads/
    pause
    exit /b 1
)

for /f "tokens=2 delims= " %%v in ('python --version 2^>^&1') do set PYVER=%%v
echo  Found Python %PYVER%

:: -------------------------------------------------------
:: 2. Set paths
:: -------------------------------------------------------
set "SCRIPT_DIR=%~dp0"
set "APP_DIR=%SCRIPT_DIR%apps\finance_lead_radar"
set "DASHBOARD=%APP_DIR%\dashboard\Home.py"
set "INBOX=%APP_DIR%\data\inbox"

:: -------------------------------------------------------
:: 3. Kill anything on port 8501
:: -------------------------------------------------------
echo.
echo  [1/4] Clearing port 8501...
powershell -Command "Get-NetTCPConnection -LocalPort 8501 -ErrorAction SilentlyContinue | ForEach-Object { Stop-Process -Id $_.OwningProcess -Force -ErrorAction SilentlyContinue }" 2>nul
echo         Port 8501 cleared.

:: -------------------------------------------------------
:: 4. Restore .done CSVs so they can be re-ingested
:: -------------------------------------------------------
echo  [2/4] Checking inbox...
if not exist "%INBOX%" mkdir "%INBOX%"
set restored=0
for %%f in ("%INBOX%\*.csv.done") do (
    if exist "%%f" (
        set "newname=%%~nf"
        ren "%%f" "!newname!" 2>nul
        set /a restored+=1
    )
)
if !restored! GTR 0 (
    echo         Restored !restored! CSV file(s^) for re-processing.
) else (
    echo         Inbox ready.
)

:: -------------------------------------------------------
:: 5. Run the full pipeline
:: -------------------------------------------------------
echo  [3/4] Running pipeline...
echo.
cd /d "%SCRIPT_DIR%"
python "%APP_DIR%\main.py" --full-run
if errorlevel 1 (
    echo.
    echo  [WARNING] Pipeline had errors. Dashboard will still launch.
)
echo.

:: -------------------------------------------------------
:: 6. Launch dashboard
:: -------------------------------------------------------
echo  [4/4] Launching dashboard...
echo.
echo  ========================================
echo    Dashboard: http://localhost:8501
echo    Press Ctrl+C to stop
echo  ========================================
echo.

:: Open browser after 3 seconds
start "" /b cmd /c "timeout /t 3 /nobreak >nul && start http://localhost:8501"

:: Run Streamlit
streamlit run "%DASHBOARD%" --server.port 8501 --server.headless true --browser.gatherUsageStats false

endlocal
