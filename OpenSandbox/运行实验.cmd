@echo off
setlocal
chcp 65001 >nul
set "LAB=%USERPROFILE%\Documents\Codex\2026-12-21\new-chat\work"
if not exist "%LAB%\venv\Scripts\python.exe" (
  echo Cannot find the Python environment in "%LAB%".
  pause
  exit /b 1
)
"%LAB%\venv\Scripts\python.exe" -X utf8 -u "%LAB%\launch_osb.py" "%~dp0."
set "RESULT=%ERRORLEVEL%"
pause
exit /b %RESULT%