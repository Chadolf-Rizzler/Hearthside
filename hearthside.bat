@echo off
REM Hearthside's Windows entry point: start (default), stop, check. Delegates to hearthside.ps1 beside this file.
setlocal
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0hearthside.ps1" %*
exit /b %ERRORLEVEL%
