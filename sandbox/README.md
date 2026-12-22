# HR 上传 PDF 的隔离解析

## 本机体验

在 Windows 上打开 Docker Desktop，等 Linux 引擎就绪。按平时的方式双击项目根目录的「启动面试.cmd」，切到 HR，进入候选人简历上传页面。可先试用[中文样例](../tests/sandbox/chinese.pdf)和[英文样例](../tests/sandbox/english.pdf)，两份都只含合成文本。

选择 PDF 后，后端会自动启动本机 OpenSandbox 服务，解析完成后返回可编辑的纯文本。核对内容后仍由 HR 点击保存。上传时不需要另开「启动沙箱验证.cmd」，同时运行会占用同一端口。没有 Docker 时仍可选用 TXT、DOCX 或粘贴文本。

## 实际执行路径

1. [后端中间件](../backend/api.py) 与 [HR 上传接口](../backend/recruiting.py) 继续检查原有权限、后缀和 5 MiB 上传上限。PDF 必须以 `%PDF-` 开头。原始文件名不会进入命令。
2. [沙箱入口](pdf.py) 在线程池中按需启动本机服务，单个后端进程最多同时处理两份 PDF。两个任务只共用控制服务，每份文件都由 [运行时](runtime.py) 新建独立容器。服务端口已被占用或本机没有专用镜像时拒绝请求。
3. 容器内只写入 `/tmp/resume.pdf`，权限为 0400，所有者为 nobody。解析命令固定，以 UID/GID 65534 和清空后的环境运行。没有挂载项目目录，也不传入模型密钥、数据库或 OpenSandbox 密钥。
4. [解析进程](pdf_image/parse.py) 检查 cgroup v2 的 CPU 和内存上限，预加载依赖，读入文件并关闭文件句柄。随后加载 seccomp 系统调用白名单，验证创建套接字和打开其他文件均被拒绝，再调用 pypdf。网络连接、读取新路径、启动子进程均不在允许范围。解析进程只能向标准输出写入结果。
5. 后端校验结束标记、Base64、UTF-8、长度和空字符。[任务管理器](lifecycle.py) 在正常、异常和超时路径销毁容器。最后一个并发请求离开后停止本次启动的控制服务。沙箱失败时不回退到后端直接解析。

| 项目 | 当前限制 |
| --- | --- |
| 容器资源 | 1 个 CPU 的配额、256 MiB 内存，解析进程虚拟地址空间上限 192 MiB |
| 文件传入与解析 | 合计 10 秒，启动服务、创建实例和销毁时间另计 |
| 文档 | 最多 20 页，最多 2 万字符，拒绝加密、无文字层或异常 PDF |
| 错误响应 | 权限不足 403，文件过大 413，类型不支持 415，文档异常 422，环境不可用或繁忙 503，任务超时 504 |

### 保护范围

网络限制只施加在处理不可信字节的解析进程上，它无法新建网络套接字，因此也不能通过 HTTP 访问云元数据。OpenSandbox 的控制进程和 execd 仍使用 bridge 网络。这里没有将整个容器断网。解析结果仍为不可信输入，沙箱不识别提示词注入，也不对保存后的简历文本加密。仅供本机演示，建议使用合成资料。

## 本机依赖及重新构建

本机使用 Docker Desktop、OpenSandbox 1.3.1、Python 3.12。后端 SDK 依赖在根目录的 `requirements.lock`，服务端依赖在 [requirements.txt](requirements.txt)。本机原有的 OpenSandbox 工作目录默认为 `%USERPROFILE%\Documents\Codex\2026-12-21\new-chat\work`，可用 `INTERVIEW_SANDBOX_HOME` 指向其他已有的服务目录。该目录需要以下文件。

- `venv\Scripts\python.exe` 已安装 opensandbox-server 和 SDK。
- `local.toml` 使用本机 127.0.0.1、非空 API 密钥、Docker bridge 配置。本机使用端口 18481 和 `opensandbox/execd:release-1.3.0`。配置和日志 `sandbox-verify.log` 留在项目外，不要提交。

当前电脑已构建解析镜像。更改解析脚本或依赖后，在项目根目录执行以下命令，构建上下文仅包含镜像目录。构建时需要下载依赖。

```powershell
docker build -t interview-pdf:1 sandbox/pdf_image
```

## 回归验证

在项目根目录的 PowerShell 中执行。测试使用临时数据库、本机 OPA、合成 PDF 和真实 Docker 容器，无需大模型。运行前关闭其他占用本地 OpenSandbox 端口的实验。

```powershell
$python = 'E:\AI-Interview-Agent-runtime\venv\Scripts\python.exe'
$env:INTERVIEW_PDF_LIVE = '1'
& $python -m pytest -q tests/test_interview.py tests/sandbox -k 'pdf or files or lifecycle'
Remove-Item Env:INTERVIEW_PDF_LIVE
```

[接口测试](../tests/test_interview.py) 覆盖候选人拒绝、环境异常、超时响应，以及并发上传中英文 PDF 和损坏文件。[协议测试](../tests/sandbox/test_pdf.py) 覆盖输入上限与返回内容校验。未开启 `INTERVIEW_PDF_LIVE` 时跳过真实容器集成测试。

项目根目录原有的 [启动沙箱验证.cmd](../启动沙箱验证.cmd) 仍用于独立生命周期验证。它在 Alpine 中测试正常命令、非零退出和超时，再按 ID 回查删除结果。该入口不解析 PDF。
