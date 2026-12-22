@echo off
setlocal
chcp 65001 >nul

rem ============================================================
rem OpenSandbox 本机实验一键启动脚本
rem 作用：调用本机已有的 Python 虚拟环境和启动器，自动完成
rem       OpenSandbox Server 的启动、实验执行和实验结束后的清理。
rem 用法：双击本文件，按提示输入 1、2 或 3 后回车；
rem       1 只运行 quickstart.py 快速入门示例；
rem       2 只运行 isolation.py 双沙箱文件隔离实验；
rem       3 依次运行两个实验，直接回车也默认选择 3。
rem 依赖：Docker Desktop 已启动并处于 Linux 引擎状态；
rem       本机用户目录下的 work 文件夹中有虚拟环境、local.toml
rem       和 launch_osb.py。local.toml 含本机 API Key，请勿外传。
rem ============================================================
rem 脚本开头三行说明：
rem   @echo off    关闭命令回显，不把源码逐行打印到窗口；
rem   setlocal     开启局部变量作用域，不改动外部窗口的环境；
rem   chcp 65001   把代码页切换为 UTF-8，保证中文正常显示。
rem ============================================================

rem LAB 指向存放虚拟环境和服务配置的 work 目录。
rem 该目录包含 venv 虚拟环境、local.toml 服务配置和 launch_osb.py 启动器。
rem 用双引号包住赋值内容，避免路径中包含空格时被 cmd 截断。
set "LAB=%USERPROFILE%\Documents\Codex\2026-12-21\new-chat\work"

rem 检查虚拟环境中的 python.exe 是否存在。
rem 如果不存在，说明 work 目录被移动、删除或当前电脑没有准备环境，
rem 此时给出明确错误提示，而不是让后面的命令报一堆难懂的错。
if not exist "%LAB%\venv\Scripts\python.exe" (
  echo Cannot find the Python environment in "%LAB%".
  rem pause 让双击打开的窗口停住，便于看清报错；按任意键后关闭。
  pause
  rem exit /b 1 只退出当前批处理并返回非零退出码 1，表示运行失败。
  exit /b 1
)

rem 正式启动实验：使用 work 虚拟环境里的 Python，而不是系统 PATH 里的 Python。
rem   -X utf8   强制 Python 使用 UTF-8 编码，避免中文输出乱码；
rem   -u        关闭输出缓冲，实验日志可以实时显示在窗口中；
rem   launch_osb.py 是本机启动器：检查 Docker、启动 OpenSandbox Server、
rem               读取 local.toml 并注入服务地址和 API Key、
rem               按用户选择执行实验脚本，最后自动关闭 Server；
rem   最后的参数是当前批处理所在目录，作为实验脚本所在的项目目录传给启动器。
"%LAB%\venv\Scripts\python.exe" -X utf8 -u "%LAB%\launch_osb.py" "%~dp0."

rem 先保存上一条 Python 命令的退出码。退出码 0 表示两个实验均通过，
rem 非 0 表示启动失败、实验失败或用户中断。提前保存是因为后面的 pause
rem 可能改变 ERRORLEVEL，必须在 pause 之前把真正的结果存下来。
set "RESULT=%ERRORLEVEL%"

rem 暂停并显示“按任意键继续”，防止双击运行时窗口一闪而过，
rem 方便现场演示时查看 PASS、失败原因或实验结果。
pause

rem 把保存的退出码返回给调用者；0 表示成功，非 0 表示失败。
rem 使用 exit /b 而不是 exit，只结束当前批处理窗口，不影响其他程序。
exit /b %RESULT%