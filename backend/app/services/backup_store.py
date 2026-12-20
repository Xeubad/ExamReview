"""自动备份快照的创建与保留策略。

手动下载备份仍由 routers/backup.py 直接生成临时文件；这里只管理服务端
在恢复、更新等破坏性操作前自动留下的快照，放在数据库同目录的 backups/。
"""

from __future__ import annotations

import re
import sqlite3
import time
from datetime import datetime
from pathlib import Path

from .. import db
from ..config import BACKUP_KEEP_COUNT, BACKUP_MAX_AGE_DAYS

SNAPSHOT_PREFIXES = ("pre-restore-", "pre-update-", "pre-manual-")


def backup_directory() -> Path:
    return Path(db.DATABASE_PATH).parent / "backups"


def _snapshot_files(directory: Path) -> list[Path]:
    if not directory.is_dir():
        return []
    files = [
        path
        for path in directory.iterdir()
        if path.is_file()
        and path.suffix == ".db"
        and path.name.startswith(SNAPSHOT_PREFIXES)
    ]
    return sorted(files, key=lambda path: (path.stat().st_mtime, path.name), reverse=True)


def prune_snapshots(
    directory: Path | None = None,
    keep_count: int | None = None,
    max_age_days: int | None = None,
) -> list[str]:
    """删除过早或超过保留份数的自动快照，始终保留最新一份。"""
    folder = Path(directory) if directory is not None else backup_directory()
    files = _snapshot_files(folder)
    if len(files) <= 1:
        return []
    keep = max(1, keep_count if keep_count is not None else BACKUP_KEEP_COUNT)
    max_age = max(1, max_age_days if max_age_days is not None else BACKUP_MAX_AGE_DAYS)
    cutoff = time.time() - max_age * 86400
    removed: list[str] = []
    for index, path in enumerate(files):
        if index == 0:
            continue
        old = path.stat().st_mtime < cutoff
        if index >= keep or old:
            path.unlink()
            removed.append(path.name)
    return removed


def create_snapshot(reason: str = "manual") -> Path | None:
    """用 SQLite 在线备份 API 生成一致快照，然后清理旧快照。

    数据库尚未创建时返回 None（首次启动没有可备份的内容）。
    """
    source_path = Path(db.DATABASE_PATH)
    if not source_path.exists():
        return None
    slug = re.sub(r"[^a-zA-Z0-9_-]+", "-", reason).strip("-") or "manual"
    folder = backup_directory()
    folder.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    target = folder / f"pre-{slug}-{stamp}.db"
    suffix = 1
    while target.exists():
        target = folder / f"pre-{slug}-{stamp}-{suffix}.db"
        suffix += 1
    source = sqlite3.connect(source_path)
    try:
        destination = sqlite3.connect(target)
        try:
            source.backup(destination)
        finally:
            destination.close()
    except BaseException:
        target.unlink(missing_ok=True)
        raise
    finally:
        source.close()
    prune_snapshots()
    return target
