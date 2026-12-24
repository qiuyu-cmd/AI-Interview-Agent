# 回声面试｜Agent 工具权限控制实战

## 讲解思路

建议用 12 分钟。开场提出“允许记笔记，如何防止改分”。先交代四个工具的边界，再跟着 record_note 看注册、申请、拦截、决策、执行和回滚。最后用推进阶段做对照实验，换一个工单场景总结接入步骤。

只剩 5 分钟时讲第 1、2、5、8、10、11 页。现场可提前打开 tools/registry.py、tools/executor.py、security/opa/interview.rego 和 security/execution.py。

## 1　Agent 工具权限控制实战（30 秒）

假设你要给面试评估员加一个功能。它可以申请记录一条笔记，但不能自己编造笔记内容，也不能顺手改分。今天我们沿着这次调用，看看在哪些文件里配权限，在哪里执行检查，最后怎样证明限制生效。

**源码定位**　agents/evaluator.py · tools/registry.py

## 2　四个工具各自能做什么？（1 分钟）

先看第一行。面试官查进度时，拿到的是当前题号、总数和允许显示的当前考点。再看下面三个写操作，模型只能在对应节点申请。以记录笔记为例，模型能选择是否记录，写什么由后端根据评分依据决定。

**源码定位**　tools/registry.py · backend/model.py · graph/workflow.py

## 3　在注册表里写清笔记权限（1 分钟）

打开 registry.py，搜索 RECORD_NOTE: Capability。重点看高亮的三行。第一行限制当前面试，第二行要求后端开放申请时机，第三行指定独立的预期结果函数。然后跳到 catalog.py，确认 evaluator 在工作流名单里。注册解决的是工具如何执行，名单决定谁能发起申请。

**源码定位**　tools/registry.py · security/catalog.py · security/resources.py

## 4　模型怎样申请记录笔记？（1 分钟）

我在 evaluator.py 里先保存评分，然后看 request_action。后端只发送固定提示和布尔信息，让模型决定是否记笔记。它如果申请，服务端就在处理这一次回应时临时设置 model_action，结束后立即恢复上下文。本地演练则由工作流直接调用 invoke，不能把本地过程说成在线模型的自主选择。

**源码定位**　agents/evaluator.py · backend/model.py / request_action · security/interview/calls.py

## 5　PEP 在 dispatch 拦截工具请求（1 分钟）

在 tools/executor.py 的 dispatch 打断点，依次看 name、actor 和 source。在线记笔记时应该分别是 record_note、evaluator 和 model。工作流发起时 source 是 workflow。受控写操作还要核对前一页的 model_action。到 calls.authorize 这一步，请求就交给策略服务了。

**源码定位**　tools/executor.py / dispatch · security/pep.py · security/policy.py / resolve

## 6　PDP 用哪些事实批准这次写入？（1 分 20 秒）

打开 security/interview/facts.py，看服务端怎样从当前记录得出这三个布尔值。再打开 Rego 搜索 stage_allowed。这是阶段判断的一段，完整策略还会查身份、来源、委托和笔记内容是否匹配评分依据。OPA 只需要相关元数据，不接收笔记正文。决策回到 Python 后还会核对策略版本。

**源码定位**　security/interview/facts.py · security/policy.py / authorize · security/pdp.py · security/opa/interview.rego

## 7　执行前再次确认授权范围（1 分钟）

这一步解释为什么第一次允许后还要再查。假设入口检查后，管理员停用了工具，执行前复核就能拦住这次调用。再看 _self_check，凭证必须属于这次申请。最后保存状态快照。这里 narrow 对有字段或轮数限制的读取操作生效，笔记走的是内容绑定。

**源码定位**　security/execution.py / run · security/scope_token.py · security/interview/calls.py

## 8　POST-EXEC 如何发现笔记工具改了分？（1 分 20 秒）

表里的条数和分数是示意值。先看笔记条数，完全符合预期。再看准确性评分，从 80 变成 100。validators.append_note 只允许追加笔记，所以 post_exec.verify 比较完整状态时会发现差异。enforce 恢复内存快照，并把结果改为拒绝。回滚外部系统的动作需要另做补偿。

**源码定位**　security/interview/validators.py / append_note · security/post_exec.py / verify、enforce · tests/test_tool_registry.py / test_note_write_rollback

## 9　同一项工具调用的三种结果（1 分钟）

第一行是正常路径。第二行在策略层结束，根本没运行写入函数。第三行是执行器隔离测试，预设授权通过，专门模拟一个写错数据的函数。测试断言最终状态等于执行前状态，决策为 deny。这样能分别验证事前审批与事后核验。

**源码定位**　tests/authorization_test.rego / test_record_note · tests/test_tool_registry.py / test_note_write_rollback · database/store.py / log

## 10　只完成一个考点，能推进阶段吗？（1 分 30 秒）

双击项目根目录的启动安全验证.cmd，打开 http://127.0.0.1:8770/。选第二个场景，依次点授权输入、Rego 策略、OPA 决策、执行记录。重点找被拒的那一次和之后获准的那一次，别把开场阶段的正常推进混进来。该场景用工作流模拟提前申请。若现场没时间切窗口，按本页四行直接讲。

**源码定位**　scripts/lab_cases.py / stage_case · security/opa/interview.rego / phase_complete · scripts/lab/lab.js

## 11　给新工具接入权限控制（1 分钟）

最后把这套做法换到自己的项目。工单备注是迁移示例。新增时需要指定哪些角色能申请、服务端提供哪些事实、执行后允许哪些变化。工单写入数据库时，在事务提交前完成核验。公共执行器可以沿用，新业务只补自己的规则和测试。

**源码定位**　迁移示例。参照 tools/registry.py · security/catalog.py · security/interview/validators.py · security/opa/interview.rego

