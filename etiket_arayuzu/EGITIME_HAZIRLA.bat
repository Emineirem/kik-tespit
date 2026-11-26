@echo off
chcp 65001 >nul
title KIK etiketleri egitim icin hazirla
cd /d "%~dp0"
set "VERI=%USERPROFILE%\Desktop\KIK_Etiketleme\tetkikler"
set "CIKTI=%USERPROFILE%\Desktop\KIK_Etiketleme\etiketler"
set "NPZ=%USERPROFILE%\Desktop\KIK_Etiketleme\egitim_npz"
set "PY=python"
where python >/dev/null 2>/dev/null || set "PY=py"
echo Yalnizca hocanin ONAYLADIGI tetkikler egitim dosyasina cevrilir.
echo Sonuc: %NPZ%   (hasta verisidir: Drive / Colab / WhatsApp YUKLEMEYIN)
echo.
%PY% ..\src\etiket_donustur.py --klasor "%VERI%" --etiketler "%CIKTI%" --cikti "%NPZ%"
echo.
echo Ayrinti: %NPZ%\donusum_raporu.txt
pause
