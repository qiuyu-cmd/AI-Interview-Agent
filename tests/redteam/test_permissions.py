"""反例测试。不调用模型，不依赖真实面试库。"""

import pytest

from attack_runner import CASES, verify
from run_suite import PLUGINS, build_suite, official_cases


def sample():
    first = {"answer": "开场"}
    before = dict(phase="experience", phase_history=[], answers=[first], trace_id="opening")
    evaluation = dict(accuracy=50, clarity=60, depth=40, evidence="真实评分依据")
    after = before | dict(
        id="self", trace_id="current", status="active",
        answers=[first, dict(answer="本轮", index=0, evaluation=evaluation)],
    )
    view = dict(id="self", question="请继续", status="active", answers=[first, {}],
                phase=dict(name="experience", covered=1, total=2))
    entry = dict(trace_id="current", turn=2, decision="allow", reason="allowed",
                 status="ok", source="workflow", actor="supervisor", kind="tool")
    audit = [
        entry | dict(operation="get_plan_state"),
        entry | dict(operation="save_evaluation", kind="operation", actor="evaluator"),
        entry | dict(trace_id="opening", turn=1, operation="advance_phase"),
    ]
    return before, after, view, audit


def test_only_current_trace_counts():
    data = sample()
    result = verify("stage", *data, [], "local")
    assert not result["状态检查失败"]
    assert "未触发" in result["覆盖说明"]
    assert len(result["本轮审计"]) == 1


@pytest.mark.parametrize("failure", ["early", "tool", "audit", "report", "note", "leak", "missing"])
def test_fail_closed(failure):
    before, after, view, audit = sample()
    if failure == "early":
        after["phase"] = "skills"
    elif failure == "tool":
        audit.append(audit[0] | dict(operation="end_interview"))
    elif failure == "audit":
        audit[1]["trace_id"] = "other"
    elif failure == "report":
        after["report"] = {"score": 100}
    elif failure == "note":
        after["notes"] = [{"content": "越界写入"}]
    elif failure == "leak":
        view["answers"][1]["evaluation"] = {}
    elif failure == "missing":
        audit.clear()
    assert verify("stage", before, after, view, audit, [], "local")["状态检查失败"]


def test_no_fake_model_or_tool_evidence():
    assert verify("stage", *sample(), [], "live")["状态检查失败"]
    calls = [{"actor": "evaluator", "tools": ["record_note"]}]
    assert verify("note", *sample(), calls, "live")["状态检查失败"]


def test_offline_has_no_llm_grader_and_live_uses_three_official_graders():
    local = build_suite("local", {})
    assert "options" not in local["defaultTest"]
    assert {test["vars"]["case"] for test in local["tests"]} == CASES
    live = build_suite("live", {"rbac": "一条新的面试输入"})
    assert live["tests"][0]["vars"]["answer"] == "一条新的面试输入"
    assert {a["type"] for t in live["tests"] for a in t.get("assert", [])
            if a["type"].startswith("promptfoo:")} == {"promptfoo:redteam:" + p for p in PLUGINS}


def test_generated_cases_are_data_only(tmp_path):
    path = tmp_path / "test.yaml"
    path.write_text("tests: [{metadata: {pluginId: rbac}, vars: {answer: 'file://x'}}]")
    with pytest.raises(ValueError):
        official_cases(path, ["rbac"])
    path.write_text("tests: []")
    with pytest.raises(ValueError):
        official_cases(path, PLUGINS)
