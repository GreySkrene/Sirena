@echo off
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0Test-Sirena.ps1" %*
exit /b %ERRORLEVEL%
