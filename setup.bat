@echo off
rem Sub Rosa - Windows kurulumu. Yonetici yetkisi gerekmez.
setlocal enabledelayedexpansion
cd /d "%~dp0"

echo.
echo   Sub Rosa - kurulum
echo   ==================
echo.

rem --- Python bul -------------------------------------------------------
set "PY="
where py >nul 2>&1 && set "PY=py -3"
if not defined PY (
  where python >nul 2>&1 && set "PY=python"
)
if not defined PY (
  echo   [HATA] Python bulunamadi.
  echo.
  echo   https://www.python.org/downloads/ adresinden Python 3.9 veya uzerini kurun.
  echo   Kurulum sirasinda "Add python.exe to PATH" secenegini isaretlemeyi unutmayin.
  echo.
  pause
  exit /b 1
)

for /f "tokens=2" %%v in ('%PY% --version 2^>^&1') do set "PYVER=%%v"
echo   [1/4] Python %PYVER% bulundu

rem --- Surum kontrolu (3.9+) --------------------------------------------
%PY% -c "import sys; sys.exit(0 if sys.version_info[:2] >= (3,9) else 1)"
if errorlevel 1 (
  echo   [HATA] Python 3.9 veya uzeri gerekiyor. Bulunan surum: %PYVER%
  pause
  exit /b 1
)

rem --- Sanal ortam ------------------------------------------------------
if not exist "venv\Scripts\python.exe" (
  %PY% -m venv venv
  if errorlevel 1 (
    echo   [HATA] Sanal ortam olusturulamadi.
    pause
    exit /b 1
  )
)
echo   [2/4] Sanal ortam hazir

rem --- Bagimliliklar ----------------------------------------------------
echo   [3/4] Bagimliliklar kuruluyor, bu birkac dakika surebilir...
venv\Scripts\python.exe -m pip install --upgrade pip --quiet
venv\Scripts\python.exe -m pip install -r requirements.txt --quiet
if errorlevel 1 (
  echo   [HATA] Bagimliliklar kurulamadi.
  pause
  exit /b 1
)

rem --- Dil modeli -------------------------------------------------------
venv\Scripts\python.exe -c "import en_core_web_sm" >nul 2>&1
if errorlevel 1 (
  echo         Dil modeli indiriliyor (yaklasik 12 MB)...
  venv\Scripts\python.exe -m spacy download en_core_web_sm --quiet
  if errorlevel 1 (
    echo   [HATA] Dil modeli indirilemedi. Internet baglantinizi kontrol edin.
    pause
    exit /b 1
  )
)

rem --- Dogrulama --------------------------------------------------------
echo   [4/4] Kurulum dogrulaniyor...
venv\Scripts\python.exe -c "from masking.engine import mask_with_stats; from masking import store; t='Sunucu 10.10.10.10 yanit vermiyor, mail admin@sirket.com'; m,s=mask_with_stats(t); assert '10.10.10.10' not in m; assert store.unmask_text(m)==t; print('        maskeleme ve geri donusum calisiyor')"
if errorlevel 1 (
  echo   [HATA] Dogrulama basarisiz.
  pause
  exit /b 1
)

echo.
echo   Kurulum tamamlandi.
echo.
echo   Baslatmak icin      : run.bat dosyasina cift tiklayin
echo   Masaustu kisayolu   : install-shortcut.bat
echo.
pause
