"""Local OPA PDP. Only the trusted runtime constructs the decision inputs."""

import json, hashlib, time, os
from contextlib import contextmanager
from contextvars import ContextVar
import httpx
from sqlalchemy import func
from database import store
from .fields import valid_fields
from tools.registry import REGISTRY, TOOLS

VERSION = "interview.v5"
client = httpx.Client(trust_env=False, timeout=httpx.Timeout(1.0, connect=0.4))
principal = ContextVar("principal", default=None)
node = ContextVar("agent_node", default=None)
latest = ContextVar("last_decision", default=None)


def decide(payload):
    try:
        port = int(os.getenv("INTERVIEW_OPA_PORT", "8791"))
        resp = client.post(
            f"http://127.0.0.1:{port}/v1/data/interview/decision",
            json={"input": payload},
        )
        resp.raise_for_status()
        out = resp.json()["result"]
        if (
            out["policy_version"] == VERSION
            and out["decision"] in ("allow", "deny")
            and isinstance(out["reason"], str)
            and (out["decision"] != "allow" or out["reason"] == "allowed")
        ):
            return out
    except (KeyError, TypeError, ValueError, httpx.HTTPError):
        pass
    return dict(decision="deny", reason="pdp_unavailable", policy_version="unavailable")


def api_check(user, role, expiry, permission):
    return decide(
        {
            "kind": "api",
            "session": dict(
                user=user, role=role, expires_at=expiry, permission=permission
            ),
        }
    )


def ready():
    return (
        VERSION
        if api_check(
            "probe", "candidate", int(time.time() * 1000) + 60000, "interview.take"
        )["decision"]
        == "allow"
        else None
    )


def disabled(workspace, actor):
    if not workspace:
        return set()
    m = store.ModelAccess
    with store.engine.connect() as db:
        return set(
            db.scalars(
                store.select(m.tool).where(m.workspace == workspace, m.actor == actor)
            )
        )


def digest(data):
    return hashlib.sha256(
        json.dumps(
            data, sort_keys=True, separators=(",", ":"), ensure_ascii=False
        ).encode()
    ).hexdigest()


def task_scopes(state):
    # Capabilities are frozen at publication. HR may opt out of resume access.
    scopes = {v[0] for v in REGISTRY.values() if v[0] != "report.export"}
    if not state["setup"].get("use_resume", True):
        scopes.discard("resume.read")
    return sorted(scopes)


def fingerprint(state):
    return digest(
        {
            k: state.get(k)
            for k in (
                "id",
                "task_id",
                "user_id",
                "owner",
                "workspace",
                "resume_version",
                "setup",
                "grants",
            )
        }
    )


def report_version(state):
    return digest(
        [
            fingerprint(state),
            state.get("answers"),
            state.get("report"),
            state.get("candidate_name"),
        ]
    )


@contextmanager
def execution(state, event):
    who = principal.get()
    if not who:
        raise PermissionError("missing_principal")
    exporting = event == "export"
    version = report_version(state) if exporting else fingerprint(state)
    original = state.get("initiator", state["user_id"])
    grants = ["report.export"] if exporting else state.get("grants", task_scopes(state))
    root = dict(
        user=original,
        task_id=state["task_id"],
        event=event,
        version=version,
        grants=grants,
        turn=len(state["answers"]),
        status=state["status"],
        actor="root",
    )
    token = node.set((state, root))
    try:
        yield root
    finally:
        node.reset(token)


@contextmanager
def acting(state, actor):
    _, root = node.get()
    history = state.setdefault("chain_history", [])
    parent = (
        history[-1]["actor"]
        if history and history[-1]["trace"] == state["trace_id"]
        else "root"
    )
    delegated = sorted(set(root["grants"]) & {REGISTRY[n][0] for n in TOOLS[actor]})
    ctx = root | dict(actor=actor, parent=parent, grants=delegated)
    token = node.set((state, ctx))
    try:
        yield ctx
        history.append(
            dict(
                actor=actor,
                parent=parent,
                trace=state["trace_id"],
                event=ctx["event"],
                grants=delegated,
                user=ctx["user"],
                task=ctx["task_id"],
                version=ctx["version"],
            )
        )
    finally:
        node.reset(token)


