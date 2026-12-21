@echo off
rem Hearthside installer for Windows. Safe to run again. Options are passed on:
rem   setup\install.bat [--check] [--cpu] [--only core,voice,tts,push] [--yes]
rem       [--whisper small|medium|large-v3-turbo] [--tts-engine fish-speech|gpt-sovits]
rem A .bat, not a .ps1: a double-click works without changing PowerShell's execution policy.
setlocal
chcp 65001 >nul
set "PYTHONUTF8=1"
cd /d "%~dp0.."
set "CHECK="
for %%a in (%*) do if "%%~a"=="--check" set "CHECK=1"
where uv >nul 2>nul && goto have_uv
if defined CHECK goto no_uv
echo Hearthside needs uv (https://docs.astral.sh/uv/) to manage its Python environments.
set "answer=y"
set /p "answer=Install it now with its official installer (https://astral.sh/uv/install.ps1)? [Y/n] "
if /i "%answer:~0,1%"=="n" goto refused
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
set "PATH=%USERPROFILE%\.local\bin;%PATH%"
:have_uv
if defined CHECK goto run
rem --inexact: never removes what an earlier, fuller install added.
uv sync --inexact || goto end
:run
uv run --inexact python -m setup.install %*
goto end
:no_uv
echo -- uv is not installed (https://docs.astral.sh/uv/)
cmd /c exit 1
goto end
:refused
echo Install uv, then run setup\install.bat again.
cmd /c exit 1
:end
set "code=%errorlevel%"
rem Opened by a double-click: keep the window until it is read.
echo %cmdcmdline% | findstr /i /c:"%~nx0" >nul && pause
exit /b %code%
