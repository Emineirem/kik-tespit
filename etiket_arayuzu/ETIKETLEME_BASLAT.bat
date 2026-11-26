@echo off
chcp 65001 >nul
title KIK Etiketleme (bu pencereyi kapatmayin)
cd /d "%~dp0"
set "VERI=%USERPROFILE%\Desktop\KIK_Etiketleme\tetkikler"
set "CIKTI=%USERPROFILE%\Desktop\KIK_Etiketleme\etiketler"
set "PY=python"
where python >nul 2>nul || set "PY=py"
%PY% -c "import fastapi, uvicorn, pydicom, PIL, pylibjpeg" >nul 2>nul || (
  echo Gerekli paketler kuruluyor, ilk seferde 1-2 dakika surebilir...
  %PY% -m pip install -q -r requirements.txt
)
echo.
echo Etiketleme arayuzu aciliyor. Hasta klasorlerini tarayicidaki pencereye surukleyin.
echo Tetkikler: %VERI%
echo Etiketler: %CIKTI%
echo Kapatmak icin bu pencereyi kapatin.
echo.
%PY% etiketle.py --klasor "%VERI%" --cikti "%CIKTI%"
if errorlevel 1 pause
