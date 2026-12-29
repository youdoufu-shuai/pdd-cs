"""每个正式数据目录只允许运行一个接待进程。只读诊断、备份和演示不抢锁。"""
from __future__ import annotations

import errno
import os
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator


class RunLockError(RuntimeError):
    """无法保证当前实例独占接待目录。"""


@contextmanager
def exclusive_run(data_dir: Path) -> Iterator[None]:
    """使用操作系统文件锁。崩溃后内核自动释放，保留空文件避免删除 / 重建的竞态。"""
    path = data_dir / ".pdd-cs.lock"
    try:
        handle = path.open("a+b")
    except OSError as exc:
        raise RunLockError(f"无法打开接待锁，请检查数据目录权限（{path}）") from exc
    with handle:
        try:
            if os.name == "nt":
                import msvcrt

                if os.fstat(handle.fileno()).st_size == 0:
                    handle.write(b"\0")
                    handle.flush()
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            if exc.errno in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                raise RunLockError(
                    f"已有接待进程使用数据目录 {data_dir}，请使用原工作台，或先停止原进程。"
                ) from exc
            raise RunLockError(f"无法锁定接待目录 {data_dir}，请检查文件系统和权限") from exc
        yield
