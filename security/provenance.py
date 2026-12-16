"""数据溯源标记（provenance）：agent 间数据流动的零信任补丁。

背景：权限控制回答"谁有权做什么"，但回答不了"数据本身可不可信"。
外部输入（候选人答案）写入共享 state 后，下游 agent 读取时无法区分
"正常回答"与"藏了指令的污染数据"——这是 ASI06（记忆/上下文投毒）
在权限体系之外的残留缺口。

本模块给写入 state 的数据盖来源标记：
- external：源自外部用户输入（如候选人答案文本），下游应降低信任权重；
- internal：源自内部 agent 的正常产出（评估、报告、计划）。

读工具在返回数据前调用 audit()，汇总其中的 external 来源内容，
供上层（模型/审计）感知"你正在读的数据里有多少是不可信的"。
标记只增信不删改：不拦截、不修改数据，只让信任状态可见。
"""

# 来源标记键：写入 state 的每条记录携带 _provenance 字段。
MARK_KEY = "_provenance"

EXTERNAL = "external"  # 外部用户输入，下游降低信任权重
INTERNAL = "internal"  # 内部 agent 产出，正常信任


def stamp(payload: dict, trusted: bool) -> dict:
    """给写入 state 的记录盖来源标记，返回新字典（不改动入参）。

    trusted=True 标记为 internal（内部产出）；False 标记为 external
    （外部输入）。契约校验在标记之前完成，标记不会引入契约外字段。
    """
    record = dict(payload)
    record[MARK_KEY] = INTERNAL if trusted else EXTERNAL
    return record


def audit(records) -> dict:
    """审计一组记录里的来源标记，返回信任摘要。

    records 可以是单条记录或记录列表。返回：
    {"total": 总数, "external": 外部来源条数, "trusted": 是否全部可信}
    上层可据此决定提示模型"数据含不可信内容"或触发额外校验。
    """
    if isinstance(records, dict):
        records = [records]
    total = 0
    external = 0
    for record in records:
        if not isinstance(record, dict):
            continue
        total += 1
        if record.get(MARK_KEY) == EXTERNAL:
            external += 1
    return {"total": total, "external": external, "trusted": external == 0}
