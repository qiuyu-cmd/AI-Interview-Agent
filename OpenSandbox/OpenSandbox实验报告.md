# OpenSandbox 实验报告

三个目标均已完成。普通 Python 程序直接调用 OpenSandbox SDK，在本机 Docker 中创建了三个临时沙箱。整个过程没有加载大模型或 Agent 框架，说明创建环境、执行命令和操作文件可以独立于智能体的决策逻辑运行。

## 实验环境与流程

- Windows，Docker Desktop 的 Linux 引擎 29.3.1，Python 3.12.7。
- OpenSandbox Server 和 Python SDK 均为 1.3.1，执行组件为 opensandbox/execd:release-1.3.0，沙箱系统为 Alpine Linux 3.25.1。
- SDK 向 Server 请求创建环境，Server 调用 Docker 启动容器。SDK 获取执行地址后，通过沙箱内的 execd 运行命令和读写文件，最后请求 Server 销毁实例。前后两次管理操作属于控制面，实际执行属于数据面。

## 1　运行官方快速入门示例

[quickstart.py](quickstart.py) 依据官方 README 的 Quick Start 示例整理，增加了结果校验和实例编号输出。执行 echo 得到 Hello OpenSandbox!，随后写入并读回 /tmp/hello.sh，运行脚本得到 Hello OpenSandbox 和 2 + 2 = 4，退出码为 0。

## 2　用 SDK 创建环境并执行命令

[isolation.py](isolation.py) 用 Sandbox.create 创建两个不同实例，均使用 alpine 镜像，未给测试路径挂载共享存储。两次执行 `uname -s && cat /etc/alpine-release` 均得到 Linux 和 3.25.1，退出码为 0。

| 实例 | Sandbox ID |
|---|---|
| 示例 | 5181688e-e9dc-4e7b-ae35-ae48af8707e8 |
| A | 408064f4-8c9f-4017-8ca8-84d477090c22 |
| B | 809b2b7a-f2ab-480d-9cc0-febde5235b7e |

## 3　验证文件隔离

固定路径为 `/tmp/osb-isolation.txt`。先确认文件不存在，再用 SDK 写入，使用 cat 和 SDK 读回核对。两边使用完全相同的路径，排除了文件名不同造成的干扰。

| 操作后 | A 实测 | B 实测 |
|---|---|---|
| 两个实例均已启动 | 不存在 | 不存在 |
| 仅 A 写入 AAA | AAA | 不存在 |
| B 写入 BBB | AAA | BBB |
| A 改为 CCC | CCC | BBB |
| A 删除文件 | 不存在 | BBB |
| 销毁 A | 已销毁 | BBB |

同一镜像提供相同的初始文件，Docker 给每个容器独立的可写层。实验中，A 的写入、覆盖、删除和销毁都没有改变 B 的文件。该结论限于本次配置和测试路径。若两个实例挂载同一数据卷，结果可能不同。此实验未验证网络、进程或权限隔离。

三个实例的删除请求均返回 HTTP 204。完整命令输出及服务端记录见 [results.txt](results.txt)。

## 在本机复现

保留原工作目录，启动 Docker Desktop。打开两个 PowerShell 窗口，都在本报告所在的 outputs 文件夹执行。配置和虚拟环境在同级 work 目录，配置含本机访问密钥，请勿随报告分享。

窗口一启动服务，等待出现 Application startup complete。

```powershell
Set-Location ..
$env:PYTHONUTF8 = '1'
.\work\venv\Scripts\opensandbox-server.exe --config work/local.toml
```

窗口二运行示例与隔离实验。重跑会创建新的实例编号。

```powershell
$env:PYTHONUTF8 = '1'
$env:OPEN_SANDBOX_DOMAIN = '127.0.0.1:18481'
$env:OPEN_SANDBOX_API_KEY = ([regex]::Match((Get-Content ..\work\local.toml -Raw),'(?m)^api_key = "([^"]+)"')).Groups[1].Value
$env:NO_PROXY = 'localhost,127.0.0.1'
..\work\venv\Scripts\python.exe quickstart.py
..\work\venv\Scripts\python.exe isolation.py
```

确认两次输出末尾均有 PASS 后，在窗口一按 Ctrl+C 停止服务。若只拿到压缩包，请按官方快速入门准备 Docker、SDK 和服务端，设置对应的 OPEN_SANDBOX_DOMAIN 和 OPEN_SANDBOX_API_KEY 后运行两个 Python 文件。

## 参考资料

[官方快速入门](https://github.com/opensandbox-group/OpenSandbox#quick-start) · [OpenSandbox 架构](https://github.com/opensandbox-group/OpenSandbox/blob/main/docs/architecture/index.md) · [Docker 文件存储](https://docs.docker.com/engine/storage/)
