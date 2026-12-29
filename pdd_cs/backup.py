"""无需初始化业务表的 SQLite 在线备份，适合升级前运行。"""
from __future__ import annotations

import os
import sqlite3
import tempfile
import time
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path


@contextmanager
def private_output(destination: Path) -> Iterator[Path]:
    """同目录私有临时文件。写入完成前不可见，发布时也不覆盖已有文件。"""
    destination = destination.absolute()
    if destination.exists() or destination.is_symlink():
        raise FileExistsError(f"目标已存在，请换一个文件名：{destination}")
    destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, name = tempfile.mkstemp(prefix=".pdd-backup-", suffix=".tmp", dir=destination.parent)
    os.close(fd)
    pending = Path(name)
    try:
        yield pending
        os.link(pending, destination)
    finally:
        pending.unlink(missing_ok=True)
        for suffix in ("-wal", "-shm", "-journal"):
            Path(name + suffix).unlink(missing_ok=True)


def backup_database(source: Path, destination: Path, *, timeout: float = 120.0) -> Path:
    """从只读连接复制含 WAL 在内的一致快照，完整性通过后才发布，拒绝覆盖。"""
    source = source.resolve(strict=True)
    if not source.is_file() or source.stat().st_size == 0:
        raise ValueError("源数据库为空或路径无效")
    deadline = time.monotonic() + timeout

    def check_time(_status: int, _remaining: int, _total: int) -> None:
        if time.monotonic() > deadline:
            raise TimeoutError("数据库持续繁忙，备份超时，请稍后重试")

    with private_output(destination) as pending:
        with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as origin:
            with closing(sqlite3.connect(pending)) as snapshot:
                origin.backup(snapshot, pages=256, progress=check_time, sleep=0.1)
                if snapshot.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
                    raise sqlite3.DatabaseError("备份完整性检查未通过")
    return destination
