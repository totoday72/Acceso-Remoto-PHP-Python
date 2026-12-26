@echo off
chcp 65001 >nul
cd /d "%~dp0"
if not exist entorno\Scripts\pythonw.exe (
    echo El agente todavia no esta instalado en esta carpeta. Abre instalar.bat primero.
    pause
    exit /b 1
)
start "" entorno\Scripts\pythonw.exe agente.py reemplazar
