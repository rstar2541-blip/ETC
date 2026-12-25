@echo off
chcp 65001 >nul
cd /d "%~dp0"
where ffmpeg >nul 2>nul || (
  echo [!] ffmpeg 가 없습니다. 먼저 설치하세요:  winget install Gyan.FFmpeg
  pause
  exit /b 1
)
if not exist .venv (
  py -3 -m venv .venv 2>nul || python -m venv .venv
)
call .venv\Scripts\activate.bat
python -m pip install -q --upgrade pip
pip install -q -r requirements.txt
python app.py
pause
