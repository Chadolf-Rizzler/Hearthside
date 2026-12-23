@echo off
rem Starts Hearthside and the services it uses. Installs nothing: that is setup\install.bat.
rem   hearthside.bat [check|stop|status|diagnose|update [--check] [--yes]]
setlocal
chcp 65001 >nul
set "PYTHONUTF8=1"
cd /d "%~dp0"
rem where uv's installer puts uv, maybe not on PATH yet
set "PATH=%USERPROFILE%\.local\bin;%PATH%"
set "action=%~1"
set "args=%*"
if "%action%"=="" set "action=start" & set "args=start"
for %%a in (check start stop status diagnose update) do if /i "%action%"=="%%a" goto known
echo usage: hearthside.bat [check^|stop^|status^|diagnose^|update [--check] [--yes]] 1>&2
exit /b 2
:known
where uv >nul 2>nul || goto missing
if not exist ".venv\" goto missing
rem --no-sync: a plain `uv run` would resync and drop the voice/push extras the installer added.
rem One line: cmd reads the file again after each, and update may have rewritten it.
uv run --no-sync python -m setup.launch %args% & goto end
:missing
powershell -NoProfile -ExecutionPolicy Bypass -File setup\say.ps1 not_installed "setup\install.bat" "hearthside.bat"
cmd /c exit 1
:end
set "code=%errorlevel%"
rem Opened by a double-click: keep the window until it is read.
echo %cmdcmdline% | findstr /i /c:"%~nx0" >nul && pause
exit /b %code%
