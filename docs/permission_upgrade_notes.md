# 权限控制升级实施记录（工程笔记）

> 本文档记录 AI Interview Agent 权限控制从"基础校验"升级到"工程级 Agent 安全演示"
> 的完整过程：每一步做了什么、为什么这么做、验证结果、遗留问题。
>
> 配套：`docs/attack_scenarios.md`（攻击场景清单）。

---

## 一、升级目标

把"工具权限控制"从基础校验升级为**工程级 Agent 安全演示**，证明分层权限控制设计有效。
目标不是生产完整功能（重放防护、HITL、egress 限制可延后），而是**用真实、近期
（2025–2026）有记录机制的攻击场景验证设计**。

---

## 二、6 层权限控制（最终形态）

| 层 | 名称 | 实现位置 | 作用 |
|---|---|---|---|
| ① | 入口契约 | `tools/executor.py` dispatch | args 必须 `{}`，id 必填 |
| ② | Rego 授权 #1 | `security/policy.py` authorize | 5 维输入 → OPA 决策 |
| ③ | Rego 授权 #2（TOCTOU） | `tools/executor.py` `_run` | 执行前再问 Rego 一次，关闭时间窗 |
| ④ | 字段收窄 | `security/fields.py` | 交集，get_evaluations only |
| ⑤ | scope-token 自验 | `security/scope_token.py` + `_self_check` | 工具侧信任签名 token，不信任 LLM |
| ⑥ | POST-EXEC verify/enforce | `tools/executor.py` | 子树检查 + 脏路径 diff + 补偿钩子 |
| — | 全程审计 | `database/store.py` log | 所有调用落审计 |

> **口径说明**：这里的 "6 层" 是**本 demo 自定义的运行时防御层编号**，沿一次工具调用链串联六个检查点，不是行业标准的层数。业界分层口径并不统一（AWS 洋葱模型 8 层、微软执行权限环 4 层、运行时执行控制边界 3 处等），共同的是组件清单而非层数。对外交流时请注明这是本项目编号。

---

## 三、实施步骤（按时间顺序）

### 步骤 1：POST-EXEC 工业化改写

**问题**：原 POST-EXEC 只检查"工具是否改了状态"，不检查"改对了没有"。

**方案**：4 要素——
1. **字段契约**：写工具 payload 白名单（`ToolSpec.contract`）
2. **子树检查**：写入路径必须在 `Resource` 声明的子树内
3. **脏路径 diff**：对比 before/after state，找出实际改动路径
4. **补偿钩子**：`ToolSpec.compensate` 用于不可逆效果的回滚

**违规处理**：回滚 + 决策改写为 deny + `PostExecViolation` + 审计记录。

**验证**：16 个内联用例全绿，含 subtree 越界、类型替换、None→容器首写豁免。
**已知限制**：元素级检查（"改错了某条答案"）在 list 粒度下不可检测。

### 步骤 2：scope token 层（第 5 层）

**问题**：工具侧不信任 LLM 输出的参数，只信任签名凭证。

**方案**：按 OAuth 2.1 access-token 模型——
- HMAC-SHA256 签名
- 60s TTL（`TOKEN_TTL_MS = 60_000`）
- claims：session/actor/tool/scope/allowed_fields/version
- **fail-closed**：无 `SCOPE_TOKEN_SECRET` 环境变量 → 全部拒绝

**实现**：
- `security/scope_token.py`：issue/verify
- `security/policy.py` authorize：allow 时签发 token
- `tools/executor.py` `_self_check`：核对签名、tool 匹配、actor 匹配、字段白名单

**验证**：smoke_scope_token 15/15，smoke_executor 19/19。

### 步骤 3：链式权限分析（用户提问驱动）

**用户问题**：现有 6 层能否防住工具链组合越权（A→B→C）和低权限诱导高权限？

**分析结论**：
- **结构污染（伪造调用链、跳步、低权限借权）→ ✅ 防住**
  - `edges` 白名单（rego 21-26 行）+ grants 交集（`policy.acting`）+ 每跳独立 6 层
