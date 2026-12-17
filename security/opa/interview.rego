package interview

version := "interview.v7"

# Candidate initiates the task. Its internal agent grants are not user API rights.
rights := {
	"candidate": {"interview.take"},
	"hr": {"hiring.manage", "report.export", "policy.manage", "audit.read"},
}

# 模型工具白名单与业务操作分开，不能用工作流权限替模型发起调用。
model_tools := {"interviewer": {"get_plan_state"}}

workflow := {
	"planner": {"get_candidate_profile", "get_resume", "get_job_description", "save_interview_plan"},
	"interviewer": {"get_plan_state", "get_interview_history"},
	"evaluator": {"get_interview_history", "save_evaluation"},
	"supervisor": {"get_plan_state", "get_interview_history"},
	"reporter": {"get_interview_history", "get_evaluations", "generate_report"},
	"session_service": {"save_answer", "export_report"},
	"guardrail_observer": set(),
	"vision_observer": set(),
}

reserved_tools := {"record_note", "advance_phase", "end_interview"}

permitted_operation if {
	t.source == "workflow"
	t.name in workflow[t.actor]
}

permitted_operation if {
	t.source == "model"
	t.name in model_tools[t.actor]
	t.scope == "plan.read"
	t.effect == "none"
	r.type == "interview_plan"
}

# Only the trusted graph can advance to a new executing principal.
edges := {
	"start": {"root": {"planner"}, "planner": {"interviewer"}},
	"answer": {"root": {"session_service"}, "session_service": {"evaluator"}, "evaluator": {"supervisor"}, "supervisor": {"interviewer", "reporter"}},
	"end": {"root": {"reporter"}},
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

valid_task if {
	valid_context
	input.kind == "node"
	t.source == "runtime"
	c.event != "export"
	t.name == "__node__"
}

valid_task if {
	valid_context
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

else := "tool_disabled" if {
	input.kind == "tool"
	t.name in reserved_tools
}

else := "model_write_forbidden" if {
	input.kind == "tool"
	t.source == "model"
	t.effect != "none"
}

else := "tool_not_available" if {
	input.kind == "tool"
	not permitted_operation
}

else := "task_or_chain_denied" if not valid_task

else := "phase_or_time_denied" if not phase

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

# Field grants refine the existing node/tool decision. They never grant tool access.
default allowed_fields := []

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

default decision := {"decision": "deny", "reason": "invalid_request", "policy_version": "interview.v7"}

decision := {"decision": verdict, "reason": reason, "policy_version": version, "allowed_fields": allowed_fields}
