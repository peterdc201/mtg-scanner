@echo off
rem Builds a standalone "MTG Card Scanner.exe" in the dist folder.
rem Needs Python 3.12+ from python.org (tick "Add python.exe to PATH" when installing).
cd /d "%~dp0"
python -m venv .build-env || goto :error
call .build-env\Scripts\activate.bat
python -m pip install --upgrade pip
python -m pip install -r requirements.txt -c constraints.txt pyinstaller
if errorlevel 1 (
  echo.
  echo The tested versions don't fit this Python. Trying versions that do...
  python -m pip install -r requirements.txt pyinstaller || goto :error
)
python -m PyInstaller --noconfirm --clean --onefile --windowed ^
  --name "MTG Card Scanner" --icon assets\icon.ico ^
  --collect-data customtkinter run_scanner.py || goto :error
echo.
echo Done! Your program is in: %~dp0dist\MTG Card Scanner.exe
pause
exit /b 0
:error
echo.
echo Build failed - see the messages above.
pause
exit /b 1
