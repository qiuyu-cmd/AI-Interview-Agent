# 如何给现有 Agent 项目接入权限控制

工程实操分享方案 · 建议 10 页、15 分钟 · 只做讲解设计

开场直接给开发任务。**面试官需要历史问答来追问。把这个功能接到现有项目里，让它最多拿到本场最近 4 轮的 question 和 answer，不能拿到内部评分。** 接完这条读路径，再给评估员加一项写笔记权限。

每页展示一个改动。左侧放文件和关键代码，右侧放该步收到的数据、交给下游的数据，底部写一句验收条件。PEP、PDP、POST-EXEC 只作为页角的步骤提示。第 1–4 页搭公共部分，第 5–7 页接读业务，第 8–9 页举例，第 10 页交付迁移清单。

## 1｜先在旧项目里找到要替换的代码

在代码编辑器搜索三处位置。谁把完整对象交给 Agent？谁能直接调用业务函数？谁把数据拼到模型请求里？把它们标在一条调用链上。

```python
# 假设要改造的旧代码，用于对照
history = state["answers"]
# 本项目 agents/interviewer.py 的取数方式
history = (
    operations.get_interview_history(state, "interviewer")
    if "get_interview_history" in state["reads"]
    else []
)
```

打开 [agents/interviewer.py](../agents/interviewer.py) 和 [security/views.py](../security/views.py)。旧代码假设节点持有完整状态，改造后节点拿到裁剪过的视图。拿不到读取权限时传空列表，不能回退到直接读 answers。展示改造后的业务调用，再往下补实现。

## 2｜把用户、任务、Agent 串起来 · PEP

拿一条已登录用户提交回答的请求，在这三个位置看变量。移植时分别接到本项目已有的登录中间件、任务入口、Agent 调度器。

| 打开的位置 | 加入的代码或动作 | 下一步收到什么 |
| --- | --- | --- |
| [backend/api.py](../backend/api.py) 的 browser | 调用 auth.identify，受保护接口经 api_check 放行后设置 principal，在 finally 里 reset | user、role、workspace、expires_at、permission |
| [graph/checkpoint.py](../graph/checkpoint.py) 的 execution 调用处 | 用服务端加载的场次和事件建立任务上下文 | 当前场次、task_id、版本、任务授权 |
| [graph/workflow.py](../graph/workflow.py) 的 wrap | acting 绑定当前节点，project 裁剪输入，merge 限制回写 | interviewer 的视图里有 reads、配置和考点信息，完整 answers 留在运行时 |

展示这两行即可，省略计时与分支。
```python
with acting(state, name, submitted_at=flow["submitted_at"]):
    view = project(state, name)
```

验收时在 project 返回处看 view.keys()。换角色后，再看 reads 和可见字段是否随之改变。非图工作流可以把同样的上下文管理放在任务处理函数外层。

## 3｜区分正式工具和后端业务函数 · PEP

在 [agents/interviewer.py](../agents/interviewer.py) 对照两个调用点。

```python
progress = await invoke(state, "interviewer", PLAN_STATE)
# 通过 reads 检查后，直接调用后端函数
history = operations.get_interview_history(state, "interviewer")
```

- 第一行沿 [tools/executor.py](../tools/executor.py) 的 invoke → dispatch 执行。只有 get_plan_state、record_note、advance_phase、end_interview 能进入工具入口。面试官按需查进度。在线模型在评分保存、阶段允许退出和报告生成后分别有一次申请对应写工具的机会。
- 第二行进入 [backend/operations.py](../backend/operations.py) 的普通函数，业务代码固定要调用的函数，无法通过工具名访问它。
- 两条路径在 [security/execution.py](../security/execution.py) 的 run 汇合。执行前再次授权、收窄读取范围、核对凭证，再执行并检查结果。audit 将工具记为 tool，业务函数记为 operation。

**断点**放在 execution.run。核对同一个 interviewer 的两次调用，确认哪个调用经过工具注册表，哪个只使用业务数据权限。

## 4｜把执行器接到策略服务 · PDP

拿 [security/policy.py](../security/policy.py) 的 authorize 与 [security/pdp.py](../security/pdp.py) 的 decide 做一次请求和返回的对照。把服务端会话、工具目录、数据库资源、当前流程状态、委托关系整理成 session、tool、resource、environment、chain。资源按 id 和 owner 回查。不要接受模型自报的权限或资源归属。

```python
resp = client.post(
    f"http://127.0.0.1:{port}/v1/data/{path}",
    json={"input": payload},
)
```

