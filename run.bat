@echo off
rem Sub Rosa - sunucuyu baslatir ve arayuzu tarayicida acar.
setlocal
cd /d "%~dp0"

if not defined SUBROSA_PORT set "SUBROSA_PORT=8600"
set "URL=http://127.0.0.1:%SUBROSA_PORT%"

if not exist "venv\Scripts\uvicorn.exe" (
  echo.
  echo   Kurulum bulunamadi. Once setup.bat dosyasini calistirin.
  echo.
  pause
  exit /b 1
)

rem Sunucu ayaga kalkinca tarayiciyi ac. Chrome varsa onu, yoksa varsayilani kullan.
start "" /b cmd /c "for /l %%i in (1,1,60) do (curl -s -o nul %URL%/api/rules && (start chrome %URL% 2>nul || start "" %URL%) && exit) & timeout /t 1 /nobreak >nul"

echo.
echo   Sub Rosa  %URL%
echo   Durdurmak icin bu pencerede Ctrl+C
echo.

venv\Scripts\uvicorn.exe server:app --host 127.0.0.1 --port %SUBROSA_PORT%
