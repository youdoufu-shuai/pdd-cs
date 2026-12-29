"""升级旧库和按业务范围导出。仅用模拟订单、模拟消息和临时路径。"""
from __future__ import annotations

import json
import os
import sqlite3
from contextlib import closing
from datetime import timedelta

import pytest

from pdd_cs.store import Store
from pdd_cs.utils import iso, now_beijing


def test_legacy_single_shop_migration_is_atomic_and_preserves_indexes(tmp_path):
    path = tmp_path / "single.db"
    with closing(sqlite3.connect(path)) as db, db:
        db.executescript("""
            CREATE TABLE conversations(uid TEXT PRIMARY KEY, last_in_at TEXT);
            INSERT INTO conversations VALUES('u1', '2025-01-01 10:10:01');
            CREATE TABLE messages(id INTEGER PRIMARY KEY, uid TEXT, direction TEXT, msg_id TEXT, content TEXT,
                                  created_at TEXT);
            CREATE UNIQUE INDEX idx_messages_msgid ON messages(uid, msg_id);
            INSERT INTO messages VALUES(1, 'u1', 'in', 'm1', '有货吗', '2025-01-01 10:10:01');
        """)
    for _ in range(2):
        with closing(Store(path)) as store:
            assert store.pending_conversations()[0]["uid"] == "u1"
            assert not store.record_inbound(uid="u1", msg_id="m1", nickname="", role="OTHER",
                                            context_type="text", content="重复")
            assert len(store.get_messages("u1")) == 1
            assert store._conn.execute("PRAGMA quick_check").fetchone()[0] == "ok"
            assert len(store._query("SELECT name FROM sqlite_master WHERE type='table' "
                                    "AND name LIKE 'messages_legacy_%'")) == 1


def test_migration_failure_rolls_back_all_table_renames(tmp_path):
    path = tmp_path / "conflict.db"
    with closing(sqlite3.connect(path)) as db, db:
        db.executescript("""
            CREATE TABLE conversations(uid TEXT PRIMARY KEY);
            INSERT INTO conversations VALUES('buyer');
            CREATE TABLE messages(uid TEXT, direction TEXT, msg_id TEXT);
            INSERT INTO messages VALUES ('buyer','in','duplicate'), ('buyer','in','duplicate');
        """)
    with pytest.raises(sqlite3.IntegrityError):
        Store(path)
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT count(*) FROM messages").fetchone()[0] == 2
        assert db.execute("SELECT * FROM conversations").fetchone() == ("buyer",)
        assert not db.execute("SELECT name FROM sqlite_master WHERE name LIKE '%_legacy_%'").fetchall()


def test_22_reconciles_failed_attempts_without_erasing_raw_history(tmp_path):
    path = tmp_path / "multi.db"
    with closing(sqlite3.connect(path)) as db, db:
        db.executescript("""
            CREATE TABLE conversations(shop_id TEXT, uid TEXT, nickname TEXT, last_in_at TEXT, last_reply_at TEXT,
                updated_at TEXT, last_result TEXT, human_takeover_until TEXT, inbound_count INTEGER,
                outbound_count INTEGER, PRIMARY KEY(shop_id,uid));
            CREATE TABLE messages(id INTEGER PRIMARY KEY,shop_id TEXT,uid TEXT,direction TEXT,role TEXT,
                context_type TEXT,content TEXT,msg_id TEXT,created_at TEXT);
            CREATE TABLE replies(id INTEGER PRIMARY KEY,shop_id TEXT,uid TEXT,content TEXT,action TEXT,
                result TEXT,status TEXT,created_at TEXT);
        """)
        stamp = iso(now_beijing())
        for i, (shop, result, status) in enumerate([
            ("a", "auto_reply", "failed"), ("b", "auto_reply", "sent"), ("c", "transfer", "failed"),
        ]):
            db.execute("INSERT INTO conversations VALUES(?, 'same', '', ?, ?, ?, ?, NULL, 2, 1)",
                       (shop, stamp, stamp, stamp, result))
            db.executemany("INSERT INTO messages(shop_id,uid,direction,role,context_type,content,msg_id,created_at) "
                           "VALUES(?,'same',?,?,?,?,?,?)", [
                               (shop, "in", "OTHER", "text", "有货吗", "1", iso(now_beijing()-timedelta(minutes=8))),
                               (shop, "in", "OTHER", "text", "还在吗", "2", stamp),
                               (shop, "out", "SELF", "text", "示例回复", "", stamp),
                           ])
            db.execute("INSERT INTO replies VALUES(?,?,'same','示例回复',?,?,?,?)",
                       (i+1, shop, result, result, status, stamp))
    for _ in range(2):
        with closing(Store(path)) as store:
            pending = {r["shop_id"]: r for r in store.pending_conversations()}
            assert set(pending) == {"a", "c"}
            assert pending["a"]["pending_reason"] == "failed" and pending["a"]["waiting_seconds"] >= 480
            assert pending["c"]["pending_reason"] == "transfer_failed"
            assert pending["a"]["outbound_count"] == 0 and not pending["a"]["last_reply_at"]
            assert len(store.get_messages("same", shop_id="b")) == 3
            assert len(store.history_for_ai("same", shop_id="a")) == 2
            assert len(store.list_conversations(search="示例回复")) == 1
            assert store._conn.execute("SELECT count(*) FROM messages").fetchone()[0] == 9
            assert store._conn.execute("SELECT count(*) FROM messages WHERE is_attempt=1").fetchone()[0] == 2


def test_export_respects_period_shop_and_existing_files(service, tmp_path):
    store = service.store
    for uid, shop, days in [("old", "a", 10), ("active", "a", 0), ("active", "b", 0)]:
        store.record_inbound(uid=uid, nickname=uid, shop_id=shop, context_type="text", role="OTHER",
                             content="测试", created_at=now_beijing()-timedelta(days=days))
        store.set_last_order(uid, {"order_id": f"{shop}-{uid}"}, shop_id=shop)
    store.record_outbound(uid="active", shop_id="a", content="尝试", result="auto_reply", status="failed")
    path = tmp_path / "导出 文件" / "records.json"
    assert store.export(path, days=2, shop_id="a") == 1
    body = path.read_bytes()
    data = json.loads(body)
    assert [c["last_order"] for c in data["conversations"]] == [{"order_id": "a-active"}]
    assert [m["content"] for m in data["messages"]] == ["测试"]
    assert data["replies"][0]["status"] == "failed"
    if os.name == "posix":
        assert path.stat().st_mode & 0o077 == 0
    with pytest.raises(FileExistsError):
        store.export(path)
    assert body == path.read_bytes()


def test_export_does_not_truncate_the_10001st_buyer(service, tmp_path):
    store = service.store
    stamp = iso(now_beijing())
    with store._conn as db:
        db.executemany("INSERT INTO conversations (shop_id,uid,last_in_at) VALUES ('shop',?,?)",
                       ((str(i), stamp) for i in range(10001)))
        db.execute("INSERT INTO messages(shop_id,uid,created_at,direction) "
                   "SELECT shop_id,uid,last_in_at,'in' FROM conversations")
    path = tmp_path / "many.json"
    assert store.export(path, shop_id="shop") == 10001
    assert len(json.loads(path.read_bytes())["conversations"]) == 10001
