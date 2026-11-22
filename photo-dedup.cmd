@echo off
rem Runs photo-dedup.ps1 from Command Prompt or a double-click, where .ps1 files
rem open in Notepad instead of running. Uses PowerShell 7 if present.
where pwsh >nul 2>nul && (set "PS=pwsh") || (set "PS=powershell")
%PS% -NoProfile -ExecutionPolicy Bypass -File "%~dp0photo-dedup.ps1" %*