本项目由 policy.decide 固定 path 为 `interview/decision`。在新项目里，先部署本地 OPA 并加载 [security/opa](../security/opa) 的规则，设置客户端地址和超时，启动时用 ready() 探测。核对 Python 的 VERSION 和 Rego 的 version。响应出错、版本不符或服务不可用时拒绝执行。工具获准后由 Python 通过 [scope_token.py](../security/scope_token.py) 签发本次调用凭证，_self_check 对照实际调用验签和校验绑定。

到这里，所有操作共用的调用路径已确定。下一步给它填入一项具体能力。第 2–4 页是代码定位顺序，实际切换业务流量前先完成以下配置和验收。

## 5｜登记读操作，指定谁可以调 · PEP

先在 [permissions.py](../security/interview/permissions.py) 的 BUSINESS_RULES 中找到这条数据权限。

```python
"get_interview_history": BusinessRule(
    scope="interview.read",
    resource=Resource(ResourceKind.INTERVIEW_HISTORY, "{self}"),
    side_effect=SideEffect.NONE,
    origin=Origin.INTERNAL,
),
```

在同一文件的 BUSINESS_ACCESS 中检查 interviewer 的历史读取权限。同步维护 [interview.rego](../security/opa/interview.rego) 的 business_access 名单。工具的 WORKFLOW 和 TOOLS 保持不变。

检查 [backend/recruiting.py](../backend/recruiting.py) 发布任务时冻结的 grants 中含 interview.read。新增能力验收用新任务，旧任务的授权保持原样。运行 test_python_and_opa_permissions_agree 查两份名单是否一致。

## 6｜把“最近 4 轮、只给两个字段”写进规则 · PDP

打开 [interview.rego](../security/opa/interview.rego)，依次定位 valid_history_request、history_limits、allowed_fields。核对来源为 workflow、资源类型为 interview_history、作用域为 interview.read 且只读。以下是分散在文件里的三行摘录。

```rego
history_limits := {"interviewer": 4, "supervisor": 1, "evaluator": 2, "reporter": 16}
history_limit := history_limits[t.actor] if history_access
allowed_fields := ["question", "answer"] if history_access
```

再打开 [security/fields.py](../security/fields.py) 的 valid_history_grant。Python 只接受规定字段和范围内的正整数。执行器两次授权取更小的轮数，把它作为参数交给 _history。

**现场可讲的需求变更**　如果面试官改为最多 2 轮，改 Rego 的 interviewer 上限、fields.py 的 HISTORY_LIMITS、interviewer.py 的 HISTORY_TURNS，并更新 tests/authorization_test.rego 中的轮数预期，排查其他依赖 4 轮的用例。用 3 轮合成问答验证最终只有第 2、3 轮。这是改造练习，当前项目仍为 4 轮。

## 7｜把限制真正用到取数和发模型的地方 · POST-EXEC

按实际执行顺序展示三个位置。以 6 轮合成记录为例，假设本次授权为 4 轮。

| 位置 | 具体改法 | 应看到的数据 |
| --- | --- | --- |
| [backend/operations.py](../backend/operations.py) 的 _history | 对 records 切片，再按 HISTORY_FIELDS 构造新字典 | 第 3–6 轮，每轮仅 question、answer |
| [security/model_inputs.py](../security/model_inputs.py) 的 _history_result 和 check_read | 根据可信原记录和授权重建预期结果，比对通过后登记到模型输入快照 | 加一个 evaluation、换一条回答或多给一轮都拒绝 |
| [backend/model.py](../backend/model.py) 的 generate | 实际发出前对比 data 和 snapshot["expected"] | 若在拼提示词前又塞回私有内容，触发 model_input_denied |

```python
# _history 的返回语句
return [{key: row[key] for key in HISTORY_FIELDS} for row in records[-limit:]]
```

落到数据库项目时把列选择、租户条件、对象归属、稳定排序与条数限制写进查询。保留出口核验，检查实际返回的字段和记录。这里的项目使用已加载的场次状态进行切片。

## 8｜换成写操作，哪些地方必须另写 · 例一

给评估员接入 record_note，沿用前面的执行器和策略客户端。只展开这次需要补充的代码。

| 改动位置 | 写入约束 |
| --- | --- |
| [agents/evaluator.py](../agents/evaluator.py) 和 [backend/schemas.py](../backend/schemas.py) | 保存评分后从 evidence 生成笔记，业务参数只传 topic、content，NoteInput 做校验 |
| [tools/registry.py](../tools/registry.py) 和 [security/catalog.py](../security/catalog.py) | 登记 note.write、{self}/notes、内部写入与字段契约，授权 evaluator。在线模型只能在评分保存后空参申请，离线演练由流程发起 |
| [facts.py](../security/interview/facts.py) 与 [interview.rego](../security/opa/interview.rego) | note_resource 提供轮次、长度和来源匹配结果，规则检查已评分且本轮无笔记。policy.note_binding 将凭证绑定到具体笔记 |
| [validators.py](../security/interview/validators.py) 的 append_note | 在能力声明中设置 `expected_update=validators.append_note`。执行器交给 [post_exec.py](../security/post_exec.py) 比对预期状态与实际状态。漏配规则会在启动自检时失败 |

