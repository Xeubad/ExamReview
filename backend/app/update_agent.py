"""独立更新代理：在 updater sidecar 中执行平台一键更新。

主应用没有 docker.sock；本进程是 root，按控制文件执行：
1. 用 SQLite 在线备份 API 给当前数据库留快照；
2. `docker compose pull exam` 拉取镜像；
3. 记录旧镜像、`docker compose up -d --remove-orphans exam` 应用新配置并重启；
4. 等待容器健康；失败时把旧镜像重新打回标签并恢复服务。

状态写入数据卷的 update/status，主应用读取后供页面轮询。
"""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from .services import backup_store, update_control
from .version import APP_VERSION

DEFAULT_DEPLOY_DIR = "/opt/examreview"
HEALTH_TIMEOUT_SECONDS = 150
IMAGE_PULL_TIMEOUT_SECONDS = 900
COMPOSE_UP_TIMEOUT_SECONDS = 300
# 与 Dockerfile 里的 appuser 一致；数据卷目录在 root 代理与主应用间共享。
APP_UID = 1000
APP_GID = 1000


def _env(name: str, default: str) -> str:
    value = os.getenv(name, "").strip()
    return value or default


def target_container() -> str:
    return _env("UPDATE_TARGET_CONTAINER", "exam-review")


def compose_service() -> str:
    return _env("UPDATE_COMPOSE_SERVICE", "exam")


def deploy_dir() -> Path:
    return Path(_env("EXAM_DEPLOY_DIR", DEFAULT_DEPLOY_DIR)).resolve()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _run(args: list[str], timeout: int) -> subprocess.CompletedProcess[str]:
    return subprocess.run(args, capture_output=True, text=True, timeout=timeout)


def _docker(*args: str, timeout: int = 30) -> subprocess.CompletedProcess[str]:
    return _run(["docker", *args], timeout=timeout)


def _compose(deploy: Path, *args: str, timeout: int = 60) -> subprocess.CompletedProcess[str]:
    compose_file = deploy / "docker" / "compose.yaml"
    if not compose_file.is_file():
        raise FileNotFoundError(f"找不到 compose 文件：{compose_file}")
    env_file = deploy / "docker" / ".env"
    base = ["docker", "compose", "-f", str(compose_file)]
    if env_file.is_file():
        # 代理的 cwd 是 /app，显式指定部署目录里的 .env，确保应用最新配置。
        base += ["--env-file", str(env_file)]
    return _run(
        [*base, *args],
        timeout=timeout,
    )


def _output(result: subprocess.CompletedProcess[str] | None, limit: int = 1500) -> str:
    if result is None:
        return ""
    text = "\n".join(part.strip() for part in (result.stdout, result.stderr) if part and part.strip())
    if len(text) > limit:
        return "…" + text[-limit:]
    return text


def _create_backup() -> Path | None:
    """以主应用 UID 生成快照，避免 root 打开 SQLite 后留下 root 所有的 WAL/SHM。

    本地以普通用户运行时代理本身就有权限，直接调用即可；只有 root 代理需要降权。
    """
    if os.geteuid() != 0:
        return backup_store.create_snapshot("update")
    script = (
        "from backend.app.services.backup_store import create_snapshot; "
        "path = create_snapshot('update'); print(path or '')"
    )
    project_root = Path(__file__).resolve().parents[2]
    try:
        result = subprocess.run(
            [sys.executable, "-c", script],
            capture_output=True,
            text=True,
            timeout=120,
            user=APP_UID,
            group=APP_GID,
            cwd=str(project_root),
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise RuntimeError(f"以主应用用户 {APP_UID} 执行备份失败：{exc}") from exc
    if result.returncode != 0:
        detail = _output(result, limit=500)
        raise RuntimeError(f"以主应用用户 {APP_UID} 执行备份失败：{detail or result.returncode}")
    lines = [line.strip() for line in result.stdout.splitlines() if line.strip()]
    return Path(lines[-1]) if lines else None


def _describe_failure(step: str, result: subprocess.CompletedProcess[str] | None = None) -> str:
    detail = _output(result)
    return f"{step}失败" + (f"：{detail}" if detail else "")


def _rollback_ref(image_ref: str) -> str:
    """给旧镜像打一个不覆盖当前标签的回滚标签。"""
    if "@" in image_ref:
        return "examreview-update-rollback:local"
    slash = image_ref.rfind("/")
    colon = image_ref.rfind(":")
    if colon > slash:
        return f"{image_ref[:colon]}:update-rollback"
    return f"{image_ref}:update-rollback"


def _wait_healthy(container: str) -> tuple[bool, str]:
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


def _running_version(container: str) -> str | None:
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
) -> tuple[bool, str]:
    """把旧镜像重新打回服务标签，强制重建容器并等待健康。"""
    steps: list[str] = []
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


