"""Validate the PDP response and project only the authorized evaluation fields."""

from backend.schemas import Evaluation

SCORE_FIELDS = frozenset({"accuracy", "clarity", "depth"})


def valid_fields(operation, fields):
    # Schema ceilings guard against malformed or incompatible policy responses.
    if not isinstance(fields, list) or not all(isinstance(f, str) for f in fields):
        return False
    names = set(fields)
    if len(fields) != len(names) or not names.issubset(Evaluation.model_fields):
        return False
    if operation == "__node__":
        return names <= {"followup"}
    return (
        operation == "get_evaluations"
        and SCORE_FIELDS <= names
        and "followup" not in names
    )


def project_evaluation(record, fields):
    # Avoid passing through extra keys, even if the stored schema grows.
    data = {key: record[key] for key in fields if key in record}
    for key, value in data.items():
        expected = int if key in SCORE_FIELDS else str
        if type(value) is not expected:
            raise PermissionError("invalid_evaluation_field")
    return data
