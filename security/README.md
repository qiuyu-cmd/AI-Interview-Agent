# 权限模块接入指南

[工具入口](../tools/executor.py) 的 `dispatch()` 仅接受 `get_plan_state`、`record_note`、`advance_phase` 和 `end_interview`。模型按角色申请，三个写工具只在 [request_action](../backend/model.py) 对应步骤单独绑定。`model_action` 来自服务端节点上下文，PEP 和 OPA 都要校验。模型只能提交空参数。读取历史、保存回答等十项业务由 [backend/operations.py](../backend/operations.py) 的函数直接完成。两条路径共享 [execution.py](execution.py) 的权限、凭证、核验及审计逻辑。HTTP 入口在 [backend/api.py](../backend/api.py) 的 `browser()`，节点入口在 [views.py](views.py) 的 `project()`。

## 一次正式工具调用经过哪些文件

```mermaid
sequenceDiagram
    participant A as Agent 或工作流
    participant E as tools/executor.py
    participant X as security/execution.py
    participant P as security/policy.py
    participant O as pdp.py 与本地 OPA
    participant B as 已注册的处理函数
    participant V as post_exec.py
    A->>E: invoke 或 dispatch，传入操作名和调用来源
    E->>E: pep.check_call 与 calls.normalize_payload
    E->>P: 绑定节点，申请授权
    P->>O: 会话、工具、资源、环境和委托链
    O-->>P: 决策、版本、原因与读取范围
    P-->>E: 校验后的决策与调用凭证
    E->>E: pep.check_access 检查本地名单
    E->>X: run 传入正式工具处理函数
    X->>P: 执行前再次授权
    P->>O: 用当前事实重新请求决策
    O-->>P: 当前决策
    P-->>X: 最新授权范围
    X->>X: 收窄范围，核对凭证，保存快照
    X->>B: 可信状态和参数副本
    B-->>X: 返回值与状态变化
    X->>V: 快照、实际状态、权限规则、原始参数
    V-->>X: 通过或回滚并抛出异常
    X-->>E: 经核验的结果或异常
    E-->>A: 合规结果或异常
```

图中展开了授权成功的分支。任一次授权被拒绝都会停止调用，工具执行记录由 [database/store.py](../database/store.py) 的 `log()` 写入。

| 开发任务 | 先打开 | 关注点 |
|---|---|---|
| PEP 入口和执行前检查 | [pep.py](pep.py)、[context.py](context.py) | 调用结构、来源、凭证、运行时绑定。上下文独立定义，业务处理器可以直接读取当前节点 |
| PDP 通信 | [pdp.py](pdp.py) | 发出 HTTP 请求，校验响应结构和策略版本，异常时拒绝 |
| 面试授权 | [policy.py](policy.py)、[interview/facts.py](interview/facts.py)、[interview.rego](opa/interview.rego) | 回查资源、构造事实、执行策略。Python 的 VERSION 与 Rego 的 version 必须一致 |
| 业务参数和读取权限 | [interview/calls.py](interview/calls.py)、[fields.py](fields.py) | 校验笔记参数、合并两次授权范围、核对字段 |
| POST-EXEC | [post_exec.py](post_exec.py)、[interview/validators.py](interview/validators.py) | 前者管理快照、比较与回滚，后者计算各项操作允许产生的状态 |
| 读取结果与模型输入 | [model_inputs.py](model_inputs.py)、[backend/model.py](../backend/model.py) | 按真实记录复核读取结果，在发送模型请求前再对照快照 |

## 如何接入普通业务函数

以 `operations.save_answer(state, payload)` 为例。工作流在 `session_service` 的上下文中直接调用该函数。它通过 `execution.business()` 核对绑定身份和 [BUSINESS_ACCESS](interview/permissions.py)，由 OPA 的 `business_access` 审批。`BUSINESS_RULES` 仅保存权限和数据约束，不存放可执行的处理器。接入同类业务时，无需改工具注册表或 WORKFLOW。

## 新增正式工具时改哪些文件

