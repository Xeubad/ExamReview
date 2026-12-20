"""平台自更新：主应用与 update_agent 共用的文件控制协议。

控制目录位于数据库同目录的 update/：
- heartbeat  代理存活标记（mtime 即最近心跳）
- request    主应用写入的更新请求，只应存在一个
- status     代理写入的当前/最近一次更新状态

所有文件用「临时文件 + os.replace」原子写入，容器之间通过数据卷共享。
"""

from __future__ import annotations

import json
import os
import tempfile
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from .. import db

ACTIVE_PHASES = ("queued", "backing_up", "pulling", "restarting")
HEARTBEAT_MAX_AGE_SECONDS = 15


class UpdateUnavailable(RuntimeError):
    """当前部署没有可用的更新代理（如本地开发或直接 docker run）。"""


class UpdateBusy(RuntimeError):
    """已有更新请求或更新正在进行。"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def control_directory() -> Path:
    return Path(db.DATABASE_PATH).parent / "update"


def _path(name: str) -> Path:
    return control_directory() / name


def _atomic_write(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        # 文件由 root 代理和 UID 1000 主应用交叉读写，必须跨进程可读。
        os.chmod(temp_name, 0o644)
        os.replace(temp_name, path)
    except BaseException:
        Path(temp_name).unlink(missing_ok=True)
        raise


def _read_json(path: Path) -> dict | None:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, OSError, json.JSONDecodeError):
        return None
    return payload if isinstance(payload, dict) else None


def agent_available() -> bool:
    try:
        age = time.time() - _path("heartbeat").stat().st_mtime
    except OSError:
        return False
    return 0 <= age <= HEARTBEAT_MAX_AGE_SECONDS


def touch_heartbeat() -> None:
    _atomic_write(_path("heartbeat"), {"at": _now(), "pid": os.getpid()})


def read_status() -> dict | None:
    return _read_json(_path("status"))


def write_status(payload: dict) -> None:
    _atomic_write(_path("status"), payload)


def read_request() -> dict | None:
    return _read_json(_path("request"))


def effective_status() -> dict | None:
    """代理尚未接管请求时，把 request 直接呈现为 queued。

    这样主应用不需要在写 request 之后再覆盖 status，避免与代理写进度产生竞态。
    """
    status = read_status()
    request = read_request()
    if request and (
        not isinstance(status, dict)
        or status.get("request_id") != request.get("request_id")
    ):
        return {
            **request,
            "phase": "queued",
            "step": "已提交更新请求，等待更新代理处理",
            "detail": "",
            "backup": None,
            "changed": None,
            "updated_at": _now(),
            "finished_at": None,
        }
    return status if isinstance(status, dict) else None


def clear_request() -> None:
    _path("request").unlink(missing_ok=True)


def request_update(target_version: str, from_version: str, requested_by: str) -> dict:
    """校验代理与并发状态，写入唯一的更新请求并立刻返回 queued 状态。"""
    if not agent_available():
        raise UpdateUnavailable("当前部署未启用自动更新（缺少 updater 服务或代理未运行）")
    current = read_status()
    if _path("request").exists() or (
        isinstance(current, dict) and current.get("phase") in ACTIVE_PHASES
    ):
        raise UpdateBusy("已有更新任务正在进行或排队")
    request = {
        "request_id": uuid.uuid4().hex,
        "target_version": target_version,
        "from_version": from_version,
        "requested_by": requested_by,
        "requested_at": _now(),
    }
    path = _path("request")
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
    except FileExistsError as exc:
        # 两个管理员同时点击时，O_EXCL 只允许一个请求写入成功。
        raise UpdateBusy("已有更新任务正在进行或排队") from exc
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(request, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(path, 0o644)
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    return request


def reset_runtime() -> None:
    """测试与本地清理用：移除控制文件。"""
    for name in ("request", "status", "heartbeat"):
        _path(name).unlink(missing_ok=True)
