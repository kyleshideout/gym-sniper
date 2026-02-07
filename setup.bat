@echo off
REM ===========================================
REM Gym Sniper - Setup Script (Windows)
REM ===========================================

echo.
echo  Gym Sniper Setup
echo ====================
echo.

REM Check Python
echo Checking Python...
python --version >nul 2>&1
if errorlevel 1 (
    echo X Python not found. Please install Python 3.8+ from python.org
    pause
    exit /b 1
)
echo V Python found
echo.

REM Install dependencies
echo Installing Python packages...
pip install -r requirements.txt
if errorlevel 1 (
    echo X Failed to install packages
    pause
    exit /b 1
)
echo V Packages installed
echo.

REM Install Playwright browser
echo Installing browser (this may take a minute)...
playwright install chromium
if errorlevel 1 (
    echo X Failed to install browser
    pause
    exit /b 1
)
echo V Browser installed
echo.

REM Create .env if it doesn't exist
if not exist .env (
    echo Creating .env file...
    copy .env.example .env >nul
    echo V Created .env file
    echo.
    echo !! IMPORTANT: Edit .env with your gym credentials!
    echo    Open .env in Notepad and fill in:
    echo    GYM_USERNAME=your_username
    echo    GYM_PASSWORD=your_password
) else (
    echo V .env file already exists
)

echo.
echo ====================
echo V Setup complete!
echo ====================
echo.
echo Next steps:
echo   1. Edit .env with your gym credentials
echo   2. Run: python reserve_squash.py --inspect
echo   3. Update SELECTORS in reserve_squash.py based on what you see
echo   4. Test: python reserve_squash.py --book
echo   5. Snipe: python reserve_squash.py --snipe
echo.
pause
