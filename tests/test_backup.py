"""在线快照不得影响业务库或覆盖已有文件。"""
from __future__ import annotations

import os
import sqlite3
from contextlib import closing

import pytest

from pdd_cs import __main__ as cli
from pdd_cs.backup import backup_database


def test_wal_backup_and_no_overwrite(tmp_path):
    origin = tmp_path / "原 始.db"
    target = tmp_path / "snapshots" / "snapshot.sqlite3"
    with closing(sqlite3.connect(origin)) as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("CREATE TABLE demo (id INTEGER)")
        db.execute("INSERT INTO demo VALUES (1)")
        db.commit()
        db.execute("INSERT INTO demo VALUES (2)")
        backup_database(origin, target)
        db.commit()
        with pytest.raises(FileExistsError):
            backup_database(origin, target)
        with closing(sqlite3.connect(target)) as copy:
            assert copy.execute("SELECT * FROM demo").fetchall() == [(1,)]
            assert copy.execute("PRAGMA quick_check").fetchone() == ("ok",)
        assert db.execute("SELECT COUNT(*) FROM demo").fetchone()[0] == 2
    assert not list(target.parent.glob(".pdd-backup-*"))
    if os.name == "posix":
        assert target.stat().st_mode & 0o077 == 0


def test_backup_invalid_source_is_not_published(tmp_path):
    target = tmp_path / "snapshot.sqlite3"
    with pytest.raises(FileNotFoundError):
        backup_database(tmp_path / "missing.db", target)
    bad = tmp_path / "bad.db"
    bad.write_text("invalid", encoding="utf-8")
    with pytest.raises(sqlite3.DatabaseError):
        backup_database(bad, target)
    assert not target.exists()
    assert not list(tmp_path.glob(".pdd-backup-*"))


def test_cli_backup_does_not_migrate_or_create_database(config, tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "_load_config", lambda _: config)
    src = config.data_dir / "pdd_cs.db"
    dst = tmp_path / "backup.sqlite3"
    args = ["backup", "--output", str(dst)]
    assert cli.main(args) == 1 and not src.exists()
    with closing(sqlite3.connect(src)) as db:
        db.execute("CREATE TABLE conversations(uid TEXT)")
    assert cli.main(args) == 0 and cli.main(args) == 1
    with closing(sqlite3.connect(src)) as db:
        cols = db.execute("PRAGMA table_info(conversations)").fetchall()
        assert [r[1] for r in cols] == ["uid"]
