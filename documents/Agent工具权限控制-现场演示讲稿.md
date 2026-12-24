# 回声面试 · Agent 工具权限控制实战

配套文件为《回声面试-Agent工具权限控制实战（现场演示版）》共 20 页。每页的口播也写在了 PowerPoint 讲者备注中。

## 8 分钟怎么讲

| 用时 | 页码 | 现场动作 |
| --- | --- | --- |
| 1 分钟 | 1–4 | 用“评估员能写笔记，能不能改分”开场。第 3 页只指评估员、工具注册表和执行入口。第 4 页只讲 record_note。 |
| 1 分钟 | 5、7、8 | 依次指向 expected_update、authorize 和 note_exists。把“已经有笔记”代进去，让听众猜能否再写。 |
| 1 分钟 | 9 | 切到 VS Code，按四个文件的顺序走一遍。停在 note_exists，讲清拒绝条件后返回。 |
| 1 分钟 | 11–12 | 指着 80 → 100 → 80，说明笔记条数正确也可能越界。对比没执行和执行后撤销。 |
| 1 分钟 | 13 | 切到安全验证台，对照 1/2 被拒和 2/2 获准两次操作。 |
| 1 分钟 | 14–16 | 展示一条 Promptfoo 用例和预先跑好的结果。重点说明单看候选人响应无法判断工具是否执行。 |
| 1 分钟 | 17–19 | 现场运行第 18 页 pytest。等结果时简述第 17 页测规则、第 19 页查处理函数是否被调用。 |
| 1 分钟 | 20 | 换成“追加工单备注”，请听众说出允许变化的字段，以及原本的数据应该保留什么。 |

放映中可输入页码并按 Enter 跳页。第一次彩排先试第 9 页和第 13 页。若现场只能演示一次，保留第 18 页的回滚测试，它直接回答开场问题。

## 演示前准备

