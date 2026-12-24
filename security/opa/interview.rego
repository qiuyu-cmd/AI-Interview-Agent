# 面试权限策略本体（OPA/Rego PDP）。
# 校验 API 会话权限、节点执行、工具调用、委托链、Agent 身份、阶段/时间约束，
# 并返回字段级授权（allowed_fields / history_limit）。
# 版本号必须与 security/policy.py 的 VERSION 保持一致。
package interview

version := "interview.v12"

# Candidate initiates the task. Its internal agent grants are not user API rights.
rights := {
	"candidate": {"interview.take"},
	"hr": {"hiring.manage", "report.export", "policy.manage", "audit.read"},
}

# 模型工具白名单与业务操作分开，不能用工作流权限替模型发起调用。
model_tools := {
	"interviewer": {"get_plan_state"},
	"evaluator": {"record_note"},
	"supervisor": {"advance_phase"},
	"session_service": {"end_interview"},
}

workflow := {
	"planner": set(),
	"interviewer": {"get_plan_state"},
	"evaluator": {"record_note"},
	"supervisor": {"advance_phase", "get_plan_state"},
	"reporter": set(),
	"session_service": {"end_interview"},
	"guardrail_observer": set(),
	"vision_observer": set(),
}

# 后端函数沿用工作流身份与授权协议，不进入工具白名单。
business_access := {
	"planner": {"get_candidate_profile", "get_resume", "get_job_description", "save_interview_plan"},
	"interviewer": {"get_interview_history"},
	"evaluator": {"get_interview_history", "save_evaluation"},
	"supervisor": {"get_interview_history"},
	"reporter": {"get_interview_history", "get_evaluations", "generate_report"},
	"session_service": {"save_answer", "export_report"},
	"guardrail_observer": set(),
	"vision_observer": set(),
}

# 正式工具必须同时匹配注册表契约、调用身份、来源和阶段。
tool_contracts := {
	"get_plan_state": ["plan.read", "interview_plan", "none"],
	"record_note": ["note.write", "interview_note", "internal"],
	"advance_phase": ["phase.advance", "interview_phase", "internal"],
	"end_interview": ["interview.end", "interview_session", "internal"],
}

successors := {
	"opening": "experience",
	"experience": "skills",
	"skills": "behavioral",
	"behavioral": "qa",
	"qa": "closing",
}

core_phases := {"experience", "skills", "behavioral"}

scored_phase if e.phase in core_phases

scored_phase if e.phase == "quick"

# 仅可读取当前考点。允许主控刚推进后由面试官在同轮读取下一阶段。
stage_allowed if {
	t.name == "get_plan_state"
	scored_phase
	e.phase == e.stored_phase
}

stage_allowed if {
	t.name == "get_plan_state"
	t.actor == "interviewer"
	c.event == "answer"
	e.phase in core_phases
	e.phase == successors[e.stored_phase]
}

# 当前场次的唯一追加位置由运行时给出。笔记正文不进入策略输入。
valid_note if {
	c.interview_id == r.id
	r.note.turn == e.turn + 1
	r.note.topic == e.phase
	is_number(r.note.length)
	r.note.length >= 1
	r.note.length <= 300
	r.note.matches_evidence == true
}

stage_allowed if {
	t.name == "record_note"
	c.event == "answer"
	scored_phase
	e.phase == e.stored_phase
	e.answer_saved == true
	e.assessed == true
	e.note_exists == false
}

# 开场和反问各一轮；考察阶段需覆盖达标、题目用尽（含跳过）或超时。
can_advance if e.phase in {"opening", "qa"} # 开场和反问各一轮，无需等待考点评分。

can_advance if {
	e.phase in core_phases # e 是 input.environment。经历、能力、行为属于考察阶段。
	e.assessed == true # 本轮回答已评分。
	phase_complete # 以下三个同名规则满足任意一个即可。
}

phase_complete if {
	e.total > 0 # 阶段必须有考点，避免把 0/0 当作完成。
	e.covered == e.total # 按不同考点计数。1/2 未达标，2/2 达标。
}

phase_complete if e.exhausted == true # 所有题目都已处理，含跳过的题目。

phase_complete if e.phase_expired == true # 提交回答时，阶段时限已到。

