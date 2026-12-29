"""回归测试只写临时库，不连接真实店铺。"""
from __future__ import annotations

import asyncio
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest

from pdd_cs.engine.sla import SLATracker
from pdd_cs.store import Store
from pdd_cs.utils import now_beijing


def ask(store, uid="buyer", *, shop="default", age=0, msg_id="", text="什么时候发货？", kind="text"):
    return store.record_inbound(
        uid=uid, nickname="买家", role="OTHER", context_type=kind, content=text,
        shop_id=shop, created_at=now_beijing() - timedelta(seconds=age), msg_id=msg_id,
    )


def test_older_unanswered_first_and_sync_is_history(service, monkeypatch):
    noon = now_beijing().replace(hour=12, minute=30)
    monkeypatch.setattr("pdd_cs.store.now_beijing", lambda: noon)
    monkeypatch.setitem(ask.__globals__, "now_beijing", lambda: noon)
    store = service.store
    ask(store, "older", age=600)
    ask(store, "older", age=1)
    ask(store, "recent", age=5)
    ask(store, "import", age=3, kind="sync")
    rows = store.pending_conversations(overdue_seconds=120)
    assert [r["uid"] for r in rows] == ["older", "recent"]
    assert rows[0]["waiting_seconds"] >= 600
    assert rows[0]["pending_reason"] == "overdue"
    assert rows[1]["pending_reason"] == "waiting"
    assert store.today_stats()["inbound_messages"] == 3


def test_queue_cannot_drop_oldest_at_threshold(service):
    ask(service.store, "old", age=900)
    ask(service.store, "new")
    rows = service.store.pending_conversations(limit=1)
    assert len(rows) == 1 and rows[0]["uid"] == "old"
    assert service.store.pending_conversations(limit=1, offset=1)[0]["uid"] == "new"


@pytest.mark.parametrize("status", ["failed", "rejected"])
def test_unsent_reply_is_an_attempt_not_a_message(service, status):
    store = service.store
    ask(store, age=230)
    store.record_outbound(uid="buyer", content="没有发出去", status=status, result="auto_reply")
    conv = store.get_conversation("buyer")
    assert conv["outbound_count"] == 0 and not conv["last_reply_at"]
    assert conv["last_result"] == "failed"
    assert [r["role"] for r in store.history_for_ai("buyer")] == ["user"]
    assert service.pending()[0]["pending_reason"] == "failed"
    assert store.today_stats()["failed_replies"] == 1
    store.record_outbound(uid="buyer", content="补充答复", result="auto_reply")
    assert service.pending() == [] and store.today_stats()["auto_replies"] == 1


def test_atomic_deduplication_and_rollback(service):
    store = service.store
    with ThreadPoolExecutor(max_workers=6) as pool:
        accepted = list(pool.map(lambda _: ask(store, msg_id="replayed"), range(20)))
    assert sum(accepted) == 1
    assert ask(store, shop="other", msg_id="replayed")
    assert ask(store, msg_id="") and ask(store, msg_id="")
    assert store.get_conversation("buyer")["inbound_count"] == 3
    store._conn.execute(
        "CREATE TRIGGER reject_test BEFORE UPDATE ON conversations "
        "BEGIN SELECT RAISE(ABORT,'test rollback'); END"
    )
    with pytest.raises(sqlite3.IntegrityError):
        ask(store, msg_id="retry")
    assert not store.is_duplicate_message("buyer", "retry")
    assert not store._conn.in_transaction


def test_failed_transfer_never_looks_successful(service):
    store = service.store
    ask(store, age=120)
    store.record_outbound(uid="buyer", content="已收到", result="transfer_notice", action="transfer")
    assert service.pending()[0]["waiting_seconds"] >= 120
    store.record_outbound(uid="buyer", content="[转人工失败]", action="transfer",
                          result="transfer", status="failed")
    assert store.get_conversation("buyer")["last_result"] == "transfer_failed"
    assert service.pending()[0]["pending_reason"] == "transfer_failed"
    assert store.today_stats()["transfers"] == 0
    assert len(store.get_messages("buyer")) == 2


def test_timing_uses_first_unanswered_message():
    sla = SLATracker()
    start = now_beijing() - timedelta(seconds=240)
    sla.on_inbound("b", when=start)
    sla.on_inbound("b")
    assert sla.get("b").pending_since == start
    assert sla.overdue()[0].uid == "b"


def test_takeover_survives_worker_rebuild(service):
    ask(service.store)
    asyncio.run(service._activate_human_takeover("buyer"))
    service._build_workers()
    assert service.default_worker.sla.is_human_active("buyer")
    service.resume_ai("buyer", shop_id="default")
    service._build_workers()
    assert not service.default_worker.sla.is_human_active("buyer")


def test_migrate_22_db_and_same_second_messages(tmp_path):
    db = tmp_path / "legacy.db"
    with sqlite3.connect(db) as conn:
        conn.execute("""CREATE TABLE conversations (
            shop_id TEXT, uid TEXT, nickname TEXT, first_seen TEXT, last_in_at TEXT,
            last_reply_at TEXT, inbound_count INTEGER DEFAULT 0, outbound_count INTEGER DEFAULT 0,
            human_takeover_until TEXT, last_result TEXT, last_order TEXT, updated_at TEXT,
            PRIMARY KEY(shop_id, uid))""")
        conn.execute("INSERT INTO conversations (shop_id,uid,last_in_at) VALUES "
                     "('default','old','2026-01-01 00:00:01')")
    store = Store(db)
    try:
        assert store.pending_conversations()[0]["uid"] == "old"
        ask(store)
        store.record_outbound(uid="buyer", content="已收到", result="human", action="human")
        ask(store, text="再问一次")
        assert {row["uid"] for row in store.pending_conversations()} == {"old", "buyer"}
    finally:
        store.close()


def test_order_and_content_search_are_literal_and_scoped(service):
    store = service.store
    ask(store, "a", text="含棉 80%_柔软")
    ask(store, "b", text="含棉 80克")
    ask(store, "a", text="含棉 80%_柔软", shop="two")
    store.set_last_order("b", {"order_id": "ORDER-777"})
    assert [c["uid"] for c in store.list_conversations(search="%_", shop_id="default")] == ["a"]
    assert len(store.search_conversations("含棉")) == 3
    assert store.list_conversations(search="ORDER-777")[0]["last_order"]["order_id"] == "ORDER-777"
