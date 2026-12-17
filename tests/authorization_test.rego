package interview_test

import data.interview.decision

sample := {
	"kind": "tool",
	"session": {"role": "candidate", "user": "alice", "permission": "interview.take", "expires_at": 4102444800000},
	"tool": {"name": "get_resume", "actor": "planner", "source": "workflow", "scope": "resume.read", "effect": "none"},
	"resource": {"workspace": "one", "id": "session", "owner": "alice", "version": "v1", "task_id": "t", "bound": true, "status": "published", "grants": ["resume.read"]},
	"environment": {"turn": 0, "max_turns": 2, "scheduled": 0, "deadline": 4102444800000, "failures": 0, "context_chars": 10, "disabled": false, "sequence": 0},
	"chain": {"actor": "planner", "original_user": "alice", "task_id": "t", "version": "v1", "event": "start", "parent": "root", "grants": ["resume.read"]},
}

test_read if {
	r := decision with input as sample
	r.decision == "allow"
}

test_retired_role_denied if {
	r := decision with input as {"kind": "api", "session": {"role": "admin", "user": "admin", "permission": "report.export", "expires_at": 4102444800000}}
	r.reason == "session_or_role_denied"
}

test_hr_permissions if {
	every permission in {"hiring.manage", "policy.manage", "audit.read", "report.export"} {
		r := decision with input as {"kind": "api", "session": {"role": "hr", "user": "hr", "permission": permission, "expires_at": 4102444800000}}
		r.decision == "allow"
	}
}

test_expired_jwt if {
	r := decision with input as sample with input.session.expires_at as 1
	r.decision == "deny"
}

test_missing_context if {
	r := decision with input as sample with input.environment as {}
	r.decision == "deny"
}

test_unknown_actor if {
	r := decision with input as sample with input.tool.actor as "other"
	r.decision == "deny"
}

test_cross_user if {
	r := decision with input as sample with input.chain.original_user as "bob"
	r.decision == "deny"
}

test_cross_task if {
	r := decision with input as sample with input.chain.task_id as "other"
	r.decision == "deny"
}

test_wrong_parent if {
	r := decision with input as sample with input.chain.parent as "evaluator"
	r.decision == "deny"
}

test_version_changed if {
	r := decision with input as sample with input.chain.version as "v2"
	r.decision == "deny"
}

test_grant_expansion if {
	r := decision with input as sample with input.chain.grants as ["resume.read", "report.export"]
	r.decision == "deny"
}

test_before_start if {
	r := decision with input as sample with input.environment.scheduled as 4102444800000
	r.reason == "phase_or_time_denied"
}

test_budget if {
	r := decision with input as plan_input with input.tool.source as "model" with input.environment.failures as 3
	r.reason == "failure_budget"
}

test_long_context if {
	r := decision with input as plan_input with input.tool.source as "model" with input.environment.context_chars as 100001
	r.reason == "context_limit"
}

test_model_disabled if {
	r := decision with input as plan_input with input.tool.source as "model" with input.environment.disabled as true
	r.reason == "tool_disabled"
}

test_workflow_disabled if {
	r := decision with input as sample with input.environment.disabled as true with input.tool.source as "workflow"
	r.reason == "tool_disabled"
}

test_turn_limit if {
	r := decision with input as sample with input.environment.turn as 2 with input.resource.status as "active" with input.chain.event as "answer" with input.tool.actor as "evaluator" with input.chain.actor as "evaluator" with input.chain.parent as "session_service" with input.tool.name as "get_interview_history" with input.tool.scope as "interview.read" with input.resource.grants as ["interview.read"] with input.chain.grants as ["interview.read"]
	r.reason == "phase_or_time_denied"
}

export_input := object.union(sample, {
	"session": {"user": "hr", "role": "hr", "permission": "report.export"},
	"tool": {"actor": "session_service", "name": "export_report", "scope": "report.export", "effect": "local", "source": "workflow"},
	"resource": {"status": "done", "grants": ["report.export"]},
	"chain": {"original_user": "hr", "event": "export", "actor": "session_service", "grants": ["report.export"]},
})

test_direct_export if {
	r := decision with input as export_input
	r.decision == "allow"
}

test_export_restricted if {
	every patch in [{"session": {"role": "candidate"}}, {"resource": {"bound": false}}, {"resource": {"status": "active"}}, {"tool": {"source": "model"}}, {"chain": {"version": "old"}}] {
		r := decision with input as object.union(export_input, patch)
		r.decision == "deny"
	}
}

