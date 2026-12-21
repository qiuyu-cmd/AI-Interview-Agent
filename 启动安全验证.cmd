@echo off
setlocal
cd /d "%~dp0"
if not defined INTERVIEW_RUNTIME set "INTERVIEW_RUNTIME=E:\AI-Interview-Agent-runtime"
echo Interview Security Lab  http://127.0.0.1:8770/
echo Press Ctrl+C to stop the lab.
"%INTERVIEW_RUNTIME%\venv\Scripts\python.exe" -B -m scripts.security_lab --open
if errorlevel 1 pause
