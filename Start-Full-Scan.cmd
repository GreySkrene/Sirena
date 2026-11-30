@echo off
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0Start-Full-Scan.ps1" %*
if errorlevel 1 pause
