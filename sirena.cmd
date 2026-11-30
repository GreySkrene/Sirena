@echo off
rem This wrapper is intentionally location-independent so it can be found through PATH.
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0Manage-Sirena.ps1" %*
exit /b %errorlevel%
