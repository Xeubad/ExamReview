"""单用户 Bearer token 认证及按客户端 IP 的失败限流。"""

import secrets
import threading
import time
from collections import OrderedDict, deque

from fastapi import Header, HTTPException, Request

from .config import APP_TOKEN

_FAILURE_LIMIT = 10
_WINDOW_SECONDS = 60
_MAX_CLIENTS = 4096
_failures: OrderedDict[str, deque[float]] = OrderedDict()
_lock = threading.Lock()


def require_token(request: Request, authorization: str | None = Header(default=None)) -> bool:
    if not APP_TOKEN:
        raise HTTPException(status_code=500, detail="服务端未配置 APP_TOKEN")
    # 默认使用实际连接地址；如在反向代理后部署，需在代理层按真实 IP 限流。
    client = request.client.host if request.client else "unknown"
    now = time.monotonic()
    with _lock:
        attempts = _failures.get(client)
        if attempts is not None:
            while attempts and now - attempts[0] >= _WINDOW_SECONDS:
                attempts.popleft()
            if len(attempts) >= _FAILURE_LIMIT:
                retry_after = max(1, int(_WINDOW_SECONDS - (now - attempts[0])) + 1)
                raise HTTPException(status_code=429, detail="认证失败次数过多，请稍后重试", headers={"Retry-After": str(retry_after)})
        token = authorization[len("Bearer "):].strip() if authorization and authorization.startswith("Bearer ") else ""
        if not secrets.compare_digest(token.encode("utf-8"), APP_TOKEN.encode("utf-8")):
            if attempts is None:
                if len(_failures) >= _MAX_CLIENTS:
                    _failures.popitem(last=False)
                attempts = _failures[client] = deque()
            attempts.append(now)
            _failures.move_to_end(client)
            raise HTTPException(status_code=401, detail="token 无效或缺失")
        _failures.pop(client, None)
    return True
