"""OPA HTTP 客户端。调用方提供决策路径与预期策略版本。"""

import os

import httpx

OPA_DEFAULT_PORT = 8791
OPA_CONNECT_TIMEOUT = 0.4
OPA_READ_TIMEOUT = 1.0

client = httpx.Client(
    trust_env=False,
    timeout=httpx.Timeout(OPA_READ_TIMEOUT, connect=OPA_CONNECT_TIMEOUT),
)


def decide(payload, *, path, version):
    """向 OPA 发起一次决策。PDP 不可用或响应异常时一律拒绝（fail-closed）。"""
    try:
        port = int(os.getenv("INTERVIEW_OPA_PORT", str(OPA_DEFAULT_PORT)))
        resp = client.post(
            f"http://127.0.0.1:{port}/v1/data/{path}",
            json={"input": payload},
        )
        resp.raise_for_status()
        out = resp.json()["result"]
        # 只采信结构完整、版本一致、理由合法的响应；其余视为 PDP 故障。
        is_version_match = out["policy_version"] == version
        is_verdict_known = out["decision"] in ("allow", "deny")
        has_reason = isinstance(out["reason"], str)
        is_allow_wellformed = out["decision"] != "allow" or out["reason"] == "allowed"
        if all((is_version_match, is_verdict_known, has_reason, is_allow_wellformed)):
            return out
    except (KeyError, TypeError, ValueError, httpx.HTTPError):
        pass
    return dict(decision="deny", reason="pdp_unavailable", policy_version="unavailable")