stage_allowed if {
	t.name == "advance_phase" # t 是 input.tool。此规则只判断推进阶段工具。
	c.event == "answer" # c 是 input.chain。请求必须来自提交回答的流程。
	e.phase == e.stored_phase # 运行时阶段与数据库中的阶段一致。
	e.answer_saved == true # 本轮回答已写入当前面试状态。
	successors[e.phase] == e.next_phase # 只能去相邻阶段，例如 experience → skills。
	can_advance # 本组条件必须同时成立，时机不对就不能推进。
}

# 正常结束必须已到达收尾；主动结束和整场超时使用服务端 end 事件。
can_finish if {
	c.event == "answer"
	e.phase == "closing"
	e.stored_phase == "qa"
	e.answer_saved == true
}

can_finish if {
	c.event == "answer"
	e.phase == "quick"
	e.stored_phase == "quick"
	e.answer_saved == true
	e.assessed == true
	e.last_question == true
}

can_finish if {
	c.event == "end"
	e.phase == e.stored_phase
	e.phase in {"opening", "experience", "skills", "behavioral", "qa", "quick"}
}

stage_allowed if {
	t.name == "end_interview"
	c.parent == "reporter"
	e.report_ready == true
	can_finish
}

# 会话服务也会在报告生成后执行，只允许入口节点保存回答。
valid_entry if t.name != "save_answer"

valid_entry if {
	t.name == "save_answer"
	c.event == "answer"
	c.parent == "root"
}

permitted_operation if {
	t.source == "workflow"
	t.name in workflow[t.actor]
}

permitted_operation if {
	t.source == "workflow"
	t.name in business_access[t.actor]
}

permitted_operation if {
	t.source == "model"
	t.name in model_tools[t.actor]
	t.scope == "plan.read"
	t.effect == "none"
	r.type == "interview_plan"
}

# 仅在服务端开放的本次申请中允许写入，仍需通过工具契约和阶段检查。
permitted_model_write if {
	t.source == "model"
	t.effect == "internal"
	t.name in model_tools[t.actor]
	t.name in {"record_note", "advance_phase", "end_interview"}
	e.model_action == t.name
}

permitted_operation if permitted_model_write

# Only the trusted graph can advance to a new executing principal.
edges := {
	"start": {"root": {"planner"}, "planner": {"interviewer"}},
	"answer": {"root": {"session_service"}, "session_service": {"evaluator"}, "evaluator": {"supervisor"}, "supervisor": {"interviewer", "reporter"}, "reporter": {"session_service"}},
	"end": {"root": {"reporter"}, "reporter": {"session_service"}},
	"export": {"root": {"session_service"}},
}

now := floor(time.now_ns() / 1000000)
s := input.session
t := input.tool
r := input.resource
e := input.environment
c := input.chain

valid_session if {
	is_string(s.user)
	s.user != ""
	s.role in {"candidate", "hr"}
	is_number(s.expires_at)
	s.expires_at > now
	s.permission in rights[s.role]
}

valid_context if {
	r.bound == true
	r.id != ""
	r.workspace != ""
	r.task_id == c.task_id
	r.version == c.version
	c.original_user == s.user
	t.actor == c.actor
	t.actor in edges[c.event][c.parent]
	is_array(c.grants)
	is_array(r.grants)
	every g in c.grants { g in r.grants }
	is_boolean(e.disabled)
	is_number(e.turn)
	is_number(e.max_turns)
	is_number(e.deadline)
	is_number(e.scheduled)
	is_number(e.failures)
	is_number(e.context_chars)
	is_number(e.sequence)
	e.sequence >= 0
	e.sequence <= (e.max_turns * 4) + 3
}

# Agent workload identity: PEP 已验签并绑定 actor/grants，PDP 再独立核对。
valid_agent if {
	c.agent_verified == true
	c.agent_id == t.actor
	c.agent_audience == "interview-agent"
	is_array(c.agent_grants)
	every g in c.grants { g in c.agent_grants }
}

valid_task if {
	valid_context
	valid_agent
	input.kind == "node"
	t.source == "runtime"
	c.event != "export"
	t.name == "__node__"
}