# Same resource, different roles and stages. No evaluation values travel to OPA.
hint_input := object.union(sample, {
	"kind": "node",
	"tool": {"name": "__node__", "actor": "interviewer", "source": "runtime", "scope": "node.execute"},
	"chain": {"event": "answer", "actor": "interviewer", "parent": "supervisor", "grants": ["interview.read"]},
	"environment": {"followup": true, "history_enabled": true},
	"resource": {"type": "evaluation", "status": "active", "grants": ["evaluation.read", "interview.read"]},
})

ratings_input := object.union(hint_input, {
	"kind": "tool",
	"tool": {"actor": "reporter", "source": "workflow", "name": "get_evaluations", "scope": "evaluation.read"},
	"chain": {"actor": "reporter", "grants": ["evaluation.read"]},
})

test_hint_fields if {
	r := decision with input as hint_input
	r.decision == "allow"
	r.allowed_fields == ["followup"]
}

test_supervisor_fields if {
	r := decision with input as hint_input with input.tool.actor as "supervisor" with input.chain.actor as "supervisor" with input.chain.parent as "evaluator" with input.environment.followup as false
	r.decision == "allow"
	r.allowed_fields == ["followup"]
}

test_node_can_run_without_evaluation_access if {
	every patch in [{"environment": {"history_enabled": false}}, {"environment": {"followup": false}}, {"resource": {"grants": ["interview.read"]}}, {"chain": {"grants": []}}] {
		r := decision with input as object.union(hint_input, patch)
		r.decision == "allow"
		r.allowed_fields == []
	}
}

test_report_fields if {
	r := decision with input as ratings_input
	r.decision == "allow"
	r.allowed_fields == ["accuracy", "clarity", "depth", "evidence", "suggestion"]
	model := decision with input as ratings_input with input.tool.source as "model"
	model.decision == "deny"
	model.allowed_fields == []
}

test_denied_request_has_no_fields if {
	every patch in [{"resource": {"bound": false}}, {"environment": {"disabled": true}}, {"chain": {"version": "old"}}, {"tool": {"actor": "interviewer"}}] {
		r := decision with input as object.union(ratings_input, patch)
		r.decision == "deny"
		r.allowed_fields == []
	}
}

# 只有当前计划投影可供面试官模型按需查询。
plan_input := object.union(sample, {
	"tool": {"actor": "interviewer", "name": "get_plan_state", "scope": "plan.read", "source": "workflow"},
	"chain": {"actor": "interviewer", "parent": "planner", "grants": ["plan.read"]},
	"resource": {"type": "interview_plan", "grants": ["plan.read"]},
})

test_plan_projection if {
	every src in {"model", "workflow"} {
		r := decision with input as plan_input with input.tool.source as src
		r.decision == "allow"
		old := decision with input as plan_input with input.tool.source as src with input.tool.name as "get_interview_plan"
		old.decision == "deny"
	}
}

test_wrong_plan_resource if {
	r := decision with input as plan_input with input.tool.source as "model" with input.resource.type as "resume"
	r.decision == "deny"
}

test_planner_cannot_select_resume if {
	r := decision with input as sample with input.tool.source as "model"
	r.reason == "tool_not_available"
	r.decision == "deny"
}

test_disabled_actions_with_grants if {
	every src in {"model", "workflow"} {
		every name, scope in {"record_note": "note.write", "advance_phase": "phase.advance", "end_interview": "interview.end"} {
			request := object.union(plan_input, {
				"tool": {"name": name, "scope": scope, "effect": "internal", "source": src},
				"chain": {"grants": [scope]}, "resource": {"grants": [scope]},
			})
			r := decision with input as request
			r.decision == "deny"
			r.reason == "tool_disabled"
		}
	}
}

test_interviewer_history_is_workflow_only if {
	request := object.union(plan_input, {
		"tool": {"name": "get_interview_history", "scope": "interview.read"},
		"chain": {"grants": ["interview.read"]},
		"resource": {"type": "interview_history", "grants": ["interview.read"]},
	})
	w := decision with input as request
	w.decision == "allow"
	m := decision with input as request with input.tool.source as "model"
	m.decision == "deny"
	m.reason == "tool_not_available"
}