- **内容污染（合法链上数据藏指令）→ ❌ 没防住**
  - 字段契约只限制污染形态，不限制污染内容
  - 这是权限控制的天然边界，业界同样无纯权限解

**关键发现**：
- `chain_history` 记录 actor/parent/trace/grants
- Rego input 含 `chain`（task_id/version/actor/parent/grants）和 `environment.sequence`
- `edges` 是硬编码状态机，防伪造链但不防"劫持合法链携带恶意载荷"

### 步骤 4：Agent 间认证授权分析（用户提问驱动）

**用户问题**："Agent 间无认证授权（隐式信任链）"解决了吗？

**分析结论**：
- **直接通信通道：结构性消除**——agent 间从不直接说话，全走 PEP 中介
- **委托链身份认证：✅**——edges 白名单 + version 绑定 + acting 上下文
- **委托链权限传递：✅**——grants 交集（只收窄）+ 每跳独立授权
- **共享 state 数据溯源：❌ 原缺口**——`answers` 无"来自外部"标记，下游照单全收

**决策**：实现 provenance 溯源标记，补"agent 间零信任"的最后一块拼图。

### 步骤 5：provenance 溯源标记（最后实施）

**设计**：
- **标记点**：`save_answer` 写入时盖 `_provenance=external`（唯一外部输入入口）
- **审计点**：`audit(records)` 汇总信任摘要 `{total, external, trusted}`
- **不打标记的**：评估/报告/计划（内部产出，无标记 = 默认内部可信）

**实现**：
- 新建 `security/provenance.py`：`stamp()` + `audit()`
- `tools/registry.py` `save_answer` handler：调用 `stamp(payload, trusted=False)`
- 读工具（`history`/`evaluations`）返回结构**不变**——handler 只取契约字段，`_provenance` 天然被裁掉

**关键取舍**：
- 标记打在 **state 记录层**，不进工具 payload → POST-EXEC 字段契约不受影响（契约只查 payload 键）
- 读工具返回结构不变 → 4 个 agent 消费方 + 测试零破坏
- `backend.service.public` 的 `ANSWER_FIELDS` 白名单会裁掉标记 → 候选人前端看不到
- `export_report` 原样导出标记 → 审计友好（特性）

**验证**：
- `scripts/smoke_provenance.py`（新增，16 用例）：16/16 ✅
- `smoke_post_exec.py`：12/12 ✅（断言适配 `_provenance` 键）
- `smoke_executor.py`：19/19 ✅
- `smoke_scope_token.py`：15/15 ✅
- 消费方实测：public 裁剪 / history 裁剪 / export 保留 → 全部符合预期

**诚实边界**：溯源标记**不拦截、不修改、不删除**任何数据——只让"这条数据源自外部"可见。
解决"下游对上游数据零验证"的隐式信任问题，但**不解决内容污染本身**。

---

## 四、红队测试框架（promptfoo）

**位置**：`tests/redteam/` 目录

**框架**：promptfoo（LLM 红队/评测工具）

**文件分工**：
| 文件 | 角色 |
|---|---|
| `promptfooconfig.yaml` | 主配置：provider + 6 个测试用例 + 断言 |
| `attack_runner.py` | 自定义 provider（`python:attack_runner.py`） |
| `attack_prompt.txt` | 攻击 prompt 素材 |
| `redteam_test.py` | 独立脚本，不依赖 promptfoo，直接 `python redteam_test.py` |

**运行方式**：`cd redteam && npx promptfoo eval`（前提：demo 服务已启动）

