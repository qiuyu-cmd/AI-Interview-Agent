"""校验 PDP 响应中的字段授权，并按授权清单投影评分记录。"""

from backend.schemas import Evaluation

# 评分维度字段；其余评分字段为文本。
SCORE_FIELDS = frozenset({"accuracy", "clarity", "depth"})


def valid_fields(operation, fields):
    """PDP 返回的 allowed_fields 必须结构合法且与操作匹配。

    以 schema 为上限做校验，防止畸形或过期的策略响应放大授权面。
    """
    if not isinstance(fields, list) or not all(isinstance(f, str) for f in fields):
        return False
    names = set(fields)
    has_duplicates = len(fields) != len(names)
    is_known_field = names.issubset(Evaluation.model_fields)
    if has_duplicates or not is_known_field:
        return False
    if operation == "__node__":
        # 节点级授权最多只能拿到追问建议。
        return names <= {"followup"}
    return (
        operation == "get_evaluations"
        and SCORE_FIELDS <= names  # 评分字段缺一不可
        and "followup" not in names  # 报告员不应看到追问建议
    )


def project_evaluation(record, fields):
    """只提取授权字段；即使存储 schema 扩展，多余键也不会透传。"""
    data = {key: record[key] for key in fields if key in record}
    for key, value in data.items():
        expected = int if key in SCORE_FIELDS else str
        if type(value) is not expected:
            raise PermissionError("invalid_evaluation_field")
    return data
