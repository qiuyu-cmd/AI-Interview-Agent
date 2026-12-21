"""Scope token：工具调用级授权凭证的签发与验证。

设计参照 OAuth 2.1 的 access token + scope 模式：授权方（PEP/PDP）在
authorize 通过时签发一张短时效、密码学签名的凭证，凭证里声明这次调用
被允许的 scope 与字段；工具执行前独立验签自核，而不是盲信上游的转述。

这是 Confused Deputy 防御的第二层：第一层是 PEP 集中问 PDP 授权，
第二层是工具用签名凭证自验"这次调用确实被签给了我和这个 scope"。
密钥只有 PEP 进程持有，攻击者即使骗过 LLM 也伪造不出合法 token。

token 格式："<base64url(内容)>.<base64url(HMAC-SHA256 签名)>"。
内容明文可读（便于审计与调试），但任何篡改都会导致验签失败。
"""

import base64
import hashlib
import hmac
import json
import secrets
import time
from contextvars import ContextVar

from backend.settings import get

# 本地 PEP 和执行器同进程，重启即轮换。不会写入环境、磁盘或审计。
_PROCESS_SECRET = secrets.token_hex(32)

TOKEN_TTL_MS = 60_000  # 60 秒有效期：泄露的 token 也用不久


# 运行时生成，避免把不受信任的模型调用 ID 当成凭证绑定依据。
invocation_id = ContextVar("scope_invocation_id", default=None)


def binding(state: dict, context: dict, source: str) -> dict:
    """从当前可信执行上下文重建单次工具调用的绑定条件。"""
    call_id = invocation_id.get()
    if not call_id:
        raise PermissionError("scope_token_unbound")
    return dict(
        session=context["user"],
        version=context["version"],
        interview_id=state["id"],
        task_id=state["task_id"],
        event=context["event"],
        turn=context["turn"],
        source=source,
        invocation_id=call_id,
    )


def _secret() -> bytes:
    """优先使用部署提供的密钥，本地单进程使用独立的随机密钥。"""
    secret = get("SCOPE_TOKEN_SECRET", _PROCESS_SECRET).strip()
    if not secret:
        raise RuntimeError("SCOPE_TOKEN_SECRET not configured")
    return secret.encode()


def issue(claim: dict) -> str:
    """签发 scope token：claim + HMAC 签名，返回 "<body>.<sig>"。

    claim 至少应包含 session/actor/tool/scope/version；
    issued_at/expires_at 由本函数统一盖上，调用方不给。
    """
    claim = dict(claim)
    now = int(time.time() * 1000)
    claim["issued_at"] = now
    claim["expires_at"] = now + TOKEN_TTL_MS
    body = base64.urlsafe_b64encode(json.dumps(claim, sort_keys=True).encode())
    sig = hmac.new(_secret(), body, hashlib.sha256).digest()
    return f"{body.decode()}.{base64.urlsafe_b64encode(sig).decode()}"


def verify(token: str) -> dict | None:
    """验签 + 验过期；任何一步失败（含密钥未配置）返回 None（fail-closed）。

    返回的 claim 是解码后的内容；调用方还需自行核对
    tool/session/scope 等字段是否与当前调用一致。
    """
    if not isinstance(token, str) or token.count(".") != 1:
        return None
    try:
        secret = _secret()
    except RuntimeError:
        return None  # 密钥未配置：无法验签，一律拒绝
    try:
        body, sig = token.split(".", 1)
        expected = hmac.new(secret, body.encode(), hashlib.sha256).digest()
        if not hmac.compare_digest(base64.urlsafe_b64decode(sig), expected):
            return None  # 签名不符：伪造或篡改
        claim = json.loads(base64.urlsafe_b64decode(body))
        if not isinstance(claim, dict) or type(claim.get("expires_at")) is not int:
            return None
        if claim["expires_at"] <= int(time.time() * 1000):
            return None  # 过期
        return claim
    except (ValueError, KeyError, TypeError, json.JSONDecodeError):
        return None
