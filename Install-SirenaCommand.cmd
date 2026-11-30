@echo off
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0Install-SirenaCommand.ps1" %*
exit /b %errorlevel%
