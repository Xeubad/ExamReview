"""查询 GitHub Releases/Tags，判断是否有比当前版本更新的发布。"""

from __future__ import annotations

import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

from ..config import (
    GITHUB_REPO,
    UPDATE_CHECK_TIMEOUT_SECONDS,
    UPDATE_CHECK_TTL_SECONDS,
)
from ..version import APP_VERSION

_SEMVER_RE = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)(?:[-+].*)?$")
_LOCK = threading.Lock()
_CACHE: dict[str, object] = {"expires": 0.0, "payload": None}


class UpdateCheckError(RuntimeError):
    pass


def parse_version(value: str | None) -> tuple[int, int, int] | None:
    match = _SEMVER_RE.match((value or "").strip())
    if not match:
        return None
    return tuple(int(part) for part in match.groups())


def is_newer(latest: str | None, current: str = APP_VERSION) -> bool:
    latest_version = parse_version(latest)
    current_version = parse_version(current)
    return bool(latest_version and current_version and latest_version > current_version)


def _github_get(url: str):
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": f"ExamReview/{APP_VERSION}",
    }
    token = os.getenv("GITHUB_TOKEN", "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(request, timeout=UPDATE_CHECK_TIMEOUT_SECONDS) as response:
        raw = response.read(200_000)
    return json.loads(raw.decode("utf-8"))


def _fetch_latest(repo: str) -> dict:
    base = f"https://api.github.com/repos/{repo}"
    release = None
    try:
        release = _github_get(f"{base}/releases/latest")
    except urllib.error.HTTPError as exc:
        if exc.code != 404:
            raise UpdateCheckError(f"GitHub 返回 {exc.code}") from exc
    if isinstance(release, dict) and release.get("tag_name"):
        return {
            "latest": str(release["tag_name"]),
            "release_url": release.get("html_url"),
            "published_at": release.get("published_at"),
            "notes": (release.get("body") or "")[:2000],
        }
    tags = _github_get(f"{base}/tags?per_page=30")
    if not isinstance(tags, list):
        raise UpdateCheckError("GitHub 标签格式不正确")
    candidates = [
        str(item.get("name"))
        for item in tags
        if isinstance(item, dict) and parse_version(item.get("name"))
    ]
    if not candidates:
        return {"latest": None, "release_url": f"https://github.com/{repo}/releases",
                "published_at": None, "notes": ""}
    latest = max(candidates, key=lambda item: parse_version(item))
    return {
        "latest": latest,
        "release_url": f"https://github.com/{repo}/releases/tag/{latest}",
        "published_at": None,
        "notes": "",
    }


def _payload(release: dict) -> dict:
    latest = release.get("latest")
    return {
        "current": APP_VERSION,
        "latest": latest,
        "has_update": is_newer(latest, APP_VERSION),
        "release_url": release.get("release_url"),
        "published_at": release.get("published_at"),
        "notes": release.get("notes") or "",
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "error": None,
    }


def check_for_update(force: bool = False) -> dict:
    now = time.monotonic()
    with _LOCK:
        cached = _CACHE.get("payload")
        if not force and cached and float(_CACHE.get("expires", 0)) > now:
            return dict(cached)
        if not GITHUB_REPO:
            payload = {
                "current": APP_VERSION,
                "latest": None,
                "has_update": False,
                "release_url": None,
                "published_at": None,
                "notes": "",
                "checked_at": datetime.now(timezone.utc).isoformat(),
                "error": "未配置 GITHUB_REPO，已关闭更新检查",
            }
            _CACHE.update(expires=now + UPDATE_CHECK_TTL_SECONDS, payload=payload)
            return dict(payload)
        try:
            payload = _payload(_fetch_latest(GITHUB_REPO))
        except Exception as exc:  # 网络/限流/解析失败都不能影响平台使用
            error = "检查更新失败，请稍后再试"
            if isinstance(cached, dict):
                payload = {**cached, "error": error}
            else:
                payload = {
                    "current": APP_VERSION,
                    "latest": None,
                    "has_update": False,
                    "release_url": None,
                    "published_at": None,
                    "notes": "",
                    "checked_at": datetime.now(timezone.utc).isoformat(),
                    "error": error,
                }
            # 失败结果只短暂缓存，避免刷新/重试时反复打 GitHub。
            _CACHE.update(expires=now + 60, payload=payload)
            return dict(payload)
        _CACHE.update(expires=now + UPDATE_CHECK_TTL_SECONDS, payload=payload)
        return dict(payload)


def clear_cache() -> None:
    with _LOCK:
        _CACHE.update(expires=0.0, payload=None)
