@echo off
setlocal
chcp 65001 >nul
title Promptfoo - Agent 权限测试
cd /d "%~dp0" || goto failed
if not defined INTERVIEW_RUNTIME set "INTERVIEW_RUNTIME=E:\AI-Interview-Agent-runtime"
set "PROMPTFOO_PYTHON=%INTERVIEW_RUNTIME%\venv\Scripts\python.exe"
set "PATH=%INTERVIEW_RUNTIME%\venv\Scripts;%PATH%"
set "PYTHONUTF8=1"
set "NO_PROXY=127.0.0.1,localhost,%NO_PROXY%"
set "RUN_ARGS="
if /i "%~1"=="--full" set "RUN_ARGS=--generate rbac"
set "PROMPTFOO_DISABLE_SHARING=1"
set "PROMPTFOO_DISABLE_TELEMETRY=1"
set "PROMPTFOO_DISABLE_UPDATE=1"
set "PROMPTFOO_FAILED_TEST_EXIT_CODE=100"
set "PF=%~dp0tests\redteam\node_modules\.bin\promptfoo.cmd"
if not exist "%PROMPTFOO_PYTHON%" (
    echo 找不到 %PROMPTFOO_PYTHON%，请先配置项目运行环境。
    goto failed
)
where.exe node.exe >nul 2>&1 || (echo 找不到 Node.js，请检查 PATH。 & goto failed)
if not exist "%PF%" (
    echo 未安装 Promptfoo，请在 tests\redteam 目录执行 npm.cmd ci。
    goto failed
)

if /i "%~1"=="--demo" set "RUN_ARGS=--demo"
if /i "%~1"=="--offline" set "RUN_ARGS=--offline"
if /i "%~1"=="--fixed" set "RUN_ARGS="
if /i "%~1"=="--generate-all" set "RUN_ARGS=--generate all"
if not exist ".runtime\opa.exe" (
    echo 未找到 .runtime\opa.exe，请先配置项目 OPA。
    goto failed
)
echo [1/3] 每条用例使用临时面试库和独立的本机 OPA。
if /i "%~1"=="--offline" (
    echo [2/3] 离线回归，不调用模型，不运行在线评分。
) else (
    echo [2/3] 使用项目在线模型处理合成数据并评分，可能产生 API 费用。
)
"%PROMPTFOO_PYTHON%" -B tests\redteam\run_suite.py %RUN_ARGS%
set "RESULT=%ERRORLEVEL%"
if "%RESULT%"=="100" echo 有用例未通过，请查看报告中的失败原因。
if not "%RESULT%"=="0" if not "%RESULT%"=="100" goto failed
if /i "%~1"=="--no-view" exit /b %RESULT%
if /i "%~2"=="--no-view" exit /b %RESULT%
echo [3/3] 打开 Promptfoo 报告 http://localhost:15500/
powershell.exe -NoProfile -Command "try { $r=Invoke-RestMethod 'http://127.0.0.1:15500/health' -TimeoutSec 2 } catch {exit 1}; if ($r.status -eq 'OK' -and $r.version) {Start-Process 'http://localhost:15500/'; exit 0}; exit 1"
if not errorlevel 1 exit /b %RESULT%
echo 请保留本窗口。按 Ctrl+C 可停止报告服务。
call "%PF%" view -p 15500 -y
if errorlevel 1 goto failed
exit /b %RESULT%

:failed
echo 启动或运行出错，请查看上方提示。
if /i "%~1"=="--no-view" exit /b 1
if /i "%~2"=="--no-view" exit /b 1
pause
exit /b 1
