@echo off
chcp 65001 >nul
cd /d "%~dp0"
if not exist entorno\Scripts\python.exe (
    echo Abre instalar.bat primero.
    pause
    exit /b 1
)
entorno\Scripts\python.exe servicio.py instalar
pause
