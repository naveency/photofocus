@echo off
rem Starts the Photo Focus desktop app. Run  node app\setup.js  once first.
if not exist "%~dp0app\node_modules\electron\dist\electron.exe" (
  echo The app is not set up yet. Run this once:
  echo     node "%~dp0app\setup.js"
  pause
  exit /b 1
)
start "" "%~dp0app\node_modules\electron\dist\electron.exe" "%~dp0app" %*