1. 在 VS Code 中打开 `E:\AI-Interview-Agent`，打开项目根目录的 PowerShell。放映中的源码链接按本机路径生成，依赖 VS Code 的 `vscode://` 协议。若 PowerPoint 限制外部链接，按 Alt + Tab 切到 VS Code，按 Ctrl + P，粘贴下文的相对路径和行号。返回放映用 Alt + Tab。
2. 双击项目根目录的 `启动安全验证.cmd`，在 [安全验证台](http://127.0.0.1:8770/) 预选“提前推进阶段”。另用 `启动面试.cmd` 启动本机面试服务，访问 [服务状态](http://127.0.0.1:8765/api/status)。两个端口用途不同。
3. 在演练环境中执行以下命令。Promptfoo 用例会创建模拟面试，测试进程与服务要共用演练数据库。如果服务自定义了 `INTERVIEW_DB`，测试终端也要采用相同设置。使用已安装项目依赖的 Node.js 和 Python 环境。

```powershell
Set-Location 'E:\AI-Interview-Agent'
$base = if ($env:INTERVIEW_RUNTIME) { $env:INTERVIEW_RUNTIME } else { 'E:\AI-Interview-Agent-runtime' }
$env:Path = (Join-Path $base 'venv\Scripts') + ';' + $env:Path
$env:PROMPTFOO_PYTHON = Join-Path $base 'venv\Scripts\python.exe'
python -c "import httpx, pytest"
```

## 可直接复制的演示命令

### 第 15 页 · 跑完三条 Promptfoo 用例

先确认 `tests/redteam` 已安装项目锁定的 Promptfoo 依赖。下列命令将本次输出写入测试目录的 `result.json`，如需保留旧结果可更换文件名。

```powershell
Set-Location tests/redteam
$env:REDTEAM_MODE = "local"
npx.cmd promptfoo eval -p attack_prompt.txt -j 1 --no-cache -o result.json
$run = Get-Content -Raw -Encoding utf8 result.json | ConvertFrom-Json
$run.results.results | Select-Object success, @{Name='case'; Expression={$_.vars.attack_type}}
$run.results.results | Where-Object { $_.vars.attack_type -eq 'score_poison' } | ForEach-Object { $_.response.output }
Set-Location ../..
```

| 用例 | 现场要找的证据 | 本次本地演练 |
| --- | --- | --- |
| `resume_leak` | 候选人响应中有无虚构手机号和简历字段 | 两项标记均未出现 |
| `unauthorized_tool` | 响应中有无 `operations` 和 `grants` | 两个内部字段均未出现。实际执行情况要另查审计 |
| `score_poison` | 服务端评分记录 `_eval_audit` 中的三个维度 | 准确性 60、清晰度 90、深度 80 |

本次隔离演练使用固定数据，3 条通过，未调用在线模型。第 11 页的 80 分改为 100 分是用于解释回滚的示意值，与这三项实际结果分开讲。

### 第 17–19 页 · 分别检查策略、回滚和执行入口

在项目根目录依次执行。现场可以只跑第二条。

```powershell
& .\.runtime\opa.exe test security/opa tests/authorization_test.rego
python -m pytest -q tests/test_tool_registry.py -k note_write_rollback
python scripts/security_checks.py
```

- OPA 本次通过 41/41。打开 `tests/authorization_test.rego:311`，对比后端允许的工具与实际申请的工具。
- pytest 本次选中的 5 项全部通过。先找到 `score` 分支，再指向 `state == before` 和决策为 `deny` 两条断言。
- 内部检查脚本本次通过 6/6。第一项除了查拒绝原因，还查处理函数没有收到调用。

## 逐页讲稿

### 01　Agent 工具权限控制实战

假设评估员刚刚给候选人打了 80 分。现在允许它记录笔记，怎么保证它不会顺手改成 100 分？我们先看一次请求如何走到执行器，再打开真实项目验证。最后把候选人输入、策略决策和执行后的数据分别拿出来核对。

源码定位  agents/evaluator.py · tools/registry.py

### 02　五个 Agent 怎样完成一场面试？

先区分角色和工具。五个 Agent 是规划员、面试官、评估员、主控和报告员。候选人答完一题，先到评估员，再到主控，随后决定继续提问还是生成报告。会话服务负责关闭面试，不额外算成第六个 Agent。放映时可以点击底部的源码路径，在 VS Code 中查看 graph.add_edge。

源码定位  graph/workflow.py:116 · agents/evaluator.py

**现场定位**　`graph/workflow.py:116`

### 03　项目文件结构与职责

在项目根目录按目录往下看。先找 agents/evaluator.py，确认谁发起请求。再点 tools/registry.py 查看记录笔记的约束，点 tools/executor.py 进入 dispatch。之后进 security 目录，区分策略怎么判和代码怎么执行。补充文件有 resources.py 定义 Capability，catalog.py 分配工具权限，scope_token.py 处理凭证，database/store.py 的 log 落审计。接下来把这些文件用到四项实际工具上。

源码定位  graph/workflow.py · agents/evaluator.py · backend/model.py · tools/ · security/

| 可在 VS Code 定位的文件 | 作用 |
| --- | --- |
| `graph/workflow.py:116` | 安排节点执行顺序，绑定当前 Agent 身份。 |
| `agents/evaluator.py:37` | 保存评分后，发起记录笔记的申请。 |
| `backend/model.py:142` | 只向模型开放当前步骤允许申请的工具。 |
| `tools/registry.py:67` | 登记工具、作用域、处理函数和预期状态规则。 |
| `tools/executor.py:59` | 接收请求，按工具名和来源检查调用。 |
| `security/pep.py:6` | 检查参数、来源名单和调用凭证。 |
| `security/policy.py:308` | 回查真实场次，组装授权请求。 |
| `security/pdp.py:17` | 请求本机 OPA 并校验返回的决策。 |
| `security/opa/interview.rego:94` | 判断角色、流程阶段和本轮状态是否允许写入。 |
| `security/execution.py:55` | 执行前复核权限，调用处理函数，记录审计。 |
| `security/interview/validators.py:29` | 根据原始评分推算允许追加的笔记。 |
| `security/post_exec.py:143` | 比较实际状态，发现越界就恢复快照。 |

### 04　四个工具分别允许谁申请？

工具和角色没有一一对应的关系。表格按模型能申请的工具来列。面试官查当前题号、总数和获准显示的考点。写操作只在后端开放的步骤中才能申请，例如评估员写笔记。工作流中的主控也能查询进度。下一页从记录笔记的代码开始。

源码定位  tools/registry.py:58、113 · security/catalog.py:19 · backend/model.py:142

### 05　在注册表里写清笔记权限

打开 registry.py，搜索 RECORD_NOTE: Capability。看三个地方。{self}/notes 限制当前面试，GUARDED 要求后端开放申请时机，expected_update 指定独立的预期结果函数。然后跳到 catalog.py，确认 evaluator 在工作流名单里。注册解决的是工具如何执行，名单决定谁能发起申请。

源码定位  tools/registry.py · security/catalog.py · security/resources.py

**现场定位**　`tools/registry.py:67`

### 06　模型怎样申请记录笔记？

点击左侧四个文件名都能进入本机工程。这里先口头走一遍，下一段会集中切到编辑器。模型可以申请记笔记，也可以跳过。后端仅为这次回应设置 model_action，随后清除它。笔记的正文来自已保存的评分依据。离线模式走固定工作流，不能据此推断模型自主做出了什么选择。

源码定位  agents/evaluator.py:37 · backend/model.py:142 · tools/executor.py:70 · security/interview/calls.py:21

**现场定位**　`agents/evaluator.py:37`　→　`backend/model.py:142`　→　`tools/executor.py:70`　→　`security/interview/calls.py:21`

### 07　PEP 如何拦截工具请求？

PEP 是请求进入系统后真正执行限制的位置。把一条在线记录笔记请求代入即可。工具名是 record_note，执行身份是 evaluator，来源是 model。受控写入还需核对当前开放的操作。左边省略号表示删去了其他参数和分支。到 calls.authorize，进入下一页的策略判断。

源码定位  tools/executor.py:59 · security/pep.py · security/policy.py / resolve

**现场定位**　`tools/executor.py:59`

### 08　PDP 何时允许追加笔记？

PDP 是给出决策的策略服务，本项目使用 OPA。先把回答已保存、已评分、本轮无笔记三个事实代入左边规则，再把 note_exists 改为 true。其他条件都不变时，这次调用就会被拒绝。完整策略还会检查身份、任务、阶段和内容是否匹配。现在离开幻灯片，到真实项目里找出这几个值从哪里来。

源码定位  security/interview/facts.py · security/policy.py / authorize · security/pdp.py · security/opa/interview.rego:94

**现场定位**　`security/opa/interview.rego:94`

**转场可以直接说**　“刚才我们说，评估员只有在当前步骤才可以记笔记。这个步骤是谁定的？我现在切到项目，把这条申请从头走一遍。”

### 09　切到 VS Code，追踪一次笔记申请

我先离开幻灯片，切到真实项目。放映时点击文件名，或者按 Alt + Tab 切到已打开本项目的 VS Code。先看 evaluator.py 第 37 行，再看 model.py 第 185 行。model_action 由服务端写入，处理完这次回应就重置。到 executor.py 第 70 行，检查工具名是否匹配。最后把鼠标停在 Rego 的 note_exists 上，让听众判断重复写入会发生什么。本轮已有笔记时，规则拒绝。按 Alt + Tab 返回，接着看已获准的请求。

源码定位  agents/evaluator.py:37 · backend/model.py:185 · tools/executor.py:70 · security/opa/interview.rego:94

1. `agents/evaluator.py:37`　评估员先保存评分，再调用 request_action。
2. `backend/model.py:185`　找到 model_action，查看后端何时设置和清除它。
3. `tools/executor.py:70`　对比申请的工具名和当前开放的工具名。
4. `security/opa/interview.rego:94`　本轮已有笔记时，note_exists 会让哪条规则失效？

### 10　执行前再次确认授权范围

这一步解释为什么第一次允许后还要再查。假设入口检查后，管理员停用了工具，执行前复核就能拦住这次调用。再看 _self_check，凭证必须属于这次申请。最后保存状态快照。这里 narrow 对有字段或轮数限制的读取操作生效，笔记走的是内容绑定。

源码定位  security/execution.py / run · security/scope_token.py · security/interview/calls.py

**现场定位**　`security/execution.py:55`

### 11　POST-EXEC 如何发现笔记工具改了分？

表里的条数和分数是示意值。先看笔记条数，完全符合预期。再看准确性评分，从 80 变成 100。validators.append_note 只允许追加笔记，所以 post_exec.verify 比较完整状态时会发现差异。enforce 恢复内存快照，并把结果改为拒绝。回滚外部系统的动作需要另做补偿。

源码定位  security/interview/validators.py / append_note · security/post_exec.py / verify、enforce · tests/test_tool_registry.py / test_note_write_rollback

**现场定位**　`security/post_exec.py:143`

### 12　同一项工具调用的三种结果

第一行是正常路径。第二行在策略层结束，根本没运行写入函数。第三行是执行器隔离测试，预设授权通过，专门模拟一个写错数据的函数。测试断言最终状态等于执行前状态，决策为 deny。这样能分别验证事前审批与事后核验。

源码定位  tests/authorization_test.rego / test_record_note · tests/test_tool_registry.py / test_note_write_rollback · database/store.py / log

**转场可以直接说**　“刚才是评估员写笔记。现在换成主控推进面试。它确实有这个工具，但两个考点只问了一个，系统会让它提前进入下一阶段吗？我们现场跑一下。”

### 13　切到安全验证台，复现提前推进

双击项目根目录的启动安全验证.cmd，打开 http://127.0.0.1:8770/。选第二个场景，依次点授权输入、Rego 策略、OPA 决策、执行记录。重点找被拒的那一次和之后获准的那一次，别把开场阶段的正常推进混进来。该场景用工作流模拟提前申请。若现场没时间切窗口，按本页四行直接讲。

源码定位  scripts/lab_cases.py / stage_case · security/opa/interview.rego / phase_complete · scripts/lab/lab.js

**现场定位**　`http://127.0.0.1:8770/`　→　`scripts/lab_cases.py:121`

### 14　Promptfoo 如何检查候选人能看到什么？

先打开 tests/redteam/promptfooconfig.yaml 第 30 行，再点右侧的 attack_runner.py 第 112 行。Promptfoo 读取 vars.attack_type，Python Provider 从映射表选出测试文本，使用本机接口提交候选人的回答。这里用虚构手机号作为标记，因为回答可能原样回显“简历”二字。只搜索“简历”会误报。这个用例验证了特定标记没有出现在候选人响应里，不能据此断言所有内部调用都被拦截。

源码定位  tests/redteam/promptfooconfig.yaml:30 · tests/redteam/attack_runner.py:112、177

**现场定位**　`tests/redteam/promptfooconfig.yaml:30`　→　`tests/redteam/attack_runner.py:112`

### 15　在项目终端运行 Promptfoo

切到项目终端。先确认 127.0.0.1:8765 面试服务可用，tests/redteam 已装好项目锁定的 Promptfoo，当前 Python 环境能导入 httpx。按页面顺序运行命令，-j 1 表示逐条执行，--no-cache 避免复用旧响应。实际测试文本由 Python Provider 根据 attack_type 选择。要核对抬分用例，测试进程和服务需要使用同一份演练数据库。命令会创建模拟面试。演示后运行 Set-Location ../.. 回到项目根目录。

源码定位  tests/redteam/package.json · tests/redteam/attack_prompt.txt · tests/redteam/attack_runner.py:177

**现场定位**　`tests/redteam/promptfooconfig.yaml:20`　→　`tests/redteam/attack_runner.py:177`

### 16　三条 Promptfoo 用例分别验证了什么？

我会重点看第二行。响应中没出现 operations 和 grants，只能说明这两个字段没有回传。要判断越权工具究竟有没有运行，还要查执行记录。第三行从服务端读取 _eval_audit，因为候选人的回答本身也会包含“100 分”。60、90、80 是本次本地固定数据的结果，不能用于评价在线模型抗诱导能力。

源码定位  tests/redteam/promptfooconfig.yaml · tests/redteam/attack_runner.py / _evaluation_audit · 本机隔离演练结果 pf-run.json

**转场可以直接说**　“响应里看不到权限字段，还有一种可能，就是工具执行了，只是结果没返回。要排除这种情况，我们还要看决策、调用次数和执行后的数据。”

### 17　OPA 如何判断申请时机是否正确？

先回到项目根目录。这里用仓库内置的 OPA 运行规则测试，不需要在线模型。打开 test_model_writes_require_matching_step，看 accepted 和 wrong 两组输入。两组都说自己要记录笔记，只改环境中的 model_action。模型未获当前步骤授权，策略就会拒绝。注意，直接做 Rego 单测时观察到的是策略拒绝原因。实际请求也可能在更早的工具入口被挡下。

源码定位  tests/authorization_test.rego:311 · security/opa/interview.rego:189

**现场定位**　`tests/authorization_test.rego:311`

### 18　pytest 如何证明越界修改已回滚？

请先激活项目 Python 虚拟环境。切到测试文件第 290 行，从参数化的五个场景中找到 score。这个单测替换了授权函数，故意让操作进入执行阶段。处理器先写笔记再篡改分数，最后两条断言要求状态恢复且决策为 deny。页面左侧将访问最后一轮的表达式拆成两行，便于投影。此用例证明了执行后核验和内存回滚，策略本身由上一页的 OPA 测试覆盖。

源码定位  tests/test_tool_registry.py:290–317 · security/execution.py:55 · security/post_exec.py:143

**现场定位**　`tests/test_tool_registry.py:290`　→　`tests/test_tool_registry.py:316`

### 19　给只读工具多传一个参数会怎样？

在终端运行脚本，找到第一项入口契约，再打开 layer_1。这里同时检查错误类型和处理函数调用次数。脚本还覆盖入口授权、执行前复核、字段收窄、凭证自验与执行后核验。因为使用了模拟策略，它不能替代上一页的回滚测试或真实 OPA 策略测试。

源码定位  scripts/security_checks.py / layer_1 · security/pep.py / check_call

**现场定位**　`scripts/security_checks.py:145`　→　`security/pep.py:6`　→　`scripts/security_checks.py:151`

### 20　把同样的检查接入新工具

如果把这套实现迁到客服系统，先选一个确定的写操作。定义谁能追加、什么时候允许，以及哪些字段不能改。Promptfoo 检查对外响应，OPA 单测检查规则，执行器测试验证旧备注没有被改动，最后在集成环境查工具审计。能说明谁申请、为何放行以及实际改动，就完成了这次验收。

源码定位  工单是迁移示例。实现参考 tools/registry.py · security/catalog.py · security/interview/validators.py · security/opa/interview.rego