1. 在 [tools/registry.py](../tools/registry.py) 注册正式工具。用 [Capability](resources.py) 指定 scope、资源、来源、副作用和 handler。
2. 更新 [catalog.py](catalog.py) 的工作流权限及 Rego 的对应名单。模型自主调用需要单独配置 TOOLS。需要阶段条件时，在 [facts.py](interview/facts.py) 构造可信事实。发布新任务时核对冻结的 grants。
3. **写操作**在 [validators.py](interview/validators.py) 增加纯函数，挂到能力的 `expected_update`。用快照与原始参数返回完整预期状态，禁止修改快照，返回 None 表示拒绝。已启用的写操作漏配规则会在目录自检时失败。默认禁止返回数据，导出类操作另配 `validate_result`，只有返回 True 才通过。内存回滚无法撤回外部操作，外部副作用还需注册补偿。
4. **读操作**在 [model_inputs.py](model_inputs.py) 补充返回值核对。需要字段或轮数限制时，同步更新 Rego、[fields.py](fields.py) 与 [calls.py](interview/calls.py)。在 Agent 端通过 `invoke()` 调用。
5. 跑[开发与验证](../README.md#开发与验证)。[test_custom_write_rule](../tests/test_tool_registry.py) 演示如何注册一项测试写操作并验证越界回滚，它隔离了策略调用。完整策略验证另见 [authorization_test.rego](../tests/authorization_test.rego)。

以记录面试笔记为例，[registry.py](../tools/registry.py) 将 `_record_note` 和 `validators.append_note` 绑定在同一个声明中。前者执行追加，后者从原始评分重建唯一允许的笔记。处理器若同时修改已有评分，通用核验器会拒绝并恢复快照。新增同类规则无需改执行器的分支。

## 相关模块

| 文件 | 用途 | 关键内容 |
|---|---|---|
| `catalog.py` | 权限目录与启动自检 | `WORKFLOW` 只分配正式工具。`PERMISSIONS` 与 `GRANTS` 汇总任务范围和审计所需的权限信息。`validate_catalog()` 在导入时校验 scope 唯一、资源范围、副作用、字段契约、预期状态函数与启用状态 |
| `resources.py` | 资源与权限元数据模型 | `ResourceKind` 业务对象枚举；`SideEffect` 副作用等级；`Origin` 调用来源限制；`SCOPE_PATTERNS` 合法资源范围；`Resource`（含 `matches()`）与 `Capability` 数据类 |
| `scope_token.py` | 单次工具调用授权凭证 | `binding()` 从可信上下文重建调用绑定；`issue()` 签发带 HMAC-SHA256 签名、60 秒过期的 token；`verify()` 验签与验过期（fail-closed）；`invocation_id` 防止伪造调用 ID |
| `agent_identity.py` | Agent 工作负载身份 | 与登录用户身份分离；`issue()`/`verify()` 签发校验短期签名凭证；`consume()` 原子消费 `jti` 防重放；`derive()` 从根凭证派生节点凭证；常量定义 audience/issuer/TTL |
| `fields.py` | 字段级授权校验与投影 | `HISTORY_LIMITS`/`HISTORY_FIELDS` 历史读取上限与字段；`SCORE_FIELDS`/`REPORT_FIELDS` 评分可见字段；`valid_history_grant()`/`valid_fields()` 校验 PDP 返回的字段授权；`project_evaluation()` 只提取授权字段并校验类型 |
| `views.py` | 图节点最小视图投影 | `VIEW_FIELDS`/`OUTPUT_FIELDS` 各节点可读可写白名单；`project()` 先过节点级授权再裁剪视图，只按授权取追问建议；`merge()` 只回写允许字段 |
| `model_inputs.py` | 模型输入约束与读取结果核对 | `CONFIG_KEYS`/`PLANNER_READS` 模型可见配置映射；`start_context()` 固定本次节点允许的输入快照；`check_read()` 校验工具返回（拒绝额外字段、超量历史、替换记录）并登记到模型输入快照 |
| `provenance.py` | 数据溯源标记 | `stamp()` 给写入 state 的数据标记 `external`/`internal` 来源；`audit()` 汇总不可信外部内容数量，供上层感知上下文投毒风险（不拦截、不修改数据） |
| `opa/interview.rego` | OPA 权限策略本体 | `interview.v12`：校验会话与角色权限、工具白名单与契约、调用链有向边、Agent 身份、阶段/时间/资源约束、失败预算与上下文字数限制，并返回 `allowed_fields`、`history_limit` 字段级授权 |
| `opa/server.rego` | 本地 OPA 服务自身鉴权 | `system.authz` 仅放行 `POST /v1/data/interview/decision` 与 `GET /health` |
