@echo off
setlocal
cd /d "%~dp0"
if not defined INTERVIEW_SANDBOX_HOME set "INTERVIEW_SANDBOX_HOME=%USERPROFILE%\Documents\Codex\2026-12-21\new-chat\work"
set "PYTHON=%INTERVIEW_SANDBOX_HOME%\venv\Scripts\python.exe"
if not exist "%PYTHON%" (
    echo OpenSandbox Python not found. Set INTERVIEW_SANDBOX_HOME and retry.
    set "RESULT=1"
    goto done
)
"%PYTHON%" -X utf8 -B -u -m sandbox
set "RESULT=%ERRORLEVEL%"
:done
if /i not "%~1"=="--no-pause" pause
exit /b %RESULT%
