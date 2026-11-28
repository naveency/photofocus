@echo off
rem The photofocus command line, e.g.  photofocus auto "D:\Photos\birthday"
rem Run  node app\setup.js  once first.
if not exist "%~dp0.venv\Scripts\python.exe" (
  echo photofocus is not set up yet. Run this once:
  echo     node "%~dp0app\setup.js"
  exit /b 1
)
"%~dp0.venv\Scripts\python.exe" -m photofocus %*
