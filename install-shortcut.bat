@echo off
rem Sub Rosa - masaustune kisayol ekler.
setlocal
cd /d "%~dp0"

if not exist "venv\Scripts\uvicorn.exe" (
  echo   Once setup.bat dosyasini calistirin.
  pause
  exit /b 1
)

set "TARGET=%~dp0run.bat"
set "ICON=%~dp0web\favicon.ico"

rem Simgeyi PNG'den uret (Pillow kuruluysa); yoksa kisayol varsayilan simgeyi kullanir.
if not exist "%ICON%" (
  venv\Scripts\python.exe -c "from PIL import Image; Image.open(r'web/favicon.png').save(r'web/favicon.ico', sizes=[(16,16),(32,32),(48,48),(256,256)])" >nul 2>&1
)

powershell -NoProfile -Command ^
  "$s=(New-Object -ComObject WScript.Shell).CreateShortcut([Environment]::GetFolderPath('Desktop')+'\Sub Rosa.lnk');" ^
  "$s.TargetPath='%TARGET%';" ^
  "$s.WorkingDirectory='%~dp0';" ^
  "$s.Description='Yerel veri maskeleme araci';" ^
  "if (Test-Path '%ICON%') { $s.IconLocation='%ICON%' };" ^
  "$s.Save()"

if errorlevel 1 (
  echo   [HATA] Kisayol olusturulamadi.
  pause
  exit /b 1
)

echo.
echo   Kisayol masaustune eklendi: Sub Rosa
echo   Cift tiklayarak baslatabilirsiniz.
echo.
pause
