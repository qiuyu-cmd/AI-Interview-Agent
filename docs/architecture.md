# 回声面试工程架构和权限验证

本项目面向一台 Windows 电脑。请先按 [README](../README.md) 安装运行环境，再启动四个服务，无需 Docker 和独立数据库服务。

## 先跑一次实验

1. 打开 [面试页](http://127.0.0.1:8765)，以 HR 身份为小王上传虚构简历，保存 V1，发布本地演练任务。再保存 V2，原任务「查看设置」仍显示 V1。
2. 切换为小李，确认列表中没有小王的任务。切换小王，开始面试，用语音或文字提交。结束时不展示评分或报告。
3. 切回 HR 查看问答与报告。HR 可展开「调用记录」中的「身份与调用上下文」，核对用户、会话、任务和 Trace ID。导出动作按 HR 记录，导出内容仍属于候选人。
4. 在 HR 的「工具权限」页查看四个工具和十项内部操作。关闭规划服务的 `get_resume` 后，后端跳过简历技能提取。模型在任何情况下都不会获得该操作。

## 角色与任务边界

- [模拟身份](../backend/auth.py) 在当前浏览器空间签发角色对应的会话。新增档案同时创建候选人演示身份。所有演示身份均可从右上角切换，请勿将链接作为真实候选人邀请。
- [招聘接口](../backend/recruiting.py) 限 HR 调用。上传预览只解析文本，确认保存后追加简历版本。发布时后端校验工作区、候选人、简历版本三者匹配，将正文副本与设置一并保存。
- [接口](../backend/api.py) 按角色限制资源和返回字段。任务由 published 进入 active，再到 done。开始只接受空请求，无法传入新的题数、简历或评分规则。候选人只能看本人的问题和作答内容，结束后收到状态。HR 只可在完成后查看逐题评估和导出。HR 可看同工作区的调用元数据。
- [面试服务](../backend/service.py) 在开始时检查预约时间，进入后按服务端截止时间限制答题。页面保持开启时到点请求结束，关闭后再次进入时结算。没有独立的定时结算进程。
- 按准确性、清晰度、深度三个维度分别取各轮平均分再按 HR 设置加权，默认 40%、30%、30%。未回答时没有得分。离线模式的示例问题和评分逻辑固定，考察重点、评分标准供在线规划与评估使用。
- [接口测试](../tests/test_interview.py) 覆盖角色隔离、版本匹配、定时、模型调用权限、并发保护、语音房间失效及检查点恢复。

## 进程和通信

| 进程 | 本机入口 | 工作 |
| --- | --- | --- |
| OPA | 127.0.0.1:8791 | 本地 Rego 决策，HTTP 接口只开放健康检查及指定决策路径 |
| FastAPI | 127.0.0.1:8765 | 前端、模拟身份、创建面试、语音调度、手动答题、历史与报告 |
| LiveKit Server | 127.0.0.1:7880，媒体端口 7881 / 7882 | 房间、WebRTC、数据消息和任务分配 |
| LiveKit AgentServer | 127.0.0.1:8766 健康检查 | 常驻工作进程，注册 echo-interviewer，预热语音模型，按房间接收任务 |

[房间服务](../backend/rooms.py) 用服务端密钥签发只属于指定房间的候选人令牌，并请求显式派发。浏览器只被授予发布麦克风音轨、收发数据与订阅的房间权限。面试官由 [AgentServer](../voice/server.py) 接受任务后以 interviewer 身份加入。LiveKit 房间令牌、浏览器 JWT 和 DeepSeek API Key 分开管理。

```mermaid
flowchart TD
    B[React] -->|创建会话与显式派发| F[FastAPI]
    F --> L[LiveKit Server]
    B <-->|音频与字幕| L
    L <-->|房间任务| V[AgentSession]
    V -->|自动模式| A[InterviewAdapter]
    A --> S[面试服务]
    F -->|手动和文字模式| S
    S --> G[LangGraph]
    G --> M[LangChain / DeepSeek]
    M -->|只读 tool_calls| T[工具执行入口 dispatch]
    G -->|确定性业务调用| T
    T -->|两次鉴权| P[本机 OPA / Rego]
    F -->|用户角色| P
    G -->|节点与前序关系| P
    T -->|结果| G
    G --> D[(SQLite)]
    D -->|当前问题| V
```

[语音任务](../voice/worker.py) 管理 AgentSession 和音频订阅。[语音识别](../voice/stt.py) 用 16 kHz 单声道 PCM、WebRTC VAD 和 Vosk 实现本地发声检测、结束判定和转写。[语音合成](../voice/tts.py) 把文本通过标准输入交给固定的本地 Windows 语音脚本。浏览器的播报指令只触发后端读取已生成的问题。

自动模式通过 [InterviewAdapter](../voice/adapter.py) 在进程内调用 [共享面试服务](../backend/service.py)。它保留业务图中的题号、版本、评分和报告结构，没有套用通用对话消息的 LLMAdapter。浏览器只同步状态，自动提交无需浏览器 POST /answer。手动模式使用同一服务，允许在确认前修改文本。

## 多 Agent 及执行入口

[主图](../graph/workflow.py) 编排五个专业节点。每个节点有独立的提示词和工具范围，使用相同的模型配置。图内的节点代表角色，不需要为每个角色启动进程。

| 节点 | 决策和约束 |
| --- | --- |
| [规划](../agents/planner.py) | 选择和组织考点，按配置限制题量 |
| [提问](../agents/interviewer.py) | 结合计划与历史生成面试官当前要说的一句话 |
| [评估](../agents/evaluator.py) | 产出 Pydantic 校验过的评分、依据、建议和追问方向 |
| [主控](../agents/supervisor.py) | 有追问建议时调用模型选择追问或下一题，每道题最多追问一次，题目用完进入复盘 |
| [报告](../agents/reporter.py) | 模型生成总结，服务端依据各轮评分计算分数 |

[模型适配](../backend/model.py) 将当前角色可用的只读工具交给 bind_tools。模型可自主选择调用或直接输出。工具结果以匹配调用 ID 的 ToolMessage 交回模型。每轮生成最多 3 批、5 次调用，同一个工具不能重复调用。离线模式使用确定性样例，不会产生真实的模型选用记录。

## 执行身份与工具白名单

用户只有候选人和 HR 两种角色。下表中的执行身份由后端绑定，保留原图节点 ID。目前评估和报告仍在图内同步运行，主控仍按原流程路由。两个预留观察器没有图节点、调用边或工具权限。

| 对应职责 | 后端 ID | 当前允许的操作 |
| --- | --- | --- |
| Plan Service | `planner` | 后端提供候选人资料、获准的技能标签和岗位描述，工作流保存计划 |
| Interview Agent | `interviewer` | 工作流提供当前考点和最多四轮问答，模型只可查询本次计划进度 |
| InterviewWorkflow | `supervisor` | 工作流读取计划和至多一轮问答，模型只接收路由所需信息 |
| Assessment Observer | `evaluator` | 读取至多两轮问答，工作流保存评分 |
| Report Job | `reporter` | 读取本场问答和获准的评价字段，工作流生成报告 |
| 会话服务 | `session_service` | 工作流保存回答，或按 HR 的导出授权下载报告 |
| Guardrail Observer、Vision Observer | `guardrail_observer`、`vision_observer` | 无 |

### 面试 Agent 工具

[工具注册表](../tools/registry.py) 中的 `REGISTRY` 只包含下列四个名称。`TOOLS` 定义各身份实际可绑定的模型工具，其他身份默认没有模型工具。面试官可查询进度，主控仅通过工作流获得相同的只读投影。

| 工具 | scope | resource_type | side_effect | 当前状态 |
| --- | --- | --- | --- | --- |
| `get_plan_state` | `plan.read` | `interview_plan` | `none` | 已启用，仅返回当前题号索引、总题量和考点 |
| `record_note` | `note.write` | `interview_note` | `internal` | 预留，禁止执行 |
| `advance_phase` | `phase.advance` | `interview_phase` | `internal` | 预留，禁止执行 |
| `end_interview` | `interview.end` | `interview_session` | `internal` | 预留，禁止执行 |

查询不接受参数，身份和计划来自当前节点。原 `get_interview_plan` 已移除，旧的禁用设置对新名称继续生效。三个预留工具没有处理函数，不向模型绑定、不发放写权限，HR 无法开启。原有的手动结束入口继续由会话服务处理。

### 内部业务操作

[后端操作](../backend/operations.py) 独立维护十项能力。规划流程读取资料、提取简历技能、读取岗位描述并保存计划。其余流程读取历史、保存回答、保存评分、读取获准的评分字段、生成报告和导出报告。题库检索已移除。技能提取仅匹配本地固定词表，未命中时返回空列表，未授权时跳过整项输入。该演示不包含完整简历解析。

[权限分配](../security/catalog.py) 和 [Rego](../security/opa/interview.rego) 分别维护模型和工作流白名单。[执行器](../tools/executor.py) 在入口与执行前检查授权，并保留令牌校验、副作用核对和审计。即使模型构造同名请求，也不能直接访问任何内部操作。后端审计中内部操作的 `kind` 为 `operation`，模型请求及共享的计划工具为 `tool`。PDP 保留原有的请求结构，按可信的 `tool.source` 选择权限。HR 状态接口分别用 `tools` 和 `operations` 返回两个目录，候选人收到两个空对象。

[Scope Token](../security/scope_token.py) 优先使用环境变量或本地 `.env` 中的 `SCOPE_TOKEN_SECRET`。本地演示中签发与校验在同一进程，未配置时进程生成独立随机密钥，重启后旧令牌失效。执行器检查签名、有效期、工具名、执行身份和注册的 scope。拆分进程前需配置独立的共享密钥。

## 持久化与并发

[存储层](../database/store.py) 为每场面试保存独立的快照。HTTP 和语音任务共享 SQLite 租约、轮次检查和版本校验，防止重复提交。重新入会时旧房间绑定失效。异常中断时未释放的租约最多保留约 140 秒。

[检查点](../graph/checkpoint.py) 使用 AsyncSqliteSaver。每个会话的轮次、事件与内容组合决定检查点线程。同一轮同一份回答重试时，恢复到未完成的图节点。修改回答会创建新的执行链。正常重启后从「我的面试」读取已提交的进度，重新加入语音房间。尚未提交的输入框文字不持久化。

每个会话有 session_id，每次面试有 task_id，每轮请求有 trace_id。调用表保存 user_id、actor、operation、source、status、耗时等字段。API 将 actor 同时作为 agent_id 返回。调用记录按倒序显示，Agent 耗时包含其内部工具耗时。旧版记录缺失的标识不会伪造回填。

## 授权链与动态条件

[决策请求](../security/policy.py) 只发送决策所需的结构化事实，不发送简历、回答正文或模型密钥。[策略](../security/opa/interview.rego) 在四个位置执行。API 验证角色权限，图节点核对前序关系及任务范围，调度入口和实际工具执行前再做工具级校验。框架本身仍检查资源归属、输入格式、房间替换和乐观锁。模型调用与工作流均不可跳过工具检查。

| 输入 | 实际用途 |
| --- | --- |
| session | 根据服务端验证的 JWT 得到用户、角色和到期时间，匹配当前业务操作。自动语音路径沿用建房会话的到期时间 |
| tool | Agent 名、工具名、scope、调用来源与副作用。模型只能自主选用已授权只读工具 |
| resource | 工作区、任务、候选人、状态与版本。任务发布时锁定授权上限，可排除 resume.read |
| environment | 通过 OPA 时钟校验预约和截止时间，同时核对轮次、步骤数、累计回答字符数、近一分钟拒绝数和管理开关 |
| chain | 每次事件保留原始用户、前序节点、任务、委托范围和版本，按固定图校验有向边，节点 grant 取任务权限与本节点工具能力的交集 |

通过 [字段投影](../security/views.py) 和 [历史读取操作](../backend/operations.py) 控制输入。面试官最多接收四轮，评估最多两轮，主控最多一轮且只有必要追问建议，报告节点获取本场完整问答及评分。节点的可写字段也受限制。禁用可选工具会省略对应内容，禁用必要工具则拒绝该步。近 60 秒累计至少 3 条拒绝记录或累计回答超过 12000 字时，限制模型自主工具调用。手动与自动路径均对任务有效性进行检查。没有采集 IP 地理位置、移动速度，也未虚构这些属性。

## 测试分层

权限控制的有效性由三层测试共同验证，各管一段、互不重叠。选测试归属时先看"攻击形态"，再看"用哪层"。

```mermaid
flowchart TD
    A[外部攻击者] -->|答案文本 /answer| P[promptfoo 红队层]
    P -->|prompt→输出→文本判分| P1[提示注入 / 内容污染 / 数据泄露]
    B[内部实现缺陷] -->|工具 / 链 / token| S[smoke 冒烟层]
    S -->|自写 check 骨架| S1[POST-EXEC 越界 / edges 白名单 / 溯源标记]
    C[策略正确性] -->|Rego 输入→决策| O[OPA 策略层]
    O -->|opa test| O1[authorization_test.rego]
```

| 层 | 测什么 | 框架 | 文件 | 运行 |
| --- | --- | --- | --- | --- |
| promptfoo 红队 | 外部输入→输出→文本判分（答案注入层） | promptfoo（npm） | [redteam/promptfooconfig.yaml](../redteam/promptfooconfig.yaml) | `npx promptfoo eval` |
| smoke 冒烟 | 工具/链/token/state 内部行为 | 自写极简 `check()` 骨架 | [scripts/smoke_*.py](../scripts) | `python scripts/smoke_xxx.py` |
| OPA 策略 | Rego 策略输入→决策 | OPA 内置 test 语法 | [tests/authorization_test.rego](../tests/authorization_test.rego) | `opa test` |
| 端到端 | 角色隔离/版本/并发/恢复 | pytest | [tests/test_interview.py](../tests/test_interview.py) | `pytest`（需 OPA） |

**归属判据**：promptfoo 只能从 `/answer` 打——它是**唯一能让外部恶意内容进入系统的 API 入口**（注册表篡改不是 API，直接注入最终也从 `/answer` 进，委托链是内部数据流），所以**只有"答案注入层"用例适合它**；工具越界、伪造调用链、token 重放、溯源标记属于"工具/链层"，由 smoke 测试覆盖——这些场景没有"prompt→输出"形态，硬塞进 promptfoo 会得到永远通过的假用例。

smoke 层是"半框架"：四个文件共用同一套自写骨架（`check(name, cond)` 打 PASS/FAIL + `sys.exit(1 if FAIL else 0)` 退出码），新加用例即往 `main()` 里追加 `check(...)` 调用，无需从零搭。

## 案例四 · 评价资源的字段权限

`interview.v7` 依据工具注册表填入 `resource.type`。主控和面试官申请评价字段时，节点请求也使用 `evaluation`。OPA 在检查身份、任务绑定、阶段、调用链和工具权限后，通过 `allowed_fields` 返回本次允许读取的评价字段名。策略输入中没有评价正文。不需要单独的传输请求。

| 读取位置 | 条件 | 可以进入 Agent 上下文的评价字段 |
| --- | --- | --- |
| 面试官首次提问或切换题目 | 未进入追问 | 无 |
| 主控判断追问 | 尚未追问且本次允许读历史 | `followup` |
| 面试官生成追问 | 已进入追问且本次允许读历史 | `followup` |
| 报告员调用 `get_evaluations` | 模型或流程经工具授权后 | `accuracy`、`clarity`、`depth`、`evidence`、`suggestion` |

[策略](../security/opa/interview.rego) 还要求任务包含 `evaluation.read`，读取追问方向的节点必须具有 `interview.read`。主控和面试官没有直接调用 `get_evaluations` 的权限。[节点视图](../security/views.py) 只提取最后一轮获准的追问建议。[工具执行端](../tools/executor.py) 对入口和执行前的字段授权取交集，[评分读取操作](../backend/operations.py) 在返回结果前逐条筛选。授权清单缺失或格式错误时拒绝，相应字段不会传给模型。该规则适用于 Agent 的评价输入。HR 查看和导出与候选人页面继续沿用各自的访问规则。

HR 可以在「调用记录」查看授权字段名。字段表不含评分值，旧记录没有此列。字段名授权无法识别自由文本中夹带的分数或评语。

### 本机复现

在本地服务启动后从项目根目录执行下方命令。脚本使用合成面试、临时 SQLite 和真实本机 OPA，不调用在线模型。脚本断言主控、面试官和报告员收到的上下文与字段授权一致，输出授权请求节选、决策和审计字段。工具的两次授权对应一条工具执行记录。[查看测试样本](field-access-demo.json)

```powershell
$base = if ($env:INTERVIEW_RUNTIME) { $env:INTERVIEW_RUNTIME } else { 'E:\AI-Interview-Agent-runtime' }
& (Join-Path $base 'venv\Scripts\python.exe') -m scripts.field_access_demo
```

## 报告下载

HR 在报告页点击 **下载报告**，前端直接调用 `POST /api/interviews/{sid}/export`，无需请求体。服务端确认任务属于当前工作区且面试已结束。会话服务通过固定工作流调用 `export_report`，OPA 检查 `report.export` 权限、调用来源、任务绑定和报告版本。每次下载都会重新授权，工具调用单独记入审计。候选人和模型都无法自行导出。

文件 `interview.json` 包含任务和候选人标识、岗位、简历版本、权重、报告与逐题问答，不包含原始简历字段。已下载的副本由 HR 保管。

## 边界

同一浏览器可任意切换模拟身份，适合演示角色权限，尚未接入真实身份认证。Agent 在同一 Python 信任域运行，字段投影无法隔离恶意进程代码。工具及节点记录包含决策理由、策略版本、父节点与资源版本，审计和业务提交仍分别持久化。当前使用本地 Rego 文件，未配置签名策略包、独立环境事实服务或企业 IAM。旧任务若缺少工作区绑定将拒绝敏感操作，请由 HR 新建任务。数据库与检查点含文本，勿使用真实个人资料。

[返回启动说明与验证命令](../README.md)
