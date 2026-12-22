@echo off
rem Hearthside installer for Windows. Safe to run again. Options are passed on:
rem   setup\install.bat [--check] [--cpu] [--only core,voice,tts,push,embeddings,documents] [--yes]
rem       [--whisper small|medium|large-v3-turbo] [--tts-engine fish-speech|gpt-sovits]
rem A .bat, not a .ps1: a double-click works without changing PowerShell's execution policy.
setlocal
chcp 65001 >nul
set "PYTHONUTF8=1"
cd /d "%~dp0.."
set "CHECK="
for %%a in (%*) do if "%%~a"=="--check" set "CHECK=1"
rem where uv's installer puts uv, maybe not on PATH yet
set "PATH=%USERPROFILE%\.local\bin;%PATH%"
set "SAY=powershell -NoProfile -ExecutionPolicy Bypass -File setup\say.ps1"
set "GET_UV=winget install -e --id astral-sh.uv"
where uv >nul 2>nul && goto have_uv
%SAY% uv_missing "%GET_UV%" "setup\install.bat"
if defined CHECK goto failed
%SAY% uv_ask
set "answer=y"
set /p "answer=(https://astral.sh/uv/install.ps1) [Y/n] "
if /i "%answer:~0,1%"=="n" goto failed
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
where uv >nul 2>nul && goto have_uv
%SAY% uv_missing "%GET_UV%" "setup\install.bat"
goto failed
:have_uv
if defined CHECK goto run
uv python find ">=3.12" >nul 2>nul && goto sync
uv python install 3.12 && goto sync
%SAY% python_none "uv python install 3.12" "setup\install.bat"
goto failed
:sync
rem --inexact: never removes what an earlier, fuller install added.
uv sync --inexact && goto run
%SAY% sync_failed "uv sync --inexact" "setup\install.bat"
goto failed
:run
uv run --inexact python -m setup.install %*
goto end
:failed
cmd /c exit 1
:end
set "code=%errorlevel%"
rem Opened by a double-click: keep the window until it is read.
echo %cmdcmdline% | findstr /i /c:"%~nx0" >nul && pause
exit /b %code%
