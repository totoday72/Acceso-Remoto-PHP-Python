@echo off
chcp 65001 >nul
cd /d "%~dp0"
if not exist entorno\Scripts\pythonw.exe (
    echo El agente todavia no esta instalado en esta carpeta. Abre instalar.bat primero.
    pause
    exit /b 1
)
set "CARPETA_AGENTE=%~dp0"
powershell -NoProfile -Command "Start-Process -Verb RunAs -FilePath ($env:CARPETA_AGENTE + 'entorno\Scripts\pythonw.exe') -ArgumentList ([char]34 + $env:CARPETA_AGENTE + 'agente.py' + [char]34 + ' reemplazar')"
if errorlevel 1 pause
