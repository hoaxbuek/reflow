"""对局只读分享令牌：用 JWT 密钥派生 HMAC 签名，不写入任何服务器状态。

令牌结构：base64url(JSON 负载) + "." + base64url(HMAC-SHA256)，
只允许读取一局对局，过期后失效，且不能用于任何写操作。
"""
import base64
import hashlib
import hmac
import json
import time
from typing import Any

from lol_agent.core.config import Settings

VERSION = 1
DEFAULT_TTL_SECONDS = 7 * 24 * 3600
MAX_GAME_ID = 20
_CONTEXT = b"reflow-share."


class ShareError(Exception):
    def __init__(self, message: str, status: int):
        super().__init__(message)
        self.message = message
        self.status = status


def _b64encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _b64decode(text: str) -> bytes:
    padding = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + padding)


def _secret(settings: Settings) -> bytes:
    secret = (settings.auth.jwt_secret or "").strip()
    if not secret:
        raise ShareError("未配置 LOL_JWT_SECRET，无法生成或校验分享链接。", 503)
    return secret.encode("utf-8")


def _signature(secret: bytes, payload: str) -> str:
    return _b64encode(hmac.new(secret, _CONTEXT + payload.encode("ascii"), hashlib.sha256).digest())


def issue_share(settings: Settings, user: str, game_id: str, *,
                ttl_seconds: int = DEFAULT_TTL_SECONDS, now: int | None = None,
                owner: str | None = None) -> dict:
    if not game_id.isdigit() or len(game_id) > MAX_GAME_ID:
        raise ShareError("分享的对局编号无效。", 400)
    if ttl_seconds <= 0:
        raise ShareError("分享链接的有效期无效。", 400)
    if owner is not None and (len(owner) != 64 or any(c not in "0123456789abcdef" for c in owner)):
        raise ShareError("分享的对局归属无效。", 400)
    secret = _secret(settings)
    issued = int(now if now is not None else time.time())
    payload = {"v": VERSION, "sub": user, "game_id": game_id, "exp": issued + int(ttl_seconds)}
    if owner:
        payload["own"] = owner
    encoded = _b64encode(json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
    return {"token": f"{encoded}.{_signature(secret, encoded)}", "expires_at": payload["exp"]}


def read_share(settings: Settings, token: str, *, now: int | None = None) -> dict:
    if not isinstance(token, str) or len(token) > 2048 or token.count(".") != 1:
        raise ShareError("分享链接无效。", 403)
    encoded, signature = token.split(".", 1)
    secret = _secret(settings)
    # 先比签名再解析内容，避免把未经验证的数据当作输入。
    if not hmac.compare_digest(signature, _signature(secret, encoded)):
        raise ShareError("分享链接无效。", 403)
    try:
        payload: Any = json.loads(_b64decode(encoded).decode("utf-8"))
    except (ValueError, UnicodeError):
        raise ShareError("分享链接无效。", 403) from None
    if not isinstance(payload, dict) or payload.get("v") != VERSION:
        raise ShareError("分享链接无效。", 403)
    instant = int(now if now is not None else time.time())
    expires = payload.get("exp")
    if type(expires) is not int:
        raise ShareError("分享链接无效。", 403)
    if expires <= instant:
        raise ShareError("分享链接已过期，请重新生成。", 410)
    game_id = payload.get("game_id")
    if not isinstance(game_id, str) or not game_id.isdigit() or len(game_id) > MAX_GAME_ID:
        raise ShareError("分享链接无效。", 403)
    subject = payload.get("sub")
    if not isinstance(subject, str) or not subject or len(subject) > 200:
        raise ShareError("分享链接无效。", 403)
    owner = payload.get("own")
    if owner is not None and (
        not isinstance(owner, str) or len(owner) != 64 or any(c not in "0123456789abcdef" for c in owner)
    ):
        raise ShareError("分享链接无效。", 403)
    result = {"v": VERSION, "sub": subject, "game_id": game_id, "exp": expires}
    if owner:
        result["owner"] = owner
    return result