def resolve(view, actor):
    active = node.get()
    if not active or active[1]["actor"] != actor or view.get("id") != active[0]["id"]:
        raise PermissionError("unbound_agent")
    return active


def authorize(state, actor, name, source):
    s, ctx = resolve(state, actor)
    who = principal.get()
    checking_node = source == "runtime" and name == "__node__"
    if not who or (not checking_node and name not in REGISTRY):
        raise PermissionError("unknown_principal_or_tool")
    scope, effect, _ = (
        ("node.execute", "none", None) if checking_node else REGISTRY[name]
    )
    exporting = ctx["event"] == "export"
    table = store.Interview
    with store.engine.connect() as db:
        current = db.scalar(
            store.select(table.state).where(
                table.id == s["id"], table.owner == s["owner"]
            )
        )
        failures = db.scalar(
            store.select(func.count())
            .select_from(store.Trace)
            .where(
                store.Trace.interview_id == s["id"],
                store.Trace.decision == "deny",
                store.Trace.at > int(time.time() * 1000) - 60000,
            )
        )
    if not current:
        raise PermissionError("resource_missing")
    ws = current.get("workspace")
    identity = current.get("user_id", "alice")
    ver = report_version(current) if exporting else fingerprint(current)
    bound = bool(
        ws
        and ws == who["workspace"]
        and (exporting or who["owner"] == current["owner"])
        and current["status"] == ctx["status"]
        and len(current["answers"]) == ctx["turn"]
        and (report_version(s) if exporting else fingerprint(s)) == ver
        and current.get("task_version", fingerprint(current)) == fingerprint(current)
    )
    cfg = current["setup"]
    blocked = disabled(ws, actor)
    evaluation_access = name == "get_evaluations" or (
        checking_node and actor in {"supervisor", "interviewer"}
    )
    env = dict(
        sequence=len(s.get("chain_history", [])),
        disabled=name in blocked,
        history_enabled="get_interview_history" not in blocked,
        followup=s.get("followup", False),
        turn=ctx["turn"],
        max_turns=cfg["count"] * 2,
        deadline=current.get("deadline") or 4102444800000,
        scheduled=cfg.get("scheduled_at") or 0,
        context_chars=sum(len(a["answer"]) for a in s["answers"]),
        failures=failures,
    )
    resource = dict(
        type="evaluation" if evaluation_access else "interview",
        id=s["id"],
        version=ver,
        status=current["status"],
        workspace=ws,
        owner=identity,
        bound=bound,
        task_id=current.get("task_id"),
        grants=["report.export"]
        if exporting
        else current.get("grants", task_scopes(current)),
    )
    chain = dict(
        task_id=ctx["task_id"],
        version=ctx["version"],
        actor=ctx["actor"],
        parent=ctx["parent"],
        grants=ctx["grants"],
        original_user=ctx["user"],
        event=ctx["event"],
    )
    payload = dict(
        kind="node" if checking_node else "tool",
        session={k: who[k] for k in ("user", "role", "expires_at", "permission")},
        tool=dict(name=name, actor=actor, scope=scope, effect=effect, source=source),
        resource=resource,
        environment=env,
        chain=chain,
    )
    out = decide(payload) | dict(
        parent=ctx["parent"], original_user=ctx["user"], version=ver
    )
    if evaluation_access:
        if out["decision"] == "allow" and not valid_fields(
            name, out.get("allowed_fields")
        ):
            out.update(decision="deny", reason="invalid_field_grant", allowed_fields=[])
        elif out["decision"] != "allow":
            out["allowed_fields"] = []
    else:
        out.pop("allowed_fields", None)
    latest.set(out)
    if out["decision"] != "allow":
        raise PermissionError(out["reason"])
    return out
