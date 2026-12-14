@echo off
chcp 65001 >nul
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo [1/2] Veidoju virtualo vidi .venv ...
    python -m venv .venv
    if errorlevel 1 (
        echo KLUDA: Python nav atrasts PATH. Instale Python 3.10+ ar "Add python.exe to PATH".
        pause
        exit /b 1
    )
    echo [2/2] Instaleju bibliotekas ...
    .venv\Scripts\python.exe -m pip install -r requirements.txt
)

.venv\Scripts\python.exe -m video_sorter.gui
if errorlevel 1 pause
