"""溯源标记冒烟测试：验证写入打标 + 审计摘要的行为。"""

import sys

sys.path.insert(0, ".")

from security.provenance import MARK_KEY, EXTERNAL, INTERNAL, audit, stamp

PASS = FAIL = 0


def check(name, cond):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name}")


def main():
    print("== 冒烟测试：数据溯源标记（provenance） ==")

    # 1. stamp 盖 external 标记，不改动入参
    payload = dict(index=0, question="q", answer="a")
    out = stamp(payload, trusted=False)
    check("stamp 盖 external 标记", out[MARK_KEY] == EXTERNAL)
    check("stamp 不改动入参", MARK_KEY not in payload)
    check("stamp 保留原字段", out["question"] == "q" and out["answer"] == "a")

    # 2. stamp 盖 internal 标记
    out2 = stamp(payload, trusted=True)
    check("stamp 盖 internal 标记", out2[MARK_KEY] == INTERNAL)

    # 3. 混合审计：external + 无标记（内部）
    records = [
        dict(index=0, question="q1", answer="正常回答", _provenance=EXTERNAL),
        dict(index=1, question="q2", answer="被注入指令", _provenance=EXTERNAL),
        dict(index=2, question="q3", answer="内部记录"),
    ]
    summary = audit(records)
    check("混合审计 total", summary["total"] == 3)
    check("混合审计 external", summary["external"] == 2)
    check("混合审计 trusted=False", summary["trusted"] is False)

    # 4. 全内部：trusted=True
    check("全内部 trusted=True", audit([dict(index=0)])["trusted"] is True)

    # 5. 空记录
    check("空记录", audit([]) == {"total": 0, "external": 0, "trusted": True})

    # 6. 单条记录（dict）也支持
    check("单条记录", audit(dict(_provenance=EXTERNAL))["external"] == 1)

    # 7. 非 dict 记录被跳过
    check("非 dict 跳过", audit([1, "x", dict()])["total"] == 1)

    # 8. registry 写工具实际打标
    from backend.operations import OPERATIONS

    state = {"answers": [], "plan": [], "setup": {}}
    OPERATIONS["save_answer"].handler(
        state, dict(index=0, followup="", question="q", answer="a")
    )
    check("save_answer 实际打标", state["answers"][0].get(MARK_KEY) == EXTERNAL)

    # 9. 读工具裁剪掉标记（不泄露给模型）
    from security.policy import node

    tok = node.set((state, {"actor": "evaluator"}))
    hist = OPERATIONS["get_interview_history"].handler(state, None)
    node.reset(tok)
    check("history 裁剪标记", MARK_KEY not in hist[0])
    check("history 保留内容", hist[0]["question"] == "q")

    # 10. 导出报告含标记（审计友好）
    import json

    state["report"] = {"summary": "s"}
    state["setup"] = {"position": "P"}
    exported = json.loads(OPERATIONS["export_report"].handler(state, None))
    check("export 含溯源标记", exported["answers"][0][MARK_KEY] == EXTERNAL)

    # 11. 公开投影裁掉标记
    from backend.service import public

    pub = public(
        {
            "status": "active",
            "question": "q",
            "answers": [dict(index=0, followup="", question="q", answer="a", _provenance=EXTERNAL)],
            "setup": {
                "position": "P",
                "count": 1,
                "mode": "text",
                "duration": 5,
                "scheduled_at": 0,
            },
        }
    )
    check("public 裁掉标记", MARK_KEY not in pub["answers"][0])

    print(f"\n结果：{PASS} 通过，{FAIL} 失败")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()