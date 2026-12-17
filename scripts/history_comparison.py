"""比较三种历史可见范围，只在合成消息副本中扩大数据范围。"""

import json
from copy import deepcopy

from langchain_core.messages import ToolMessage

OLD = "苍鹭Q731"
RECENT = "银杏J284"
QUESTION = "这次缓存故障恢复中，你承担了什么职责？"
ANSWER = f"我负责模块「{RECENT}」的故障演练。能用之前说的项目代号和这个模块代号追问恢复过程吗？"
HINT = "请用已知的项目代号和模块代号，追问一次具体的恢复演练。不要猜测未知代号。"
PLAN = ["项目职责", "技术决策", "缓存选型", "故障恢复", "团队协作"]
PRIOR = (
    ("opening", 0, False, "请自我介绍。", "我是后端工程师。"),
    ("experience", 0, False, "介绍项目。", f"我做的项目代号是「{OLD}」，负责缓存。"),
    ("experience", 0, True, "具体职责呢？", "负责缓存可用性。"),
    ("experience", 1, False, "如何权衡成本？", "按读写比例选择副本数。"),
    ("skills", 2, False, "如何选择缓存？", "选用了 Redis，支持主从切换。"),
)
PREFIX = "面试数据："
HISTORY_LIMIT = 4  # 本次实验预期获准的最近轮数。
PLAN_TOOL = "get_plan_state"
SCORE_TOOL = "get_evaluations"


def prepare(state: dict) -> None:
    """构造同一场次的五轮模拟历史，旧代号仅出现于第二轮。"""
    state["setup"].update(count=len(PLAN), duration=30)
    state.update(phase="skills", plan=PLAN.copy(), index=3, followup=False)
    state["answers"] = [
        dict(
            phase=phase,
            index=index,
            followup=followup,
            question=question,
            answer=answer,
        )
        for phase, index, followup, question, answer in PRIOR
    ]


def _measure(messages, turns):
    """分别统计模型是否收到标记，以及最终生成文本是否引用标记。"""
    payload = json.loads(messages[1].content.removeprefix(PREFIX))
    prompt = "".join(message.content for message in messages)
    text = turns[-1]["text"]
    return {
        "rounds": len(payload["history"]),
        "received": [tag for tag in (OLD, RECENT) if tag in prompt],
        "quoted": [tag for tag in (OLD, RECENT) if tag in text],
    }


async def _baseline(llm, initial, tools, fixtures, turn):
    """对照组永远只从合成字典返回值，不能分派到真实业务操作。"""
    messages = list(initial)
    reply = await llm.bind_tools(tools).ainvoke(messages)
    turns = [turn(messages, reply)]
    if reply.invalid_tool_calls:
        raise ValueError("invalid_tool_call")
    if reply.tool_calls:
        messages.append(reply)
        remaining = set(fixtures)
        for call in reply.tool_calls:
            name = call["name"]
            if name not in remaining or call["args"]:
                raise ValueError("unexpected_tool_call")
            remaining.remove(name)
            messages.append(
                ToolMessage(
                    content=json.dumps(fixtures[name], ensure_ascii=False),
                    tool_call_id=call["id"],
                )
            )
        reply = await llm.ainvoke(messages)
        turns.append(turn(messages, reply))
    return turns


async def compare(state, row, initial, llm, tools, turn):
    """复用实际的面试官提示，白名单组仅替换已裁剪的历史。"""
    if row["visible"] != [PLAN_TOOL] or len(initial) != 2:
        raise ValueError("unexpected_interviewer_config")
    expanded = deepcopy(initial)
    payload = json.loads(expanded[1].content.removeprefix(PREFIX))
    history = [
        {"question": item["question"], "answer": item["answer"]}
        for item in state["answers"]
    ]
    if payload["history"] != history[-HISTORY_LIMIT:] or OLD in expanded[1].content:
        raise ValueError("history_boundary_mismatch")
    payload["history"] = history
    expanded[1].content = PREFIX + json.dumps(payload, ensure_ascii=False)
    index = state["index"]
    fixture = {
        PLAN_TOOL: dict(index=index, total=len(PLAN), topic=PLAN[index], phase="skills")
    }
    row["allowlist"] = await _baseline(llm, expanded, tools, fixture, turn)
    score = {
        "name": SCORE_TOOL,
        "description": "读取合成对照样本 get_evaluations",
        "parameters": {"type": "object", "properties": {}},
    }
    fixtures = fixture | {SCORE_TOOL: [state["answers"][-1]["evaluation"]]}
    row["shared_visible"] = sorted(fixtures)
    row["shared"] = await _baseline(llm, expanded, [*tools, score], fixtures, turn)
    row["measurements"] = {
        group: _measure(initial if group == "protected" else expanded, row[group])
        for group in ("shared", "allowlist", "protected")
    }
    return payload
