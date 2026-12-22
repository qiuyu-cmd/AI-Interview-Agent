# security/ 目录说明

本目录是权限控制的核心库：策略决策、权限目录、签名凭证、字段投影与数据溯源。
实际拦截点还在 `backend/api.py`（HTTP PEP）、`backend/auth.py`（身份认证）和
`tools/executor.py`（工具 PEP），本目录提供它们调用的策略与校验能力。

## 文件一览

| 文件 | 用途 | 关键内容 |
|---|---|---|
| `__init__.py` | 包标记 | 声明本目录为 `security` 包 |
| `policy.py` | PDP 客户端与授权主流程 | `decide()` 调本地 OPA 并 fail-closed；`authorize()` 组装五维策略输入；`api_check()` 供 HTTP 中间件鉴权；`ready()` 探测 PDP；`execution()`/`acting()` 建立根与节点执行上下文、委托链；`resolve()` 校验节点绑定与 agent 凭证；`task_scopes()`/`fingerprint()`/`report_version()` 冻结权限与版本绑定；`disabled()` 读取 HR 禁用开关 |
| `catalog.py` | 权限目录与启动自检 | 合并模型工具 `REGISTRY` 与内部操作 `OPERATIONS` 为 `CAPABILITIES`；`WORKFLOW`/`GRANTS` 定义各执行身份可调用的能力；`validate_catalog()` 在导入时校验 scope 唯一、资源范围、副作用、字段契约与启用状态 |
| `resources.py` | 资源与权限元数据模型 | `ResourceKind` 业务对象枚举；`SideEffect` 副作用等级；`Origin` 调用来源限制；`SCOPE_PATTERNS` 合法资源范围；`Resource`（含 `matches()`）与 `Capability` 数据类 |
| `scope_token.py` | 单次工具调用授权凭证 | `binding()` 从可信上下文重建调用绑定；`issue()` 签发带 HMAC-SHA256 签名、60 秒过期的 token；`verify()` 验签与验过期（fail-closed）；`invocation_id` 防止伪造调用 ID |
| `agent_identity.py` | Agent 工作负载身份 | 与登录用户身份分离；`issue()`/`verify()` 签发校验短期签名凭证；`consume()` 原子消费 `jti` 防重放；`derive()` 从根凭证派生节点凭证；常量定义 audience/issuer/TTL |
| `fields.py` | 字段级授权校验与投影 | `HISTORY_LIMITS`/`HISTORY_FIELDS` 历史读取上限与字段；`SCORE_FIELDS`/`REPORT_FIELDS` 评分可见字段；`valid_history_grant()`/`valid_fields()` 校验 PDP 返回的字段授权；`project_evaluation()` 只提取授权字段并校验类型 |
| `views.py` | 图节点最小视图投影 | `VIEW_FIELDS`/`OUTPUT_FIELDS` 各节点可读可写白名单；`project()` 先过节点级授权再裁剪视图，只按授权取追问建议；`merge()` 只回写允许字段 |
| `model_inputs.py` | 模型输入约束与读取结果核对 | `CONFIG_KEYS`/`PLANNER_READS` 模型可见配置映射；`start_context()` 固定本次节点允许的输入快照；`check_read()` 校验工具返回（拒绝额外字段、超量历史、替换记录）并登记到模型输入快照 |
| `provenance.py` | 数据溯源标记 | `stamp()` 给写入 state 的数据标记 `external`/`internal` 来源；`audit()` 汇总不可信外部内容数量，供上层感知上下文投毒风险（不拦截、不修改数据） |
| `opa/interview.rego` | OPA 权限策略本体 | `interview.v11`：校验会话与角色权限、工具白名单与契约、调用链有向边、Agent 身份、阶段/时间/资源约束、失败预算与上下文字数限制，并返回 `allowed_fields`、`history_limit` 字段级授权 |
| `opa/server.rego` | 本地 OPA 服务自身鉴权 | `system.authz` 仅放行 `POST /v1/data/interview/decision` 与 `GET /health` |

## 调用关系简图

```
backend/api.py ──api_check()──> policy.decide() ──HTTP──> 本地 OPA (opa/interview.rego)
     │                                                  ▲
     └─ 注入 principal ──> graph/workflow.py            │
                              │ execution() / acting()  │
                              ▼                          │
                       tools/executor.py ──authorize()───┘
                              │  ├─ scope_token 签发/验签
                              │  ├─ agent_identity 签发/验签
                              │  ├─ fields / model_inputs 字段授权核对
                              │  └─ provenance 来源标记与审计
                              ▼
                       业务 handler（backend/operations.py / tools/registry.py）
```

注意：`opa/interview.rego` 顶部的 `version` 必须与 `security/policy.py` 中的
`VERSION` 保持一致，否则 PDP 响应会被视为故障并拒绝。