def process_request(request: dict, deploy: Path | None = None) -> None:
    """执行一次更新请求；所有异常都尽量转成 failed 状态，而不是让代理退出。"""
    deploy = deploy or deploy_dir()
    container = target_container()
    service = compose_service()
    base = {
        "request_id": str(request.get("request_id") or ""),
        "target_version": str(request.get("target_version") or ""),
        "from_version": str(request.get("from_version") or APP_VERSION),
        "requested_by": str(request.get("requested_by") or ""),
        "requested_at": request.get("requested_at"),
        "backup": None,
        "changed": None,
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
        update_control.write_status(payload)

    if not base["request_id"]:
        publish("failed", "更新失败", "更新请求缺少 request_id")
        return

    old_image_id = ""
    image_ref = ""
    rollback_ref = ""

    def fail(step: str, detail: str, result: subprocess.CompletedProcess[str] | None = None) -> None:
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
            backup = _create_backup()
            base["backup"] = backup.name if backup else None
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
            fail("读取当前容器信息", inspect)
            return
        lines = [line.strip() for line in inspect.stdout.splitlines() if line.strip()]
        if len(lines) < 2:
            fail("读取当前容器信息", "无法解析容器镜像信息")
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
            _, rollback_detail = _rollback(
                deploy, container, image_ref, old_image_id, rollback_ref
            )
            fail("应用新镜像", f"{detail}；{rollback_detail}")
            return

        healthy, state = _wait_healthy(container)
        if not healthy:
            logs = _docker("logs", "--tail", "80", container, timeout=30)
            detail = f"新镜像健康检查未通过（{state}）"
            if _output(logs):
                detail = f"{detail}：{_output(logs)}"
            _, rollback_detail = _rollback(
                deploy, container, image_ref, old_image_id, rollback_ref
            )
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


def _heartbeat_loop(stop: threading.Event) -> None:
    while not stop.wait(2):
        try:
            update_control.touch_heartbeat()
        except Exception:
            pass


def _initial_status() -> None:
    status = update_control.read_status()
    request = update_control.read_request()
    if not isinstance(status, dict):
        return
    same_request = bool(request) and status.get("request_id") == request.get("request_id")
    if status.get("phase") in ("done", "failed") and same_request:
        # 代理写完终态后、清 request 前退出：不要把同一次请求再执行一遍。
        update_control.clear_request()
        return
    if status.get("phase") in update_control.ACTIVE_PHASES:
        if request:
            update_control.clear_request()
        update_control.write_status(
            {
                **status,
                "phase": "failed",
                "step": "更新已中断",
                "detail": "更新代理重启，未完成的更新已中止，请检查服务状态后重试",
                "updated_at": _now(),
                "finished_at": _now(),
            }
        )


def _prepare_shared_directories() -> None:
    """控制目录与备份目录必须让主应用 UID 1000 可读写。"""
    for folder in (update_control.control_directory(), backup_store.backup_directory()):
        folder.mkdir(parents=True, exist_ok=True)
        try:
            os.chown(folder, APP_UID, APP_GID)
            os.chmod(folder, 0o775)
        except OSError as exc:
            print(f"update agent: 无法调整 {folder} 权限: {exc}", file=sys.stderr, flush=True)


def main() -> int:
    update_control.control_directory().mkdir(parents=True, exist_ok=True)
    _prepare_shared_directories()
    _initial_status()
    try:
        update_control.touch_heartbeat()
    except OSError as exc:
        print(f"update agent: 无法写入心跳文件: {exc}", file=sys.stderr)
        return 1
    stop = threading.Event()
    threading.Thread(target=_heartbeat_loop, args=(stop,), daemon=True).start()
    print("update agent ready", flush=True)
    while True:
        try:
            request = update_control.read_request()
            if request:
                try:
                    process_request(request)
                finally:
                    update_control.clear_request()
        except Exception as exc:  # 单次失败不能让代理退出
            print(f"update agent: {exc}", file=sys.stderr, flush=True)
        time.sleep(2)


if __name__ == "__main__":
    raise SystemExit(main())
