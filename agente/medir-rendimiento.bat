@echo off
chcp 65001 >nul
cd /d "%~dp0"
entorno\Scripts\python.exe medir.py
pause
