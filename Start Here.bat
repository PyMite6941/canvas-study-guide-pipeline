@echo off
title Canvas Study Helper - Setup
cd /d "%~dp0"
echo Setting up Canvas Study Helper. This can take a few minutes the first time.
echo.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0setup.ps1" %*
echo.
pause
