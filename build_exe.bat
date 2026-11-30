@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo === Сборка EasyShot.exe ===
where py >nul 2>nul
if errorlevel 1 (
  echo Python не найден. Устанавливаю Python 3.11 через winget...
  winget install -e --id Python.Python.3.11 --accept-source-agreements --accept-package-agreements
  echo Закройте это окно и запустите build_exe.bat ещё раз.
  pause
  exit /b
)
py -3 -m venv .venv
call .venv\Scripts\activate.bat
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
pyinstaller --noconfirm --onefile --windowed --name EasyShot easyshot.py
if exist dist\EasyShot.exe (
  copy /y dist\EasyShot.exe EasyShot.exe >nul
  echo.
  echo Готово: %~dp0EasyShot.exe
) else (
  echo Ошибка сборки, смотрите сообщения выше.
)
pause
