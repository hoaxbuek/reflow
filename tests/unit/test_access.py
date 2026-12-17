from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from lol_agent.security import access


def test_auth_rate_limit_is_scoped_to_the_client_before_authentication(monkeypatch):
    request = SimpleNamespace(
        client=SimpleNamespace(host="127.0.0.1"),
        app=SimpleNamespace(state=SimpleNamespace(rate_limiter=access.RateLimiter())),
    )
    authenticate = []

    def reject(request, authorization):
        authenticate.append(authorization)
        raise HTTPException(401)

    monkeypatch.setattr(access, "_authenticate", reject)
    for index in range(60):
        with pytest.raises(HTTPException) as exc:
            access.identity(request, f"Bearer rejected-{index}")
        assert exc.value.status_code == 401
    with pytest.raises(HTTPException) as exc:
        access.identity(request, "Bearer other")
    assert exc.value.status_code == 429
    assert len(authenticate) == 60


def test_rate_limiter_reuses_capacity_after_buckets_expire(monkeypatch):
    now = 0
    monkeypatch.setattr(access, "monotonic", lambda: now)
    limiter = access.RateLimiter(max_buckets=2)
    limiter.admit(("api", "host", "first"), 1)
    limiter.admit(("api", "host", "second"), 1)
    with pytest.raises(HTTPException) as exc:
        limiter.admit(("api", "host", "third"), 1)
    assert exc.value.status_code == 429
    now = 61
    limiter.admit(("api", "host", "third"), 1)
    assert len(limiter._requests) == 1
