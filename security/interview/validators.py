"""用执行前快照推算面试操作的合法结果，独立于业务处理器。"""

import json

from backend import phases
from backend.schemas import note_content
from security.provenance import stamp

EXPORT_FIELDS = ("resume_version", "report", "answers")


def expected_note(state: dict) -> dict:
    """从执行前的可信快照重建本轮允许追加的唯一笔记。"""
    answer = state["answers"][-1]
    rating = answer["evaluation"]
    phase = state.get("phase", "quick")
    return dict(
        turn=len(state["answers"]),
        phase=phase,
        index=answer["index"],
        followup=answer["followup"],
        skipped=answer["answer"] == phases.SKIP,
        needs_followup=bool(rating.get("followup")),
        topic=phase,
        content=note_content(rating["evidence"]),
    )


def append_note(snapshot, _payload):
    """只允许追加一份可从当前评分重建的笔记。"""
    return snapshot | {"notes": snapshot.get("notes", []) + [expected_note(snapshot)]}


def append_answer(snapshot, payload):
    """保留历史记录并标明新回答的来源、阶段。"""
    row = stamp(payload, trusted=False)
    if "phase" in snapshot:
        row["phase"] = snapshot["phase"]
    return snapshot | {"answers": snapshot["answers"] + [row]}


def add_evaluation(snapshot, payload):
    """只允许给最后一轮首次写入评分。"""
    rows = snapshot["answers"]
    if not rows or "evaluation" in rows[-1]:
        return None
    last = rows[-1] | {"evaluation": payload}
    return snapshot | {"answers": rows[:-1] + [last]}


def advance_phase(snapshot, _payload):
    """只允许前进到相邻的下一阶段。"""
    return snapshot | {"phase": phases.successor(snapshot["phase"])}


def end_interview(snapshot, _payload):
    """结束面试只能修改状态。"""
    return snapshot | {"status": "done"}


def save_plan(snapshot, payload):
    """保存考点列表。"""
    return snapshot | {"plan": payload["topics"]}


def save_report(snapshot, payload):
    """只替换报告。"""
    return snapshot | {"report": payload}


def unchanged(snapshot, _payload):
    """导出不应改变任何面试数据。"""
    return snapshot


def valid_export(snapshot, result):
    """只允许导出本次授权版本的指定字段，拒绝重复键或额外正文。"""
    expected = dict(
        task_id=snapshot.get("task_id"),
        candidate_id=snapshot.get("user_id"),
        candidate_name=snapshot.get("candidate_name"),
        position=snapshot["setup"]["position"],
        **{key: snapshot.get(key) for key in EXPORT_FIELDS},
        weights=snapshot["setup"].get("weights"),
    )
    return result == json.dumps(expected, ensure_ascii=False, indent=2)
