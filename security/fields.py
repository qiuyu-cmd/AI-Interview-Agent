"""校验 PDP 响应中的字段授权，并按授权清单投影评分记录。"""

# 本地授权上限，和 Rego 取较小值。报告最多八道主问题及每题一次追问。
HISTORY_LIMITS = {"interviewer": 4, "supervisor": 1, "evaluator": 2, "reporter": 16}
HISTORY_FIELDS = ("question", "answer")
HISTORY = "get_interview_history"
SCORE_FIELDS = frozenset({"accuracy", "clarity", "depth"})
# 评分模型日后增加字段时，必须显式评审才允许报告员读取。
REPORT_FIELDS = SCORE_FIELDS | {"evidence", "suggestion"}


def valid_history_grant(actor: str, decision: dict) -> bool:
    """只接受明确的问答字段与合法轮数，伪造的布尔值不能当作 1。"""
    limit = decision.get("history_limit")
    return (
        decision.get("allowed_fields") == list(HISTORY_FIELDS)
        and type(limit) is int
        and 0 < limit <= HISTORY_LIMITS.get(actor, 0)
    )


def valid_fields(operation, fields):
    """PDP 返回的 allowed_fields 必须结构合法且与操作匹配。

    以显式字段清单为上限做校验，防止畸形或过期的策略响应放大授权面。
    """
    if not isinstance(fields, list) or not all(isinstance(f, str) for f in fields):
        return False
    names = set(fields)
    has_duplicates = len(fields) != len(names)
    if has_duplicates:
        return False
    if operation == "__node__":
        # 节点级授权最多只能拿到追问建议。
        return names <= {"followup"}
    return (
        operation == "get_evaluations"
        and SCORE_FIELDS <= names  # 评分字段缺一不可
        and names <= REPORT_FIELDS  # 报告员不应看到追问建议
    )


def project_evaluation(record, fields):
    """只提取授权字段；即使存储 schema 扩展，多余键也不会透传。"""
    data = {key: record[key] for key in fields if key in record}
    for key, value in data.items():
        expected = int if key in SCORE_FIELDS else str
        if type(value) is not expected:
            raise PermissionError("invalid_evaluation_field")
    return data


# 演示版只提取固定技能，避免将任意简历文本作为指令传给模型。
SKILL_LABELS = (
    "Python",
    "Java",
    "TypeScript",
    "JavaScript",
    "C++",
    "React",
    "Vue",
    "FastAPI",
    "Redis",
    "MySQL",
    "PostgreSQL",
    "Docker",
    "Kubernetes",
    "Linux",
    "数据分析",
    "用户研究",
    "产品设计",
    "网络安全",
    "项目管理",
    "机器学习",
)