```python
def append_note(snapshot, _payload):
    return snapshot | {"notes": snapshot.get("notes", []) + [expected_note(snapshot)]}
```

用三条结果结束这一页。正常调用只追加一条。本轮已有笔记时，策略返回 tool_phase_denied。处理器追加笔记又改了评分时，执行器恢复快照。移植到数据库写入时把校验放在事务提交之前，外部动作另做幂等与补偿。

## 9｜现场验收，定位拒绝发生在哪一步 · 例二

双击 [启动安全验证.cmd](../启动安全验证.cmd)，打开[本机验证台](http://127.0.0.1:8770/)，选“评分字段泄露”，点“运行对照实验”。这一步约 1 分钟。只看同一条调用。

1. “授权输入”中找到 interviewer、workflow、get_interview_history。
2. “OPA 决策”中看到 allow、history_limit=4、allowed_fields 为 question 和 answer。
3. [scripts/lab_cases.py](../scripts/lab_cases.py) 的 fields_case 给合成问答额外加入 evaluation。切到“执行记录”，看到 deny、invalid_read_result，接口返回 403。
4. 回到 check_read，指出异常返回在哪一行被挡住。若只看 OPA 的 allow，会遗漏这次拒绝。

写入验收可选“改写历史回答”。它测试 save_evaluation，和上一页的 record_note 是两个操作。此处应看到 post_exec_scope_violation，实验同时核对了内存和临时库中的旧回答。接口 502 只表示本轮失败，状态恢复要看独立断言。

## 10｜带回自己项目怎么做

用工单系统做迁移示例。建议先接“查看工单”，再接“追加跟进记录”。以下是新项目的设计示例。

| 落地顺序 | 第一项功能要交付的东西 | 以后加功能时怎么做 |
| --- | --- | --- |
| ① 选业务入口 | 找出工单查询、直连数据库和拼提示词的位置 | 把新操作接到同一执行器，移除原直调路径 |
| ② 接身份与授权 | 从登录态取租户和用户，从服务端取工单归属与执行身份，打通策略服务 | 登记新资源、操作、调用来源与可用角色 |
| ③ 写业务约束 | 查询只给标题、状态、公开回复 | 追加跟进记录仅限负责该工单的客服，已关闭工单拒绝 |
| ④ 核验读写结果 | 查询结果禁止出现内部备注 | 只新增一条记录，负责人和旧记录必须不变 |
| ⑤ 测试再切换 | 正常查、跨租户查、返回多字段、策略服务离线 | 补越权写和回滚测试，按请求 ID 关联决策与执行记录，先切一条业务路径 |

## 备查｜讲者排练命令，不占正文页数

在项目根目录的 PowerShell 运行。测试使用本机 OPA 和合成数据。Python 端使用项目已安装依赖的虚拟环境。

```powershell
$base = if ($env:INTERVIEW_RUNTIME) { $env:INTERVIEW_RUNTIME } else { 'E:\AI-Interview-Agent-runtime' }
$python = Join-Path $base 'venv\Scripts\python.exe'
& .\.runtime\opa.exe test security/opa tests/authorization_test.rego -r 'test_record_note|test_history_limits_by_actor|test_interviewer_history_is_workflow_only'

$cases = @(
  'tests/test_interview.py::test_read_handler_cannot_smuggle_evaluation'
  'tests/test_interview.py::test_history_limits_intersection_and_invalid_grant'
  'tests/test_interview.py::test_workflow_write_audit_and_minimal_notes'
  'tests/test_interview.py::test_note_denials_and_payload_privacy'
  'tests/test_interview.py::test_model_input_fails_before_send'
  'tests/test_tool_registry.py::test_note_write_rollback'
  'tests/test_tool_registry.py::test_python_and_opa_permissions_agree'
)
& $python -B -m pytest -q @cases --disable-warnings
```

以上排练命令覆盖 3 项 Rego 测试和 16 项 Python 测试。验证台场景通过隔离环境直接调用用例函数复核，未执行浏览器点击流程。旧代码、2 轮变更和工单流程均为讲解示例，未改动项目业务配置。
