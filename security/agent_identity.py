"""Agent workload identity：每个执行节点持有的短期签名凭证。

与登录用户身份（session.user/role）分离：用户证明"谁发起任务"，
agent 凭证证明"哪个工作负载在执行、被授予哪些 scope"。

凭证由可信运行时在 policy.execution 中签发根凭证，在 policy.acting
中派生为节点凭证；PEP 在执行前验签、核对绑定并消费 jti。
密钥只有 PEP 进程持有，模型或被注入的内容无法伪造。
"""

import base64
import hashlib
import hmac
import json
import secrets
import time

from backend.settings import get

_PROCESS_SECRET = secrets.token_hex(32)
AUDIENCE = "interview-agent"
ISSUER = "local-demo"
ROOT_TTL_MS = 120_000
AGENT_TTL_MS = 60_000

# 已消费的 jti -> 过期时间（毫秒）；同一凭证只能用一次。
_consumed: dict[str, int] = {}


def _secret() -> bytes:
    secret = get("AGENT_TOKEN_SECRET", _PROCESS_SECRET).strip()
    if not secret:
        raise RuntimeError("AGENT_TOKEN_SECRET not configured")
    return secret.encode()


def _encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode()


def _decode(text: str) -> bytes:
    return base64.urlsafe_b64decode(text.encode())


def issue(claim: dict, *, ttl_ms: int = AGENT_TTL_MS) -> str:
    """签发凭证：claim + HMAC-SHA256，jti/iat/exp 由本函数统一盖上。"""
    claim = dict(claim)
    now = int(time.time() * 1000)
    claim.update(
        jti=secrets.token_hex(16),
        iat=now,
        exp=now + ttl_ms,
        aud=AUDIENCE,
        iss=ISSUER,
    )
    body = _encode(json.dumps(claim, sort_keys=True, separators=(",", ":")).encode())
    sig = hmac.new(_secret(), body.encode(), hashlib.sha256).digest()
    return f"{body}.{_encode(sig)}"


def verify(token: str) -> dict | None:
    """验签、验 audience/issuer/有效期；任何失败返回 None（fail-closed）。"""
    if not isinstance(token, str) or token.count(".") != 1:
        return None
    try:
        secret = _secret()
    except RuntimeError:
        return None
    try:
        body, sig = token.split(".", 1)
        expected = hmac.new(secret, body.encode(), hashlib.sha256).digest()
        if not hmac.compare_digest(_decode(sig), expected):
            return None
        claim = json.loads(_decode(body))
        if claim.get("aud") != AUDIENCE or claim.get("iss") != ISSUER:
            return None
        if not isinstance(claim.get("exp"), int) or claim["exp"] <= int(
            time.time() * 1000
        ):
            return None
        if not isinstance(claim.get("jti"), str) or not claim["jti"]:
            return None
        return claim
    except (ValueError, KeyError, TypeError, json.JSONDecodeError, UnicodeError):
        return None


def consume(claim: dict) -> bool:
    """原子消费 jti；重复凭证一律拒绝。"""
    now = int(time.time() * 1000)
    for key, expiry in list(_consumed.items()):
        if expiry <= now:
            _consumed.pop(key, None)
    jti = claim["jti"]
    if jti in _consumed:
        return False
    _consumed[jti] = claim["exp"]
    return True


def derive(root_token: str, actor: str, *, parent: str, grants: list[str]) -> str:
    """从根凭证派生节点凭证；根凭证无效时拒绝派生。"""
    root = verify(root_token)
    if root is None or root.get("agent") != "root":
        raise PermissionError("agent_root_invalid")
    return issue(
        dict(
            agent=actor,
            parent=parent,
            session=root.get("session"),
            user=root.get("user"),
            task=root.get("task"),
            event=root.get("event"),
            version=root.get("version"),
            turn=root.get("turn"),
            grants=sorted(grants),
        )
    )
