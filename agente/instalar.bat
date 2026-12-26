@echo off
chcp 65001 >nul
cd /d "%~dp0"
where py >nul 2>nul
if errorlevel 1 (
    echo Falta Python. Instalalo desde https://www.python.org/downloads/windows/ y vuelve a abrir este archivo.
    pause
    exit /b 1
)
echo Preparando el agente. La primera vez tarda unos minutos...
if not exist entorno\Scripts\python.exe py -3 -m venv entorno
if errorlevel 1 goto error
entorno\Scripts\python.exe -m pip install --disable-pip-version-check -q -r requirements.txt
if errorlevel 1 goto error
entorno\Scripts\python.exe agente.py configurar
if errorlevel 1 goto error
start "" entorno\Scripts\pythonw.exe agente.py reemplazar
echo.
echo El agente se esta abriendo: busca el icono verde junto al reloj.
echo La proxima vez usa abrir-agente.bat, que no pregunta nada.
pause
exit /b 0
:error
echo.
echo Algo fallo. Copia el mensaje de arriba para revisarlo.
pause
exit /b 1
