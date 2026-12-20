#!/usr/bin/env python3
"""ExamReview 宿主机更新代理（systemd 服务，仅使用 Python 标准库）。

主应用容器不接触 Docker；本进程运行在 VPS 宿主机（root），通过共享的
`docker/data/update/` 文件与主应用通信：

1. 读取主应用管理员写入的 request；
2. 在 exam 容器内以应用 UID 执行 SQLite 在线备份；
3. 在宿主机执行 `docker compose pull exam` 拉取 GHCR 镜像；
4. 记录旧镜像、`docker compose up -d --remove-orphans exam` 重建主应用；
5. 等待健康检查，失败时把旧镜像重新打回标签并回滚；
6. 把进度写入 status，由主应用页面轮询展示。

部署脚本会把本文件放到 `<部署目录>/updater/host_updater.py` 并安装
`examreview-updater.service`。更新本文件后需要重启该 systemd 服务。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

DEFAULT_DEPLOY_DIR = "/opt/examreview"
HEALTH_TIMEOUT_SECONDS = 150
IMAGE_PULL_TIMEOUT_SECONDS = 900
COMPOSE_UP_TIMEOUT_SECONDS = 300
# 与 Dockerfile 里的 appuser 一致；数据卷目录在 root 代理与主应用间共享。
APP_UID = 1000
APP_GID = 1000
EXECUTOR = "host-systemd"
ACTIVE_PHASES = ("queued", "backing_up", "pulling", "restarting")


def _env(name: str, default: str) -> str:
    value = os.getenv(name, "").strip()
    return value or default


def target_container() -> str:
    return _env("UPDATE_TARGET_CONTAINER", "exam-review")


def compose_service() -> str:
    return _env("UPDATE_COMPOSE_SERVICE", "exam")


def deploy_dir() -> Path:
    return Path(_env("EXAM_DEPLOY_DIR", DEFAULT_DEPLOY_DIR)).resolve()


def data_dir(deploy: Path) -> Path:
    return deploy / "docker" / "data"


def update_dir(deploy: Path) -> Path:
    return data_dir(deploy) / "update"


def backup_dir(deploy: Path) -> Path:
    return data_dir(deploy) / "backups"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _path(deploy: Path, name: str) -> Path:
    return update_dir(deploy) / name


def _atomic_write(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temp_name, 0o644)
        os.replace(temp_name, path)
    except BaseException:
        Path(temp_name).unlink(missing_ok=True)
        raise


def _read_json(path: Path) -> Optional[dict]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, OSError, json.JSONDecodeError):
        return None
    return payload if isinstance(payload, dict) else None


def read_status(deploy: Path) -> Optional[dict]:
    return _read_json(_path(deploy, "status"))


def write_status(deploy: Path, payload: dict) -> None:
    _atomic_write(_path(deploy, "status"), payload)


def read_request(deploy: Path) -> Optional[dict]:
    return _read_json(_path(deploy, "request"))


def clear_request(deploy: Path) -> None:
    _path(deploy, "request").unlink(missing_ok=True)


def touch_heartbeat(deploy: Path) -> None:
    _atomic_write(_path(deploy, "heartbeat"), {"at": _now(), "pid": os.getpid()})


def _run(args: list, timeout: int) -> subprocess.CompletedProcess:
    return subprocess.run(args, capture_output=True, text=True, timeout=timeout)


def _docker(*args: str, timeout: int = 30) -> subprocess.CompletedProcess:
    return _run(["docker", *args], timeout=timeout)


def _compose(deploy: Path, *args: str, timeout: int = 60) -> subprocess.CompletedProcess:
    compose_file = deploy / "docker" / "compose.yaml"
    if not compose_file.is_file():
        raise FileNotFoundError(f"找不到 compose 文件：{compose_file}")
    env_file = deploy / "docker" / ".env"
    base = ["docker", "compose", "-f", str(compose_file)]
    if env_file.is_file():
        base += ["--env-file", str(env_file)]
    return _run([*base, *args], timeout=timeout)


def _output(result: Optional[subprocess.CompletedProcess], limit: int = 1500) -> str:
    if result is None:
        return ""
    text = "\n".join(part.strip() for part in (result.stdout, result.stderr) if part and part.strip())
    if len(text) > limit:
        return "…" + text[-limit:]
    return text


def _describe_failure(step: str, result: Optional[subprocess.CompletedProcess] = None) -> str:
    detail = _output(result)
    return f"{step}失败" + (f"：{detail}" if detail else "")


def _create_backup(deploy: Path) -> Optional[str]:
    """通过 exam 容器（UID 1000）执行 SQLite 在线备份，避免 root 生成 WAL/SHM 文件。"""
    script = (
        "from backend.app.services.backup_store import create_snapshot; "
        "path = create_snapshot('update'); print(str(path) if path else '')"
    )
    result = _compose(
        deploy,
        "exec",
        "-T",
        compose_service(),
        "python",
        "-c",
        script,
        timeout=120,
    )
    if result.returncode != 0:
        raise RuntimeError(_describe_failure("备份数据库", result))
    lines = [line.strip() for line in result.stdout.splitlines() if line.strip()]
    return Path(lines[-1]).name if lines else None


def _rollback_ref(image_ref: str) -> str:
    """给旧镜像打一个不覆盖当前标签的回滚标签。"""
    if "@" in image_ref:
        return "examreview-update-rollback:local"
    slash = image_ref.rfind("/")
    colon = image_ref.rfind(":")
    if colon > slash:
        return f"{image_ref[:colon]}:update-rollback"
    return f"{image_ref}:update-rollback"


def _wait_healthy(container: str) -> tuple:
    deadline = time.monotonic() + HEALTH_TIMEOUT_SECONDS
    last = "unknown"
    while time.monotonic() < deadline:
        result = _docker(
            "inspect",
            "--format",
            "{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}",
            container,
            timeout=15,
        )
        last = result.stdout.strip() if result.returncode == 0 else "missing"
        if last == "healthy":
            return True, last
        if last == "running":
            # 兼容没有 HEALTHCHECK 的自定义镜像。
            return True, last
        if last in ("unhealthy", "exited", "dead", "missing"):
            return False, last
        time.sleep(2)
    return False, last


def _running_version(container: str) -> Optional[str]:
    result = _docker(
        "exec",
        container,
        "python",
        "-c",
        "from backend.app.version import APP_VERSION; print(APP_VERSION)",
        timeout=20,
    )
    if result.returncode != 0:
        return None
    return result.stdout.strip() or None


def _rollback(
    deploy: Path,
    container: str,
    image_ref: str,
    old_image_id: str,
    rollback_ref: str,
) -> tuple:
    """把旧镜像重新打回服务标签，强制重建容器并等待健康。"""
    steps: list = []
    tagged = _docker("tag", old_image_id, image_ref, timeout=30)
    if tagged.returncode != 0:
        steps.append(_describe_failure("回滚镜像打标签", tagged))
        return False, "；".join(steps)
    try:
        restored = _compose(
            deploy,
            "up",
            "-d",
            "--force-recreate",
            "--remove-orphans",
            compose_service(),
            timeout=COMPOSE_UP_TIMEOUT_SECONDS,
        )
        if restored.returncode != 0:
            steps.append(_describe_failure("回滚重建容器", restored))
            return False, "；".join(steps)
        healthy, state = _wait_healthy(container)
        if not healthy:
            steps.append(f"回滚后容器状态为 {state}")
            return False, "；".join(steps)
    except subprocess.TimeoutExpired as exc:
        steps.append(f"回滚超时：{exc}")
        return False, "；".join(steps)
    finally:
        # 只是多打的一个本地标签，失败不影响主流程。
        _docker("image", "rm", rollback_ref, timeout=30)
    return True, "已回滚到备份前的镜像"


def process_request(request: dict, deploy: Optional[Path] = None) -> None:
    """执行一次更新请求；所有异常都尽量转成 failed 状态，而不是让代理退出。"""
    deploy = deploy or deploy_dir()
    container = target_container()
    service = compose_service()
    base = {
        "request_id": str(request.get("request_id") or ""),
        "target_version": str(request.get("target_version") or ""),
        "from_version": str(request.get("from_version") or ""),
        "requested_by": str(request.get("requested_by") or ""),
        "requested_at": request.get("requested_at"),
        "backup": None,
        "changed": None,
        "executor": EXECUTOR,
    }

    def publish(phase: str, step: str, detail: str = "", **extra) -> None:
        payload = {
            **base,
            "phase": phase,
            "step": step,
            "detail": detail,
            "updated_at": _now(),
            "finished_at": _now() if phase in ("done", "failed") else None,
        }
        payload.update(extra)
        write_status(deploy, payload)

    if not base["request_id"]:
        publish("failed", "更新失败", "更新请求缺少 request_id")
        return

    old_image_id = ""
    image_ref = ""
    rollback_ref = ""

    def fail(step: str, detail: str, result: Optional[subprocess.CompletedProcess] = None) -> None:
        message = detail or _describe_failure(step, result)
        if result is not None and _output(result) and _output(result) not in message:
            message = f"{message}：{_output(result)}"
        publish("failed", step, message)

    try:
        if not (deploy / "docker" / "compose.yaml").is_file():
            publish(
                "failed",
                "更新配置错误",
                f"找不到 {deploy / 'docker' / 'compose.yaml'}，请检查 EXAM_DEPLOY_DIR",
            )
            return

        publish("backing_up", "备份数据库")
        try:
            backup = _create_backup(deploy)
            base["backup"] = backup
        except Exception as exc:  # 备份失败就不能继续破坏性更新
            fail("备份数据库", f"备份失败：{exc}")
            return

        publish("pulling", "拉取最新镜像", "正在拉取 GHCR 镜像，可能需要几分钟")
        inspect = _docker(
            "inspect",
            "--format",
            "{{.Image}}\n{{.Config.Image}}",
            container,
            timeout=30,
        )
        if inspect.returncode != 0:
            fail("读取当前容器信息", "", inspect)
            return
        lines = [line.strip() for line in inspect.stdout.splitlines() if line.strip()]
        if len(lines) < 2:
            fail("读取当前容器信息", "", "无法解析容器镜像信息")
            return
        old_image_id, image_ref = lines[0], lines[1]
        rollback_ref = _rollback_ref(image_ref)

        try:
            pulled = _compose(deploy, "pull", service, timeout=IMAGE_PULL_TIMEOUT_SECONDS)
        except subprocess.TimeoutExpired:
            fail("拉取最新镜像", "拉取镜像超时")
            return
        if pulled.returncode != 0:
            fail("拉取最新镜像", "", pulled)
            return

        refreshed = _docker("image", "inspect", "--format", "{{.Id}}", image_ref, timeout=30)
        if refreshed.returncode != 0:
            fail("确认新镜像", "", refreshed)
            return
        new_image_id = refreshed.stdout.strip()
        if not new_image_id or new_image_id == old_image_id:
            publish(
                "done",
                "已是最新镜像",
                "远程镜像没有变化，无需重启服务",
                changed=False,
            )
            return

        tagged = _docker("tag", old_image_id, rollback_ref, timeout=30)
        if tagged.returncode != 0:
            fail("保存回滚镜像", "", tagged)
            return

        publish("restarting", "应用配置并重启服务", "正在用新镜像重建服务容器")
        try:
            applied = _compose(
                deploy,
                "up",
                "-d",
                "--remove-orphans",
                service,
                timeout=COMPOSE_UP_TIMEOUT_SECONDS,
            )
        except subprocess.TimeoutExpired:
            applied = None
        if applied is None or applied.returncode != 0:
            detail = "启动新镜像超时" if applied is None else _output(applied)
            if applied is not None and applied.returncode != 0:
                detail = f"启动新镜像失败：{_output(applied)}"
            _, rollback_detail = _rollback(deploy, container, image_ref, old_image_id, rollback_ref)
            fail("应用新镜像", f"{detail}；{rollback_detail}")
            return

        healthy, state = _wait_healthy(container)
        if not healthy:
            logs = _docker("logs", "--tail", "80", container, timeout=30)
            detail = f"新镜像健康检查未通过（{state}）"
            if _output(logs):
                detail = f"{detail}：{_output(logs)}"
            _, rollback_detail = _rollback(deploy, container, image_ref, old_image_id, rollback_ref)
            fail("健康检查", f"{detail}；{rollback_detail}")
            return

        # 新镜像已健康运行，清理临时回滚标签；失败也不影响服务。
        _docker("image", "rm", rollback_ref, timeout=30)
        running_version = _running_version(container)
        message = "服务已重启并通过健康检查"
        if running_version and base["target_version"] and running_version != base["target_version"]:
            message = (
                f"服务已重启并通过健康检查，但实际运行版本为 {running_version}，"
                f"与目标版本 {base['target_version']} 不一致，请检查镜像标签"
            )
        publish(
            "done",
            "更新完成",
            message,
            changed=True,
            running_version=running_version,
        )
    except Exception as exc:  # 兜底：代理进程不能因为单次请求退出
        # 已拿到旧镜像且新容器可能已启动时尽量回滚。
        if old_image_id and image_ref and rollback_ref:
            try:
                _rollback(deploy, container, image_ref, old_image_id, rollback_ref)
            except Exception:
                pass
        publish("failed", "更新异常", f"{type(exc).__name__}: {exc}")


def _heartbeat_loop(stop: threading.Event, deploy: Path) -> None:
    while not stop.wait(2):
        try:
            touch_heartbeat(deploy)
        except Exception:
            pass


def _initial_status(deploy: Path) -> None:
    status = read_status(deploy)
    request = read_request(deploy)
    if not isinstance(status, dict):
        return
    same_request = bool(request) and status.get("request_id") == request.get("request_id")
    phase = status.get("phase")
    if phase in ("done", "failed"):
        if status.get("executor") != EXECUTOR:
            # 从旧版 updater 容器迁移时清掉历史终态，避免页面一直显示旧报错。
            if same_request:
                clear_request(deploy)
            _path(deploy, "status").unlink(missing_ok=True)
            return
        if same_request:
            # 代理写完终态后、清 request 前退出：不要把同一次请求再执行一遍。
            clear_request(deploy)
        return
    if phase in ACTIVE_PHASES:
        if request:
            clear_request(deploy)
        write_status(
            deploy,
            {
                **status,
                "phase": "failed",
                "step": "更新已中断",
                "detail": "更新代理重启，未完成的更新已中止，请检查服务状态后重试",
                "updated_at": _now(),
                "finished_at": _now(),
            },
        )


def _prepare_shared_directories(deploy: Path) -> None:
    """控制目录与备份目录必须让主应用 UID 1000 可读写。"""
    for folder in (update_dir(deploy), backup_dir(deploy)):
        folder.mkdir(parents=True, exist_ok=True)
        if os.geteuid() != 0:
            continue
        try:
            os.chown(folder, APP_UID, APP_GID)
            os.chmod(folder, 0o775)
        except OSError as exc:
            print(f"host updater: 无法调整 {folder} 权限: {exc}", file=sys.stderr, flush=True)


def main() -> int:
    deploy = deploy_dir()
    update_dir(deploy).mkdir(parents=True, exist_ok=True)
    _prepare_shared_directories(deploy)
    _initial_status(deploy)
    try:
        touch_heartbeat(deploy)
    except OSError as exc:
        print(f"host updater: 无法写入心跳文件: {exc}", file=sys.stderr, flush=True)
        return 1
    stop = threading.Event()
    threading.Thread(target=_heartbeat_loop, args=(stop, deploy), daemon=True).start()
    print("host updater ready", flush=True)
    while True:
        try:
            request = read_request(deploy)
            if request:
                try:
                    process_request(request, deploy=deploy)
                finally:
                    clear_request(deploy)
        except Exception as exc:  # 单次失败不能让代理退出
            print(f"host updater: {exc}", file=sys.stderr, flush=True)
        time.sleep(2)


if __name__ == "__main__":
    raise SystemExit(main())
