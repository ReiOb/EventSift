@echo off
setlocal EnableExtensions
chcp 65001 >nul

cd /d "%~dp0"
if errorlevel 1 goto :err_cd

echo "%CD%" | findstr /i "\.zip\\ \\Temp\\Temp[0-9]" >nul
if not errorlevel 1 goto :err_zip

set "VENV_PY=%CD%\.venv\Scripts\python.exe"
if not exist "%VENV_PY%" goto :find_python

"%VENV_PY%" -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1
if not errorlevel 1 goto :check_deps

echo Esosa .venv mape nav deriga sim datoram - izveidosu no jauna...
rmdir /s /q "%CD%\.venv"

:find_python
set "PY_EXE="
set "PY_ARGS="

py -3 -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1
if not errorlevel 1 (
    set "PY_EXE=py"
    set "PY_ARGS=-3"
    goto :create_venv
)

python -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1
if not errorlevel 1 (
    set "PY_EXE=python"
    goto :create_venv
)

for /d %%D in ("%LOCALAPPDATA%\Programs\Python\Python3*" "C:\Python3*" "%ProgramFiles%\Python3*") do call :try_python "%%~fD\python.exe"
if defined PY_EXE goto :create_venv

echo KLUDA: Python 3.10+ nav atrasts saja datora.
echo Instale Python 3.10+ no https://www.python.org/downloads/ un atzime "Add python.exe to PATH".
pause
exit /b 1

:try_python
if defined PY_EXE exit /b 0
if not exist "%~1" exit /b 0
"%~1" -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1
if not errorlevel 1 set "PY_EXE=%~1"
exit /b 0

:create_venv
echo [1/2] Veidoju virtualo vidi .venv ar %PY_EXE% %PY_ARGS% ...
"%PY_EXE%" %PY_ARGS% -m venv "%CD%\.venv"
if errorlevel 1 (
    echo KLUDA: neizdevas izveidot .venv.
    pause
    exit /b 1
)

:check_deps
"%VENV_PY%" -c "import PySide6, cv2, pandas, sklearn, yaml, matplotlib, PIL, pillow_heif" >nul 2>&1
if not errorlevel 1 goto :check_ffmpeg

echo [2/2] Instaleju / atjauninu bibliotekas (tas var aiznemt 1-3 minutes)...
"%VENV_PY%" -m pip install --upgrade pip
"%VENV_PY%" -m pip install -r "%CD%\requirements.txt"
if errorlevel 1 (
    echo KLUDA: bibliotekas neizdevas instalet. Parbaudi interneta savienojumu.
    pause
    exit /b 1
)

:check_ffmpeg
where ffprobe >nul 2>&1
if not errorlevel 1 goto :launch_gui
for /d %%F in ("%LOCALAPPDATA%\ffmpeg\ffmpeg-*" "C:\ffmpeg") do call :try_ffmpeg "%%~fF\bin"
where ffprobe >nul 2>&1
if errorlevel 1 (
    echo BRIDINAJUMS: ffprobe nav atrasts PATH. Foto rezims stradas, bet video analizei vajadzigs FFmpeg.
    echo Skati README.md vai noradi celu faila config.yaml - ffprobe_path.
)
goto :launch_gui

:try_ffmpeg
if exist "%~1\ffprobe.exe" set "PATH=%PATH%;%~1"
exit /b 0

:launch_gui
if "%VIDEO_SORTER_DRY_LAUNCH%"=="1" (
    echo LAUNCH_CHECK_OK: "%VENV_PY%"
    exit /b 0
)
echo Palaizu Video-sorteris GUI...
"%VENV_PY%" -m video_sorter.gui
if errorlevel 1 (
    echo.
    echo Programma beidzas ar kludu. Nokopee augstak redzamo tekstu un atsuti izstradatajam.
    pause
    exit /b 1
)
exit /b 0

:err_cd
echo KLUDA: nevaru atvert programmas mapi: "%~dp0"
echo Ja palaidi tiesi no ZIP arhiva, vispirms izpako visu mapi un palaid no izpakotas mapes.
pause
exit /b 1

:err_zip
echo BRIDINAJUMS: izskatas, ka fails tiek palaists tiesi no ZIP arhiva.
echo Vispirms izpako visu ZIP arhivu uz parastu mapi (piem., C:\video-sorter) un palaid run_gui.bat no turienes.
pause
exit /b 1
