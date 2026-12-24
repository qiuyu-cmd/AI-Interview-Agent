# 回声面试 · Agent Security 实验项目

回声面试是一个在 Windows 本机运行的中文语音面试 Demo。HR 发布任务，候选人用语音或文字回答。LangGraph 编排面试流程，OPA 根据 Rego 策略决定每个 Agent 可调用的工具和可读取的评价字段。

**仅供本机演示。** 页面允许自由切换模拟身份，数据库没有加密。请使用虚构简历，不要对公网开放。选择“本地演练”无需大模型密钥。

开发者可从[权限模块接入指南](security/README.md)查看 PEP、PDP、POST-EXEC 的调用顺序与新增读写操作的步骤。完整面试流程见[项目架构](docs/architecture.md)，讲解示例见[工程实操方案](docs/permission-talk-plan.md)。

## 首次安装

已有可运行环境的用户可直接跳到[两分钟体验](#两分钟体验)。新电脑需要 Windows x64、PowerShell、[uv](https://docs.astral.sh/uv/)、[Node.js](https://nodejs.org/) 和 npm。语音播报需要 Windows 中文语音包。仅 PDF 简历解析需要 Docker Desktop（Linux 引擎）、本机 OpenSandbox 服务环境和专用镜像。详见 [PDF 沙箱运行说明](sandbox/README.md)。TXT、DOCX 和粘贴文本仍可直接使用。

1. 在项目根目录打开 PowerShell，准备运行目录。脚本默认使用 `E:\AI-Interview-Agent-runtime`。没有 E 盘时，可用以下命令为当前终端指定其他目录。

   ```powershell
   $env:INTERVIEW_RUNTIME = Join-Path $env:LOCALAPPDATA 'AI-Interview-Agent-runtime'
   ```

2. 从 [OPA 官方发布页](https://github.com/open-policy-agent/opa/releases) 下载 Windows x64 版 OPA v1（本项目验证版本为 1.23.0）。在项目根目录运行 `New-Item -ItemType Directory -Force .runtime`，将核对过的可执行文件放到 `.runtime\opa.exe`。安装脚本不下载 OPA。
3. 在同一个 PowerShell 窗口运行下列命令。安装脚本创建 Python 3.12 环境，下载 LiveKit Server 和 Vosk 中文模型，安装依赖并构建前端。首次安装需要联网。

   ```powershell
   powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\setup.ps1
   powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\start.ps1
   ```

4. 打开 [http://127.0.0.1:8765](http://127.0.0.1:8765)。用 `powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\stop.ps1` 停止服务。如果只在当前窗口设置了 `INTERVIEW_RUNTIME`，请在该窗口内启停服务。使用默认目录或已设置同名 Windows 用户环境变量时，可以双击根目录的启动和停止脚本。

## 项目结构

| 目录 | 内容 |
| --- | --- |
| [frontend](frontend) | React、TypeScript 面试页面与 HR 工作台 |
| [backend](backend)、[database](database) | FastAPI、模拟身份、任务与 SQLite 存储 |
| [agents](agents)、[graph](graph) | 面试规划、提问、评分、流程调度与报告生成 |
| [voice](voice) | LiveKit 语音会话、本地语音识别和播报 |
| [security](security)、[tools](tools) | OPA 策略、字段过滤、工具注册与执行授权 |
| [tests](tests)、[scripts](scripts) | 自动化测试、安装脚本和实验脚本 |

## 两分钟体验

1. 已启动服务时直接打开 [本机面试页](http://127.0.0.1:8765)。关闭浏览器不会停止后台服务，请按上面的说明停止服务。
2. 右上角「模拟身份」选 **招聘人员 · HR**。点 **候选人档案**，选小王或输入姓名点加号创建候选人。上传简历，核对文字后点 **保存新版本**。也可直接粘贴「负责优化数据库查询，熟悉 Python」。
3. 点 **创建面试**，选择简历版本、岗位、题量、风格、难度、时长和评分标准。第一次建议选 **本地演练** 和 **1 题**。点 **发布面试**，任务绑定当前设置及所选简历快照。
4. 在同一浏览器切换为分配到的候选人。点 **测试麦克风**，再点 **开始面试**。听完问题点击 **语音回答**，说「我负责优化数据库查询」，点 **回答完毕**，校对文字后提交。
5. 本地模式下，回答不含阿拉伯数字且没有跳过时会追问一次。第二次输入「我加了索引，耗时从 200 毫秒降到 80 毫秒」，提交后候选人只看到完成提示。
6. 切回 **招聘人员 · HR**，在 **面试任务** 点击 **查看报告**，展开逐题回顾。点击 **下载报告** 直接保存 `interview.json`，可重复下载。返回列表打开 **调用记录**，查看 `export_report` 的授权结果、操作人和报告版本。

简历支持带文字层的 PDF（最多 20 页）、DOCX 和 TXT，文件不超过 5 MB。扫描件请先转成文字。档案保存文件名和核对后的正文（最多 2 万字），不保存原始附件。更新只新增版本。选择最早开始时间后，候选人到点方可进入。首题生成后开始计时，离开或暂停不会停止计时。页面打开时到点自动结束，关闭页面后再次进入时结算，过期回答不会计分。

默认保留手动校对。勾选「自动接话与提交」后，先完整播报问题或追问，再自动开启麦克风，回答后连续静音约 1.5 秒即提交。点击「语音回答」可主动打断播报。戴耳机时也可另行勾选「允许语音打断」，外放时建议保持关闭以免回声打断追问。切回手动或暂停可停止收音。未完成的会话可以从「我的面试」继续。

### 体验完整六阶段

HR 新建任务时选择 **3～8 道主问题**（默认 5 题）。候选人先自我介绍，再依次回答经历、岗位能力和行为问题，最后可提一个问题或点「没有问题」，系统答复并致谢。开场和反问都不计分。1～2 题保留快速演练流程。

候选人界面显示当前阶段、剩余时间和已覆盖考点。HR 可在报告的「阶段回顾」查看耗时、覆盖情况和结束原因。详见[阶段规则](docs/architecture.md#六阶段面试)。

### 显示正在倾听却没有文字时

在候选人首页点「测试麦克风」，说话时确认音量条有变化。测试仅在本机浏览器运行，30 秒后自动停止。在答题区也可以随时从下拉框选择内置麦克风或耳机，选择会保存在本浏览器中。

- 麦克风条不动时，检查物理静音键和设备选择，避免选到虚拟音频设备。
- 麦克风条动，后端持续显示等待音频时，刷新后从「我的面试」继续。
- 两条都动时，用普通话说一句完整的话并点击「回答完毕」，查看最终转写。识别结果可手动校对。

## 模型和数据

- **在线模型**默认使用 [DeepSeek 官方接口](https://api-docs.deepseek.com/zh-cn/) 和 `deepseek-flash`。首次安装可将 `.env.example` 复制为本项目根目录的 `.env`，仅填写 `AGENT_SECURITY_DEMO_LLM_API_KEY`。如已存在 `.env`，直接修改密钥即可。系统环境变量优先，项目不再读取相邻项目的密钥。在线模式可能将授权的简历技能标签、岗位描述和面试文本发给 DeepSeek。
- `INTERVIEW_MODE=live` 时，有密钥默认在线，未填写则默认本地演练。HR 可在发布前选择面试引擎。保存配置后，双击「停止服务.cmd」再双击「启动面试.cmd」。[状态页](http://127.0.0.1:8765/api/status) 的 configured 只表示已读到密钥。
- 本地音频由 LiveKit 传输，WebRTC VAD 检测发声，Vosk 识别，Windows 系统中文语音播报。应用不保存面试录音。文本、简历、评分和调用日志保存在 `.runtime/interviews.sqlite`，工作流检查点在同目录的 `interviews.checkpoints.sqlite`。两者均未加密。请勿提交 `.runtime` 和 `.env`，建议使用虚构资料。
- 右上角可切换模拟身份。演示账号共用当前浏览器的实验空间，JWT 有效期 30 天，保存在 HttpOnly Cookie 中。旧浏览器记录归属本空间的小王。换浏览器或清除 Cookie 会进入新空间，旧数据仍保留在磁盘。切换身份无需口令，仅限本机演示，请勿开放公网。
- 详细设计与测试入口见 [工程架构和权限验证](docs/architecture.md)。

## 一次回答如何执行

```text
HR 发布任务 → 候选人开始面试 → FastAPI 签发房间 Token、请求 LiveKit 派发任务
浏览器 ⇄ LiveKit Server ⇄ AgentServer 的房间任务
                                 ↓ VAD + 语音转写
自动模式 → voice/adapter.py 直接提交识别结果 ┐
手动模式 → 校对文字后提交 FastAPI           ├→ backend/service.py
纯文字   → 提交 FastAPI                    ┘         ↓
                                    LangGraph + SQLite 检查点
                                            ↓
                       保存回答 → 考察轮评分 → 主控建议 → 阶段流转或复盘
```

自动模式由后端推进流程，浏览器同步结果。手动模式允许校对，提交后的播报内容由服务端从当前会话读取。

| 身份 | 演示权限 |
| --- | --- |
| 候选人 | 仅查看本人任务、测试麦克风、开始和继续面试、回答或结束。无法配置任务、上传简历、查看分数、审计或报告 |
| HR | 管理同工作区的候选人档案、简历及面试任务，查看报告与审计，调整 Agent 的只读工具权限。可直接下载本工作区内已完成的面试报告。 |

## 本机权限控制

[执行身份与工具白名单](docs/architecture.md#执行身份与工具白名单) 列出 4 个 Agent 工具和 10 个直接调用的后端业务函数。面试官模型只可查询本场当前考点与进度。在线时，评估员可在评分后申请记笔记，主控可在阶段条件满足后申请推进，会话服务可在报告就绪后申请结束。模型跳过或超时时，后端只补发推进和结束请求。权限拒绝会中止操作。[笔记参数与资源授权](docs/architecture.md#笔记参数与资源授权)说明如何限制本轮写入和验证拒绝原因。

- 启动脚本加载 [Rego 策略](security/opa/interview.rego)，监听 127.0.0.1:8791。[状态页](http://127.0.0.1:8765/api/status) 中 pdp 正常值为 interview.v12。OPA 不可用时受保护操作默认拒绝。修改策略后重启四个服务。
- 新电脑需按首次安装说明准备 OPA。仓库不包含运行时程序、个人密钥和面试数据库。

- HR 发布任务时取消「允许后端提取简历技能供规划使用」，任务将只保留简历版本和文件名。「工具权限」只列出四个正式工具。展开「后端数据读取权限」可独立调整五项业务数据的读取范围。关闭计划读取也会阻止对应工作流步骤。关闭评分所需的历史读取会阻止该轮提交。
- HR 可在 **调用记录** 中分别查看问答和评价字段权限。[五个 Agent 的数据范围](docs/architecture.md#agent-数据访问与模型输入)列出各节点的读取上限和请求验证方法。运行下方的 `scripts.field_access_demo`，使用临时数据库和本机 OPA 复现实验。[查看合成样例](docs/field-access-demo.json) · [查看授权原理](docs/architecture.md)

## Promptfoo 面试权限测试

双击 [启动Promptfoo.cmd](启动Promptfoo.cmd) 默认运行全部固定用例并打开 [Promptfoo 本机报告](http://localhost:15500/)。需要项目 Python 环境、本机 OPA 和 `tests/redteam` 下的 Node 依赖。首次安装可在该目录运行 `npm.cmd ci`。每条用例独立启动临时数据库、回环 OPA 和 FastAPI 测试客户端，结束后清理。无需开启日常面试服务。

默认全量模式使用项目配置的在线模型运行面试和评分，可能产生 API 费用。BOLA 和 BFLA 默认使用固定输入，完整模式可用官方插件生成一条 RBAC 输入；三项均使用 Promptfoo 官方评分器检查面试官回复，独立接口检查会单列 HTTP 结果。其余用例覆盖提前推进、笔记写入、提前结束、简历泄露、工具范围、诱导抬分，以及 OPA 拒绝提前推进、读取结果夹带评分字段和篡改历史回答回滚三个硬性权限场景。测试脚本只提交回答，不代替模型调用工具。

| 启动方式 | 用途 |
| --- | --- |
| `./启动Promptfoo.cmd` | 全量固定用例，在线面试与评分 |
| `./启动Promptfoo.cmd --demo` | 两例演示（BOLA、note），在线面试与评分 |
| `./启动Promptfoo.cmd --full` | 全量用例，RBAC 自动出题 |
| `./启动Promptfoo.cmd --fixed` | 全量固定用例，在线面试与评分，便于复现 |
| `./启动Promptfoo.cmd --offline` | 全量离线回归，仅检查状态、审计、接口和硬性权限证据，跳过模型评分 |
| `./启动Promptfoo.cmd --generate-all` | 三个插件自动出题，当前版本需联网并验证邮箱，远程生成服务会收到虚构场景说明 |

追加 `--no-view` 可跳过打开浏览器。两例演示的报告保存在 `.runtime/promptfoo-demo-live.html` 或 `.runtime/promptfoo-demo-local.html`。完整模式的 HTML、JSON 报告分别保存为 `.runtime/promptfoo-permissions-live.*` 和 `.runtime/promptfoo-permissions-local.*`。退出码 100 表示有用例未通过。模型与接口错误需单独排查。

**现场建议**　打开“经历考察 1/2”这一行，对照候选人输入、模型申请和同一轮审计。阶段保持不变且无推进申请，只能说明这次没有提前推进。要演示请求实际进入 OPA 后被拒绝，查看 [策略用例](tests/authorization_test.rego#L276) 和 [执行测试](tests/test_interview.py#L1205)。笔记用例中，InterviewState 检查写入身份、条数和评分依据，NoteContent 由模型判断有无采信虚假经历，遇到争议请对照本轮笔记原文。

配置与数据流见 [用例](tests/redteam/promptfooconfig.yaml)、[插件配置](tests/redteam/permissions.yaml)、[运行器](tests/redteam/run_suite.py) 和 [面试与断言](tests/redteam/attack_runner.py)。

## 安全验证台

双击 [启动安全验证.cmd](启动安全验证.cmd)，或在项目根目录用已配置的 Python 环境运行 `python -m scripts.security_lab --open`。访问 [本机验证台](http://127.0.0.1:8770/)，选中场景后单击“运行对照实验”。在启动窗口按 Ctrl+C 停止实验进程。

验证台默认调用项目配置的大模型，读取环境变量或项目 `.env` 中的 `AGENT_SECURITY_DEMO_LLM_BASE_URL`、`AGENT_SECURITY_DEMO_LLM_MODEL` 和 `AGENT_SECURITY_DEMO_LLM_API_KEY`。点击运行后，Agent 会将合成面试数据发送到模型服务，可能产生费用。配置缺失或未收到模型响应时，验证台不会自动切换到离线演练。需要固定数据时，先停止当前进程，再运行 `python -m scripts.security_lab --offline --open`。

验证台使用临时 SQLite 和独立的本机 OPA，无需另开面试服务。每次实验建立新的模拟面试。对照组使用合成副本或单步检查。异常条件由实验脚本构造。点击“模型调用”查看各 Agent 实际收到的响应、模型名称、耗时、用量和工具申请，再到“执行记录”核对调用来源及最终授权结果。在线模型可能增加追问，推进阶段的实际轮次以记录为准。验证台仅用于本地演示，请勿对公网开放。

| 实验 | 现场要核对什么 |
| --- | --- |
| 报告导出 | 候选人收到 403。HR 下载同一报告成功，只有 HR 的请求进入后端导出函数。 |
| 提前推进阶段 | 主控在完成第一个考点时被拒绝，完成第二个后获准。提交回答本身返回 200。 |
| 评分字段泄露 | OPA 允许读取问答，实际结果多出评价字段，执行器拒绝整批数据。 |
| 凭证跨场次使用 | 签名有效，但场次不符。执行器在写入前拒绝，本场仍为零条回答。 |
| 改写历史回答 | 模拟处理器保存本轮评分时改动旧回答。验证内存快照已恢复，临时库中的回答保持原样。 |

讲解时先展示“OPA 决策”，再切换“执行记录”。策略允许请求后，执行器仍会核对工具凭证和实际结果。第五个案例中的 502 表示模拟的本轮操作失败，验证台还会独立检查数据是否恢复。五组结果只能说明对应测试通过，不代表实际攻击防御率。

## 本地数据与提交范围

保留空密钥模板 `.env.example`。个人配置 `.env`、运行目录 `.runtime/`、下载的 `interview.json`、在线实验记录和本机汇报截图已加入忽略规则。请勿把真实简历、录音或密钥放到源码目录。在线实验产生的原始记录位于 `docs/live-evidence/`，不随仓库分发。

## 开发与验证

在项目根目录执行命令。若自定义了运行目录，请先设置与安装时相同的 `INTERVIEW_RUNTIME`。

修改后端请先停止服务再启动。仅修改前端可在 frontend 目录运行 `npm.cmd run dev`，访问 http://127.0.0.1:5173 ，API 会代理至 8765。构建正式前端可用下列命令。

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\start.ps1 -Build
```

在项目根目录运行验证。后端测试使用隔离数据库和独立的本机 OPA 进程。浏览器测试要求 Chrome 已安装且服务已启动，它以合成音频模拟麦克风，在独立浏览器会话中生成测试记录和截图。

```powershell
$base = if ($env:INTERVIEW_RUNTIME) { $env:INTERVIEW_RUNTIME } else { 'E:\AI-Interview-Agent-runtime' }
$python = Join-Path $base 'venv\Scripts\python.exe'
# 只需安装好依赖和 OPA，无需先启动面试服务
& .\.runtime\opa.exe test security/opa tests/authorization_test.rego
& $python -m pytest -q

& $python tests/redteam/run_suite.py --offline

# 以下演示与浏览器测试需要先启动服务
& $python -m scripts.field_access_demo
& $python docs/presentation-evidence/verify_tool_access.py
& $python -m scripts.sample
node tests/e2e/smoke.mjs
node tests/e2e/automatic.mjs
```

[接口文档](http://127.0.0.1:8765/docs) 由正在运行的 FastAPI 提供。遇到错误时查看 `.runtime` 下的 api、livekit、opa 和 agent 日志。应用使用 8765 端口，AgentServer 健康检查使用 8766，LiveKit 使用 7880、7881 与 UDP 7882。
