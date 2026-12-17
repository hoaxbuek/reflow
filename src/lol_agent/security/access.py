import hmac
from collections import OrderedDict, deque
from threading import Lock
from time import monotonic

import jwt
from fastapi import Header, HTTPException, Request

class RateLimiter:
    def __init__(self, max_buckets: int = 4096):
        self.max_buckets = max_buckets
        self._lock = Lock()
        self._requests: OrderedDict[tuple[str, str, str], deque[float]] = OrderedDict()

    def admit(self, bucket: tuple[str, str, str], limit: int) -> None:
        with self._lock:
            now = monotonic()
            cutoff = now - 60
            while self._requests:
                key, oldest = next(iter(self._requests.items()))
                if oldest[-1] > cutoff:
                    break
                del self._requests[key]
            window = self._requests.get(bucket)
            if window is None:
                if len(self._requests) >= self.max_buckets:
                    raise HTTPException(429, "请求来源过多，请稍后重试")
                window = self._requests[bucket] = deque()
            while window and window[0] <= cutoff:
                window.popleft()
            if len(window) >= limit:
                raise HTTPException(429, f"每分钟最多 {limit} 次请求")
            window.append(now)
            self._requests.move_to_end(bucket)


def _authenticate(request: Request, authorization: str) -> str:
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token or len(token) > 8192:
        raise HTTPException(401, "需要有效的访问令牌")
    config = request.app.state.service.settings.auth
    user = next((name for name, secret in config.tokens.items()
                 if secret and hmac.compare_digest(token.encode(), secret.encode())), None)
    key = config.jwt_secret
    if user is None and key:
        try:
            claims = jwt.decode(token, key, algorithms=["HS256"],
                                issuer=config.jwt_issuer, audience=config.jwt_audience,
                                options={"require": ["sub", "exp", "iss", "aud"]})
            user = claims["sub"]
        except jwt.InvalidTokenError as exc:
            raise HTTPException(401, "令牌无效或过期") from exc
    if not user:
        raise HTTPException(401, "需要有效的访问令牌")
    return user


def _limited_identity(request: Request, authorization: str, group: str, limit: int) -> str:
    limiter = request.app.state.rate_limiter
    host = request.client.host if request.client else "unknown"
    limiter.admit((group, "host", host), limit * 2)
    user = _authenticate(request, authorization)
    limiter.admit((group, "user", user), limit)
    return user


def identity(request: Request, authorization: str = Header(default="")) -> str:
    return _limited_identity(request, authorization, "api", 30)


def identity_poll(request: Request, authorization: str = Header(default="")) -> str:
    return _limited_identity(request, authorization, "poll", 120)