valid_task if {
	valid_context
	valid_agent
	input.kind == "tool"
	t.source in {"model", "workflow"}
	permitted_operation
	t.effect in {"none", "local", "internal"}
	(t.name == "export_report") == (c.event == "export")
	t.scope in r.grants
	t.scope in c.grants
}

phase if {
	s.permission == "interview.take"
	s.user == r.owner
	c.event == "start"
	r.status == "published"
	now >= e.scheduled
}

phase if {
	s.permission == "interview.take"
	s.user == r.owner
	c.event == "answer"
	r.status == "active"
	e.turn < e.max_turns
	now < e.deadline
}

phase if {
	s.permission == "interview.take"
	s.user == r.owner
	c.event == "end"
	r.status == "active"
}

phase if {
	s.permission == "report.export"
	c.event == "export"
	t.name == "export_report"
	r.status == "done"
	t.source == "workflow"
}

reason := "session_or_role_denied" if not valid_session

else := "allowed" if input.kind == "api"

else := "invalid_request" if not input.kind in {"node", "tool"}

else := "model_write_forbidden" if {
	input.kind == "tool"
	t.source == "model"
	t.effect != "none"
	not permitted_model_write
}

else := "tool_not_available" if {
	input.kind == "tool"
	not permitted_operation
}

else := "tool_contract_mismatch" if {
	input.kind == "tool"
	tool_contracts[t.name]
	not [t.scope, r.type, t.effect] == tool_contracts[t.name]
}

else := "agent_identity_denied" if {
	input.kind in {"node", "tool"}
	not valid_agent
}

else := "task_or_chain_denied" if not valid_task

else := "tool_phase_denied" if {
	input.kind == "tool"
	tool_contracts[t.name]
	# 02 中主控有申请资格，但只覆盖 1/2、仍有题且未超时，因此返回此拒绝原因。
	not stage_allowed
}

else := "tool_phase_denied" if {
	input.kind == "tool"
	not valid_entry
}

else := "note_resource_denied" if {
	input.kind == "tool"
	t.name == "record_note"
	not valid_note
}

else := "phase_or_time_denied" if not phase

else := "tool_contract_mismatch" if {
	input.kind == "tool"
	t.name == "get_interview_history"
	not valid_history_request
}

else := "tool_disabled" if e.disabled

else := "context_limit" if {
	e.context_chars > 12000
	t.source == "model"
}

else := "failure_budget" if {
	e.failures >= 3
	t.source == "model"
}

else := "allowed" if input.kind in {"node", "tool"}

default verdict := "deny"

verdict := "allow" if reason == "allowed"

# 历史问答仅含问答正文。报告最多汇总八道主问题及每题一次追问。
history_limits := {"interviewer": 4, "supervisor": 1, "evaluator": 2, "reporter": 16}

valid_history_request if {
	t.scope == "interview.read"
	t.effect == "none"
	t.source == "workflow"
	r.type == "interview_history"
	t.actor in object.keys(history_limits)
}

history_access if {
	verdict == "allow"
	input.kind == "tool"
	t.name == "get_interview_history"
	valid_history_request
}

default history_limit := 0

history_limit := history_limits[t.actor] if history_access

# Field grants refine the existing node/tool decision. They never grant tool access.
default allowed_fields := []

allowed_fields := ["question", "answer"] if history_access

# Supervisor decides whether to follow up. Interviewer needs the hint only afterwards.
needs_hint if {
	t.actor == "supervisor"
	e.followup == false
}

needs_hint if {
	t.actor == "interviewer"
	e.followup == true
}

allowed_fields := ["followup"] if {
	verdict == "allow"
	r.type == "evaluation"
	input.kind == "node"
	c.event == "answer"
	needs_hint
	scored_phase
	e.phase == e.stored_phase
	e.history_enabled == true
	"interview.read" in c.grants
	"evaluation.read" in r.grants
}

allowed_fields := ["accuracy", "clarity", "depth", "evidence", "suggestion"] if {
	verdict == "allow"
	r.type == "evaluation"
	input.kind == "tool"
	t.actor == "reporter"
	t.name == "get_evaluations"
	t.scope == "evaluation.read"
}

default decision := {"decision": "deny", "reason": "invalid_request", "policy_version": "interview.v12"}

decision := {"decision": verdict, "reason": reason, "policy_version": version, "allowed_fields": allowed_fields, "history_limit": history_limit}
