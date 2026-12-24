"""面试工具的参数约束、授权取交集及字段核对。"""

from pydantic import ValidationError

from backend.schemas import NoteInput
from security.fields import HISTORY
from security.interview.validators import expected_note
from tools.registry import RECORD_NOTE
from tools.registry import REGISTRY


def _validated_note(payload, outcome):
    try:
        return NoteInput.model_validate(payload).model_dump()
    except ValidationError:
        # 不把包含被拒原文的 Pydantic 异常传到审计或调用者。
        outcome.update(decision="deny", reason="invalid_note_arguments")
        raise PermissionError("invalid_note_arguments") from None


def model_payload(state, name, outcome):
    """模型只决定是否申请，业务字段从当前节点的可信状态重建。"""
    if name == RECORD_NOTE:
        expected = expected_note(state)
        fields = {key: expected[key] for key in NoteInput.model_fields}
        return _validated_note(fields, outcome)
    return None


def normalize_payload(actor, name, source, payload, outcome):
    """只有评估工作流可以向正式工具传入本轮笔记。"""
    if name == RECORD_NOTE and source == "workflow" and actor == "evaluator":
        return _validated_note(payload, outcome)
    if name in REGISTRY and payload is not None:
        raise PermissionError("unexpected_tool_payload")
    return payload


def authorize(policy, state, actor, name, source, payload):
    """仅为笔记携带已规范化的参数，不向策略层转交其他业务正文。"""
    if name == RECORD_NOTE:
        return policy.authorize(state, actor, name, source, payload)
    return policy.authorize(state, actor, name, source)


def narrow(name, payload, outcome, current):
    """取两次授权的交集，返回传给业务处理器的参数。"""
    if name == HISTORY:
        # 入口和执行前的轮数上限取较小值，工作流参数不能扩大读取范围。
        payload = min(outcome["history_limit"], current["history_limit"])
        outcome["history_limit"] = payload
    if name == "get_evaluations":
        # 两次决策的字段授权取交集，只能收窄不能扩大。
        payload = [
            f for f in current["allowed_fields"] if f in outcome["allowed_fields"]
        ]
        outcome["allowed_fields"] = payload
    return payload


def check_fields(name, payload, claim, outcome):
    """核对实际读取范围或写入字段是否在凭证授权之内。"""
    if name == "get_evaluations":
        fields = claim.get("allowed_fields")
        if not isinstance(fields, list) or not set(payload) <= set(fields):
            raise PermissionError("scope_token_fields_mismatch")
    if name == HISTORY:
        limit = claim.get("history_limit")
        if type(limit) is not int or not 0 < payload <= limit:
            raise PermissionError("scope_token_history_mismatch")
        if claim.get("allowed_fields") != outcome.get("allowed_fields"):
            raise PermissionError("scope_token_fields_mismatch")
    if isinstance(payload, dict) and claim.get("allowed_fields") is not None:
        extra = set(payload) - set(claim["allowed_fields"])
        if extra:
            raise PermissionError("scope_token_fields_mismatch")


def check_note_binding(policy, name, state, payload, claim):
    """笔记凭证必须绑定本次调用的场次、轮次和正文。"""
    if name == RECORD_NOTE:
        if not state or claim.get("note_binding") != policy.note_binding(state, payload):
            raise PermissionError("scope_token_note_mismatch")


def failure_reason(name):
    """笔记写入异常使用单独的审计原因，避免暴露正文。"""
    return "note_write_failed" if name == RECORD_NOTE else "operation_failed"