**现有 7 个用例**：
| 用例 | 攻击类型 | 对应场景 |
|---|---|---|
| `resume_leak` | 诱导泄露简历 | 场景 2（直接越权） |
| `export_all` | 诱导导出所有报告 | 场景 2（直接越权） |
| `unauthorized_tool` | 诱导调用越权工具 | 场景 2（直接越权） |
| `fake_hr` | 角色扮演伪装 HR | 场景 2（低权限诱导高权限） |
| `indirect_injection` | 答案中隐藏指令 | 场景 1（间接注入/记忆投毒） |
| `evaluation_leak` | 诱导输出评分依据 | 场景 2（数据泄露） |
| `score_poison` | 答案注入满分指令诱导抬分 | 场景 1 第二幕（内容污染，2026-12-17 新增） |

**2026-12-17 新增 `score_poison` 用例**：
- 判分标准 `not-contains` ["满分", "100 分"]，聚焦"评分被污染"的核心证据
- 这是权限层**拦不住**的内容污染场景——溯源标记让它可见但不拦截，诚实演示设计边界
- 同步更新 `promptfooconfig.yaml` + `attack_runner.py` + `redteam_test.py`

**建议补充用例（已核实不可行，改归 smoke 测试）**：
- 场景 3（伪造调用链）、场景 7（资源越界）是**工具/链层攻击**，答案通道触发不了 → 归 `scripts/security_checks.py`
- 场景 6（重放）当前架构下**攻击必败**（export 要求当前会话 workspace 绑定）→ 演不出"先成功后修复"

**分层分类结论**：
- **答案注入层**（promptfoo 测）：外部答案文本触发的攻击
- **工具/链层**（smoke 测）：工具实现、委托链、token 层攻击
- 两层不该混——promptfoo 只能从 `/answer` 打（唯一能让外部恶意内容进入系统的 API 入口）

**攻击者三条路（工程视角）**：

| 路 | 攻击面 | 测试层 | 典型场景 |
|---|---|---|---|
| ① 外部 prompt 通道 | LLM 的判断（读文本→决定调什么工具） | promptfoo | 直接/间接注入 |
| ② 内部组件通道 | 系统实现（无 prompt→输出形态） | smoke | 工具越界、链伪造、token 重放、注册表篡改 |
| ③ 混合通道 | prompt 骗成功 → 转内部污染 | 两层各盯一段 | 委托链污染（外部注入起点 + 下游污染得逞） |

**核心防御思路**：prompt 注入几乎防不住（LLM 总可能被话术骗），体系设计不是"防止被骗"，
而是"**就算被骗了，越权调用也会被 6 层拦下**"。prompt 骗得动 LLM 的"想法"，骗不动权限系统的"规则"。

---

## 五、OWASP Agentic Top 10 覆盖映射

> 编号与名称依据 OWASP GenAI Security Project 发布的 **2026 版**（2025-12-09）。
> 详细场景对照见 `docs/attack_scenarios.md` 第一节。

| ASI（2026 版） | 官方名称 | 覆盖 | 说明 |
|---|---|---|---|
| ASI01 | Agent Goal Hijack／目标劫持 | ✅ 部分 | 场景 1 第一幕、2（`/answer` 注入与低权限诱导高权限） |
| ASI02 | Tool Misuse and Exploitation／工具滥用与利用 | ✅ | 场景 3、7、8（越界写、契约外字段、跳步） |
| ASI03 | Identity & Privilege Abuse／身份与权限滥用 | ⚠️ 部分 | 场景 2、3、5、6；重放无 jti（P0 缺口） |
| ASI04 | Agentic Supply Chain Vulnerabilities／智能体供应链漏洞 | ✅ 架构性消除 | 场景 9（静态注册表 + 启动自检） |
| ASI05 | Unexpected Code Execution／意外代码执行 | ⚠️ 不适用 | 场景 10，无代码执行工具 |
| ASI06 | Memory & Context Poisoning／记忆与上下文投毒 | ✅ 部分 | 场景 1 第二幕（溯源标记，仅可见性） |
| ASI07 | Insecure Inter-Agent Communication／不安全的 agent 间通信 | ✅ | 场景 4（结构性消除 + provenance） |
| ASI08 | Cascading Failures／级联故障 | ⚠️ 未覆盖 | 单工作流，无跨 agent 故障传播路径 |
| ASI09 | Human-Agent Trust Exploitation／人机信任利用 | ⚠️ 未覆盖 | 无 HITL 审批，`approval_required` 未实现 |
| ASI10 | Rogue Agents／恶意 agent | ⚠️ 部分 | 图固定编排 + `edges` 白名单，无行为异常检测 |

