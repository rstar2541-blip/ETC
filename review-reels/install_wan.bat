@echo off
rem Korean text is kept as base64 so this file stays plain ASCII (cmd.exe can break on UTF-8 batch files).
chcp 65001 >nul
cd /d "%~dp0"
call :say "7KSA67mE7ZWY64qUIOykkeyeheuLiOuLpOKApiAo7LKY7J2M7JeQ64qUIDF+Muu2hCDqsbjrpr3ri4jri6Qp"
if not exist .venv\Scripts\python.exe (py -3 -m venv .venv 2>nul || python -m venv .venv)
if not exist .venv\Scripts\python.exe goto nopython
.venv\Scripts\python -m pip install -q --disable-pip-version-check -r requirements.txt
.venv\Scripts\python -m reels.wan_setup %*
pause
exit /b

:nopython
call :say "WyFdIFB5dGhvbiDsnbQg7JeG7Iq164uI64ukLiDslYTrnpgg7KSE7J2EIOuzteyCrO2VtCDsi6TtlontlZwg65KkLCDsnbQg7YyM7J287J2EIOuLpOyLnCDrjZTruJTtgbTrpq3tlZjshLjsmpQu"
echo     winget install Python.Python.3.12
pause
exit /b 1

:say
powershell -NoProfile -Command "[Console]::OutputEncoding=[Text.Encoding]::UTF8; [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('%~1'))"
exit /b
