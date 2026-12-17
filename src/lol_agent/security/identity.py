import hashlib
import json
import re


def user_key(identity: str) -> str:
    if not identity.strip():
        raise ValueError("缺少用户标识")
    return hashlib.sha256(identity.encode()).hexdigest()


def thread_key(identity: str, session: str) -> str:
    if not re.fullmatch(r"[\w-]{1,80}", session):
        raise ValueError("会话名需为 1 到 80 位字母、数字、下划线或连字符")
    return hashlib.sha256(json.dumps([identity, session], ensure_ascii=False).encode()).hexdigest()
