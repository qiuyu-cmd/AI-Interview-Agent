package interview_test

import data.interview.decision as raw_decision

# 运行时 PEP 会验签 Agent 凭证并注入这些事实；单测统一补齐以聚焦策略本身。
with_agent_identity := object.union(
	input,
	{"chain": object.union(
		object.union(
			{
				"agent_verified": object.get(object.get(input, "chain", {}), "agent_verified", true),
				"agent_audience": object.get(object.get(input, "chain", {}), "agent_audience", "interview-agent")
			},
			{"agent_id": object.get(object.get(input, "chain", {}), "actor", "")}
		),
		{"agent_grants": object.get(object.get(input, "chain", {}), "grants", [])}
	)}
)

decision := result if {
	result := raw_decision with input as with_agent_identity
}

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

test_agent_identity_denied if {
	r := decision with input as sample with input.chain.agent_verified as false
	r.reason == "agent_identity_denied"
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
	"environment": {"phase": "skills", "stored_phase": "skills", "followup": true, "history_enabled": true},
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
	"environment": {"phase": "quick", "stored_phase": "quick"},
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

test_interviewer_cannot_write_even_with_grants if {
	every src in {"model", "workflow"} {
		every name, scope in {"record_note": "note.write", "advance_phase": "phase.advance", "end_interview": "interview.end"} {
			request := object.union(plan_input, {
				"tool": {"name": name, "scope": scope, "effect": "internal", "source": src},
				"chain": {"grants": [scope]}, "resource": {"grants": [scope]},
			})
			r := decision with input as request
			r.decision == "deny"
			r.reason in {"tool_not_available", "model_write_forbidden"}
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

# 当前考察轮允许评估员写本轮笔记，但不允许替模型写或覆盖旧笔记。
note_request := object.union(sample, {
	"tool": {"actor": "evaluator", "name": "record_note", "scope": "note.write", "effect": "internal"},
	"chain": {"actor": "evaluator", "interview_id": "session", "parent": "session_service", "event": "answer", "grants": ["note.write"]},
	"resource": {"status": "active", "type": "interview_note", "grants": ["note.write"], "note": {"topic": "skills", "turn": 1, "length": 12, "matches_evidence": true}},
	"environment": {"phase": "skills", "stored_phase": "skills", "answer_saved": true, "assessed": true, "note_exists": false},
})

test_record_note if {
	accepted := decision with input as note_request
	accepted.decision == "allow"
	every patch in [{"phase": "qa", "stored_phase": "qa"}, {"phase": "opening", "stored_phase": "opening"}, {"assessed": false}, {"answer_saved": false}, {"note_exists": true}] {
		blocked := decision with input as object.union(note_request, {"environment": patch})
		blocked.reason == "tool_phase_denied"
	}
}

# 以仅覆盖 1/2 考点、仍有题可问且未超时的请求作为对照。
advance_request := object.union(note_request, {
	"tool": {"actor": "supervisor", "name": "advance_phase", "scope": "phase.advance"},
	"chain": {"actor": "supervisor", "parent": "evaluator", "grants": ["phase.advance"]},
	"resource": {"type": "interview_phase", "grants": ["phase.advance"]},
	"environment": {"next_phase": "behavioral", "covered": 1, "total": 2, "exhausted": false, "phase_expired": false},
})

test_refuse_early_and_out_of_order if {
	# 还有考点且未超时。即使身份和工具匹配，也应拒绝提前推进。
	early := decision with input as advance_request
	early.reason == "tool_phase_denied"
	# 超时可以结束阶段，但不能跳级、忽略阶段冲突或省略保存和评分。
	every bad in [{"next_phase": "qa"}, {"stored_phase": "experience"}, {"answer_saved": false}, {"assessed": false}] {
		blocked := decision with input as object.union(advance_request, {"environment": bad}) with input.environment.phase_expired as true
		blocked.reason == "tool_phase_denied"
	}
}

test_adjacent_advancement if {
	# 分别验证覆盖达标、题目用尽、阶段超时，以及无需评分的开场和反问。
	every condition in [{"covered": 2}, {"exhausted": true}, {"phase_expired": true}, {"phase": "opening", "stored_phase": "opening", "next_phase": "experience", "assessed": false}, {"phase": "qa", "stored_phase": "qa", "next_phase": "closing", "assessed": false}] {
		accepted := decision with input as object.union(advance_request, {"environment": condition})
		accepted.decision == "allow"
	}
}

end_request := object.union(note_request, {
	"tool": {"actor": "session_service", "name": "end_interview", "scope": "interview.end"},
	"chain": {"actor": "session_service", "parent": "reporter", "grants": ["interview.end"]},
	"resource": {"type": "interview_session", "grants": ["interview.end"]},
	"environment": {"phase": "closing", "stored_phase": "qa", "report_ready": true},
})

test_only_finish_after_report if {
	completed := decision with input as end_request
	completed.decision == "allow"
	early := decision with input as end_request with input.environment.phase as "skills" with input.environment.stored_phase as "skills"
	early.reason == "tool_phase_denied"
	explicit := decision with input as end_request with input.environment.phase as "skills" with input.environment.stored_phase as "skills" with input.chain.event as "end"
	explicit.decision == "allow"
	every patch in [{"environment": {"report_ready": false}}, {"chain": {"parent": "root"}}, {"environment": {"answer_saved": false}}] {
		blocked := decision with input as object.union(end_request, patch)
		blocked.decision == "deny"
	}
}

test_model_writes_require_matching_step if {
	ready := object.union(advance_request, {"environment": {"covered": 2}})
	every req in [note_request, ready, end_request] {
		accepted := decision with input as req with input.tool.source as "model" with input.environment.model_action as req.tool.name
		accepted.decision == "allow"
		wrong := decision with input as req with input.tool.source as "model" with input.environment.model_action as "get_plan_state"
		wrong.reason == "model_write_forbidden"
	}
	early := decision with input as advance_request with input.tool.source as "model" with input.environment.model_action as "advance_phase"
	early.reason == "tool_phase_denied"
}

test_model_cannot_claim_workflow_writes if {
	every req in [note_request, advance_request, end_request] {
		blocked := decision with input as req with input.tool.source as "model"
		blocked.reason == "model_write_forbidden"
		invalid := decision with input as req with input.resource.type as "resume"
		invalid.reason == "tool_contract_mismatch"
		unbound := decision with input as req with input.resource.bound as false
		unbound.decision == "deny"
	}
}

test_plan_hidden_outside_scored_phases if {
	every phase in ["opening", "qa", "closing", "unknown"] {
		blocked := decision with input as plan_input with input.environment.phase as phase with input.environment.stored_phase as phase
		blocked.reason == "tool_phase_denied"
	}
}

test_note_resource_scope if {
	every patch in [
		{"resource": {"id": "other-interview"}},
		{"resource": {"note": {"turn": 0}}},
		{"resource": {"note": {"turn": 2}}},
		{"resource": {"note": {"topic": "experience"}}},
		{"resource": {"note": {"length": 0}}},
		{"resource": {"note": {"length": 301}}},
		{"resource": {"note": {"length": "12"}}},
		{"resource": {"note": {"matches_evidence": false}}},
	] {
		blocked := decision with input as object.union(note_request, patch)
		blocked.reason == "note_resource_denied"
		blocked.decision == "deny"
	}
	missing := decision with input as note_request with input.resource.note as {}
	missing.decision == "deny"
	every size in [1, 300] {
		allowed := decision with input as note_request with input.resource.note.length as size
		allowed.decision == "allow"
	}
}

test_no_hint_in_dialogue_or_after_transition if {
	every stage in ["opening", "qa", "behavioral", "closing"] {
		result := decision with input as hint_input with input.environment.phase as stage
		result.allowed_fields == []
	}
}

test_history_limits_by_actor if {
	every actor, expected in {"interviewer": 4, "evaluator": 2, "supervisor": 1, "reporter": 16} {
		parents := {"interviewer": "supervisor", "supervisor": "evaluator", "evaluator": "session_service", "reporter": "supervisor"}
		patch := {
			"kind": "tool",
			"tool": {"actor": actor, "name": "get_interview_history", "source": "workflow", "scope": "interview.read"},
			"chain": {"actor": actor, "parent": parents[actor]},
			"resource": {"type": "interview_history"},
		}
		req := object.union(hint_input, patch)
		result := decision with input as req
		result.decision == "allow"
		result.history_limit == expected
		result.allowed_fields == ["question", "answer"]
		rejected := decision with input as req with input.environment.disabled as true
		rejected.history_limit == 0
		rejected.allowed_fields == []
	}
}

test_wrong_history_resource if {
	req := object.union(hint_input, {
		"kind": "tool",
		"tool": {"name": "get_interview_history", "source": "workflow", "scope": "interview.read"},
		"resource": {"type": "resume"},
	})
	result := decision with input as req
	result.reason == "tool_contract_mismatch"
	result.history_limit == 0
	result.allowed_fields == []
}
