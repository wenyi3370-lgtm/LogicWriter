@echo off
powershell.exe -NoProfile -File "%~dp0Start-LogicWriter.ps1"
if errorlevel 1 pause