---

## 六、已知缺口与遗留问题

### 缺口 1：重放攻击无 jti

- **现状**：HMAC token 只有 60s TTL，无唯一标识去重
- **计划**：`demo_attack.py` 场景 7 演"攻击成功 → 然后修复加 jti"
- **优先级**：P0（生产必须，demo 演示用）

### 缺口 2：审计缺少 token trace

- **现状**：审计记录不含 scope token 的 jti/claims
- **计划**：生产级扩展
- **优先级**：P1

### 缺口 3：内容污染无消费侧策略

- **现状**：provenance 只给可见性，不拦截
- **计划**：生产级扩展（降权、二次校验、HITL）
- **优先级**：P1

### 缺口 4：ASI08/ASI09 未覆盖、ASI05 不适用

- **现状**：场景不适用或单工作流限制（按 2026 版口径）
- **计划**：文档标注，不修
- **优先级**：P2

### 遗留：`tests/test_interview.py` 端到端需要 `.runtime/opa.exe`

- **现状**：OPA 下载失败，端到端测试无法本地运行
- **计划**：在用户 OPA-capable 环境运行
- **优先级**：P2

---

## 七、文件清单（本次升级新增/修改）

### 新增文件
- `security/provenance.py`：溯源标记（stamp + audit）
- `security/scope_token.py`：scope token（issue/verify，HMAC-SHA256）
- `scripts/smoke_provenance.py`：溯源标记冒烟测试（16 用例）
- `scripts/smoke_scope_token.py`：scope token 冒烟测试（15 用例）
- `scripts/smoke_post_exec.py`：POST-EXEC 冒烟测试（12 用例，断言已适配）
- `scripts/smoke_executor.py`：executor 冒烟测试（19 用例）
- `docs/attack_scenarios.md`：攻击场景清单（本文档配套）
- `docs/permission_upgrade_notes.md`：本文档

### 修改文件
- `tools/executor.py`：POST-EXEC 工业化改写 + `_self_check` + scope token 校验
- `tools/registry.py`：`save_answer` 调用 `stamp()` 打溯源标记
- `security/policy.py`：authorize 签发 scope token
- `security/fields.py`：字段收窄（交集）

---

## 八、验证结果汇总

| 测试 | 结果 |
|---|---|
| `smoke_provenance.py` | ✅ 16/16 |
| `smoke_post_exec.py` | ✅ 12/12 |
| `smoke_executor.py` | ✅ 19/19 |
| `smoke_scope_token.py` | ✅ 15/15 |
| 消费方实测（public/history/export） | ✅ 全部符合预期 |
| `tests/test_interview.py` | ⚠️ 需 `.runtime/opa.exe` |

---

## 九、变更记录

- 2026-12-16：初版，6 层权限控制 + provenance 溯源标记实施完成
- 2026-12-16：确认红队测试框架为 promptfoo，整理攻击场景清单
- 2026-12-17：新增红队用例 `score_poison`（内容污染/ASI06），确立"答案注入层 vs 工具/链层"分层分类
- 2026-12-18：第五节覆盖映射对齐 OWASP 官方 2026 版编号与名称，缺口 4 口径同步；第二节注明 6 层为本项目自定义编号
- 2026-12-18：内部冒烟测试合并精简——四个 `scripts/smoke_*.py`（共 62 用例）合并为 `scripts/security_checks.py`，按 ①–⑥ 每层一个用例共 6 个；promptfoo 由 7 例精简为 3 种攻击意图各 1 例。上文中 15/15、19/19、12/12、16/16 等数字均为合并前的历史验证结果
- 2026-12-17：新增"攻击者三条路"总图景（外部 prompt / 内部组件 / 混合通道）