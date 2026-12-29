# -*- coding: utf-8 -*-
"""SQLite 持久化：多店铺会话、消息、回复、风控日志。

设计要点：
    - 所有业务表都带 ``shop_id``，同一张表存多店铺数据，面板可按店铺聚合；
    - 会话主键为 (shop_id, uid)，同一买家在不同店铺互不影响；
    - 旧版单店铺数据库会自动迁移（旧数据标记为 ``default`` 店铺，旧表保留备份）。
"""
from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Optional

from .backup import private_output
from .utils import iso, now_beijing

DEFAULT_SHOP = "default"
# 与局部索引共同使用，扫描候选队列而非扫描所有历史买家。
_OPEN_RESULTS = ("transfer", "transfer_failed", "transfer_waiting", "failed", "unconfirmed")
_OPEN_LIST = "(" + ",".join(f"'{value}'" for value in _OPEN_RESULTS) + ")"
_QUEUE_CANDIDATE = (
    f"waiting_since IS NOT NULL OR human_takeover_until IS NOT NULL OR last_result IN {_OPEN_LIST}"
)
_PENDING = (
    f"COALESCE(last_result,'')<>'handled' AND ({_QUEUE_CANDIDATE}) AND "
    f"(waiting_since IS NOT NULL OR human_takeover_until>? OR last_result IN {_OPEN_LIST})"
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS conversations (
    shop_id             TEXT NOT NULL DEFAULT 'default',
    uid                 TEXT NOT NULL,
    nickname            TEXT DEFAULT '',
    first_seen          TEXT,
    last_in_at          TEXT,
    last_reply_at       TEXT,
    inbound_count       INTEGER DEFAULT 0,
    outbound_count      INTEGER DEFAULT 0,
    human_takeover_until TEXT,
    last_result         TEXT DEFAULT '',
    last_order          TEXT,
    updated_at          TEXT,
    waiting_since       TEXT,
    PRIMARY KEY (shop_id, uid)
);
CREATE INDEX IF NOT EXISTS idx_conversations_recent ON conversations(COALESCE(last_in_at,updated_at) DESC, shop_id, uid);
CREATE INDEX IF NOT EXISTS idx_conversations_inbound ON conversations(last_in_at, shop_id);
CREATE TABLE IF NOT EXISTS messages (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    shop_id      TEXT NOT NULL DEFAULT 'default',
    uid          TEXT NOT NULL,
    direction    TEXT NOT NULL,
    role         TEXT,
    context_type TEXT,
    content      TEXT,
    msg_id       TEXT,
    platform_time REAL,
    is_attempt   INTEGER NOT NULL DEFAULT 0,
    created_at   TEXT
);
CREATE INDEX IF NOT EXISTS idx_messages_shop_uid ON messages(shop_id, uid, id);
CREATE INDEX IF NOT EXISTS idx_messages_created ON messages(created_at);
CREATE UNIQUE INDEX IF NOT EXISTS idx_messages_msgid ON messages(shop_id, uid, msg_id)
    WHERE msg_id IS NOT NULL AND msg_id <> '';
CREATE TABLE IF NOT EXISTS replies (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    shop_id     TEXT NOT NULL DEFAULT 'default',
    uid         TEXT NOT NULL,
    content     TEXT,
    action      TEXT,
    result      TEXT,
    status      TEXT,
    error       TEXT,
    created_at  TEXT,
    latency_ms  INTEGER,
    rule_id     TEXT DEFAULT '',
    reason      TEXT DEFAULT '',
    question    TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_replies_created ON replies(created_at);
CREATE INDEX IF NOT EXISTS idx_replies_shop ON replies(shop_id, created_at);
CREATE INDEX IF NOT EXISTS idx_replies_customer ON replies(shop_id, uid, id);
CREATE TABLE IF NOT EXISTS risk_logs (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    shop_id    TEXT NOT NULL DEFAULT 'default',
    uid        TEXT,
    risk_type  TEXT,
    detail     TEXT,
    created_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_risk_created ON risk_logs(created_at);
CREATE INDEX IF NOT EXISTS idx_risk_shop ON risk_logs(shop_id, created_at);
CREATE TABLE IF NOT EXISTS kv (
    key   TEXT PRIMARY KEY,
    value TEXT
);
"""

_LEGACY_TABLES = ("conversations", "messages", "replies", "risk_logs")


@dataclass
class StoredMessage:
    uid: str
    direction: str
    role: str
    content: str
    context_type: str
    created_at: str
    msg_id: str = ""
    platform_time: float = 0.0
    shop_id: str = DEFAULT_SHOP


class Store:
    """线程安全的 SQLite 存储（多店铺）。"""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False, timeout=10)
        self._conn.row_factory = sqlite3.Row
        self._wal = False
        try:
            with self._lock, self._conn:
                self._conn.execute("BEGIN IMMEDIATE")
                self._migrate_if_needed()
            try:
                self._wal = self._conn.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal"
            except sqlite3.DatabaseError:
                pass
        except Exception:
            self._conn.close()
            raise

    def _table_columns(self, table: str) -> list[str]:
        return [row[1] for row in self._conn.execute(f"PRAGMA table_info({table})")]

    def _migrate_if_needed(self) -> None:
        """建表、迁移、回填在同一个事务内进行，中途失败可以安全重试。"""
        columns = self._table_columns("conversations")
        legacy = bool(columns) and "shop_id" not in columns
        backups = {}
        if legacy:
            stamp = now_beijing().strftime("%Y%m%d%H%M%S")
            for table in _LEGACY_TABLES:
                if not self._table_columns(table):
                    continue
                old = f"{table}_legacy_{stamp}"
                self._conn.execute(f"ALTER TABLE {table} RENAME TO {old}")
                backups[table] = old

        # executescript 会隐式提交。旧表上的同名索引不能代替新表的索引。
        for statement in SCHEMA.split(";"):
            statement = statement.strip()
            if not statement:
                continue
            if "INDEX IF NOT EXISTS" in statement:
                prefix, rest = statement.split("INDEX IF NOT EXISTS ", 1)
                index, target = rest.split(" ON ", 1)
                owner = self._conn.execute(
                    "SELECT tbl_name FROM sqlite_master WHERE type='index' AND name=?", (index,)
                ).fetchone()
                if owner and owner[0] != target.split("(")[0]:
                    statement = f"{prefix}INDEX IF NOT EXISTS {index}_multishop ON {target}"
            self._conn.execute(statement)
        for table, old in backups.items():
            previous = set(self._table_columns(old))
            common = [c for c in self._table_columns(table) if c in previous and c not in ("id", "shop_id")]
            names = ", ".join(common)
            self._conn.execute(
                f"INSERT INTO {table} (shop_id, {names}) SELECT 'default', {names} FROM {old} ORDER BY rowid"
            )

        if columns and not legacy and "last_order" not in columns:
            self._conn.execute("ALTER TABLE conversations ADD COLUMN last_order TEXT")
        reply_columns = self._table_columns("replies")
        for field in ("rule_id", "reason", "question"):
            if field not in reply_columns:
                self._conn.execute(f"ALTER TABLE replies ADD COLUMN {field} TEXT DEFAULT ''")
        if "is_attempt" not in self._table_columns("messages"):
            self._conn.execute("ALTER TABLE messages ADD COLUMN is_attempt INTEGER NOT NULL DEFAULT 0")
            self._reconcile_old_deliveries()
        elif legacy:
            self._reconcile_old_deliveries()
        if columns and "waiting_since" not in columns:
            if not legacy:
                self._conn.execute("ALTER TABLE conversations ADD COLUMN waiting_since TEXT")
            self._backfill_waiting()
        self._conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_queue_open ON conversations"
            f"(shop_id, waiting_since, human_takeover_until, last_result) WHERE {_QUEUE_CANDIDATE}"
        )

    def _reconcile_old_deliveries(self) -> None:
        """2.2 把失败尝试也写进了聊天。不删除原记录，只标记能与回执明确对应的行。"""
        # 如果同一秒、同一内容同时有成功和失败回执，保留原始历史以免误判。
        self._conn.execute("""
            UPDATE messages SET is_attempt=1 WHERE id IN (
                SELECT m.id FROM replies r JOIN messages m
                  ON m.shop_id=r.shop_id AND m.uid=r.uid AND m.direction='out'
                  AND m.created_at=r.created_at AND m.content=r.content
                WHERE (r.status IN ('failed','rejected','skipped','unconfirmed')
                       OR r.result IN ('transfer','no_match'))
                AND NOT EXISTS (
                   SELECT 1 FROM replies ok WHERE ok.shop_id=m.shop_id AND ok.uid=m.uid
                     AND ok.created_at=m.created_at AND ok.content=m.content AND ok.status='sent'
                     AND COALESCE(ok.result,'') NOT IN ('transfer','no_match')
                )
            )
        """)
        self._conn.execute("""
            UPDATE conversations AS c SET
                outbound_count=(SELECT count(*) FROM messages m WHERE m.shop_id=c.shop_id AND m.uid=c.uid
                                AND m.direction='out' AND m.is_attempt=0),
                last_reply_at=(SELECT m.created_at FROM messages m WHERE m.shop_id=c.shop_id AND m.uid=c.uid
                                AND m.direction='out' AND m.is_attempt=0 ORDER BY m.id DESC LIMIT 1),
                last_result=COALESCE((
                   SELECT CASE WHEN r.status='unconfirmed' THEN 'unconfirmed'
                       WHEN r.status IN ('failed','rejected') AND r.result='transfer' THEN 'transfer_failed'
                       WHEN r.status IN ('failed','rejected') THEN 'failed' END
                   FROM replies r WHERE r.shop_id=c.shop_id AND r.uid=c.uid ORDER BY r.id DESC LIMIT 1
                ), c.last_result)
            WHERE (c.shop_id,c.uid) IN (SELECT shop_id,uid FROM messages WHERE is_attempt=1)
        """)

    def _backfill_waiting(self) -> None:
        # 旧库只有秒级时间，使用自增 id 区分同一秒内的多次进线和答复。
        self._conn.execute("""
            UPDATE conversations AS c SET waiting_since=COALESCE((
                SELECT m.created_at FROM messages m WHERE m.shop_id=c.shop_id AND m.uid=c.uid
                  AND m.direction='in' AND COALESCE(m.context_type,'')<>'sync'
                  AND m.id > COALESCE((
                      SELECT o.id FROM messages o WHERE o.shop_id=c.shop_id AND o.uid=c.uid
                      AND o.direction='out' AND o.is_attempt=0 ORDER BY o.id DESC LIMIT 1
                  ),0) ORDER BY m.id LIMIT 1
            ), CASE WHEN (last_reply_at IS NULL OR last_in_at>last_reply_at)
                AND NOT EXISTS (SELECT 1 FROM messages m WHERE m.shop_id=c.shop_id AND m.uid=c.uid)
                THEN last_in_at END)
            WHERE last_in_at IS NOT NULL AND last_in_at <> ''
              AND COALESCE(last_result,'') NOT IN ('filtered','blacklisted','handled','transfer')
        """)
        self._conn.execute("""
            UPDATE conversations AS c SET last_result='transfer_failed'
            WHERE last_result='transfer' AND (
                SELECT action='transfer' AND status IN ('failed','rejected') FROM replies
                WHERE shop_id=c.shop_id AND uid=c.uid ORDER BY id DESC LIMIT 1
            )
        """)

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.commit()
                self._conn.close()
            except sqlite3.Error:
                pass

    # ------------------------------------------------------------------
    def _execute(self, sql: str, params: tuple = ()) -> sqlite3.Cursor:
        with self._lock, self._conn:
            return self._conn.execute(sql, params)

    def _query(self, sql: str, params: tuple = ()) -> list[sqlite3.Row]:
        with self._lock:
            return list(self._conn.execute(sql, params).fetchall())

    def _report(self, sql: str, params: tuple = ()) -> list[sqlite3.Row]:
        """较慢的检索与多日统计使用独立读连接，避免占用接待写锁。"""
        if not self._wal:
            return self._query(sql, params)
        with closing(sqlite3.connect(self.path.resolve().as_uri() + "?mode=ro", uri=True, timeout=10)) as db:
            db.row_factory = sqlite3.Row
            return db.execute(sql, params).fetchall()

    @staticmethod
    def _shop_clause(shop_id: Optional[str], column: str = "shop_id") -> tuple[str, tuple]:
        if shop_id:
            return f" AND {column}=?", (shop_id,)
        return "", ()

    # ------------------------------------------------------------------
    # 消息 / 会话
    # ------------------------------------------------------------------
    def is_duplicate_message(self, uid: str, msg_id: str, shop_id: str = DEFAULT_SHOP) -> bool:
        if not msg_id:
            return False
        rows = self._query(
            "SELECT 1 FROM messages WHERE shop_id=? AND uid=? AND msg_id=? LIMIT 1",
            (shop_id, uid, msg_id),
        )
        return bool(rows)

    def record_inbound(
        self,
        *,
        uid: str,
        nickname: str,
        role: str,
        context_type: str,
        content: str,
        msg_id: str = "",
        platform_time: float = 0.0,
        created_at: Optional[datetime] = None,
        shop_id: str = DEFAULT_SHOP,
    ) -> bool:
        """仅当当前事务首个写入该消息时返回 True，重推不重复计数。"""
        stamp = iso(created_at or now_beijing())
        waiting = stamp if context_type != "sync" else None
        with self._lock, self._conn:
            inserted = self._conn.execute(
                "INSERT INTO messages (shop_id, uid, direction, role, context_type, content,"
                " msg_id, platform_time, created_at) VALUES (?, ?, 'in', ?, ?, ?, ?, ?, ?)"
                " ON CONFLICT(shop_id, uid, msg_id) WHERE msg_id IS NOT NULL AND msg_id <> ''"
                " DO NOTHING",
                (shop_id, uid, role, context_type, content, msg_id, platform_time, stamp),
            )
            if not inserted.rowcount:
                return False
            self._conn.execute(
                """
                INSERT INTO conversations (shop_id, uid, nickname, first_seen, last_in_at,
                                           inbound_count, updated_at, waiting_since)
                VALUES (?, ?, ?, ?, ?, 1, ?, ?)
                ON CONFLICT(shop_id, uid) DO UPDATE SET
                    nickname = COALESCE(NULLIF(excluded.nickname,''), conversations.nickname),
                    last_in_at = excluded.last_in_at,
                    waiting_since = COALESCE(conversations.waiting_since, excluded.waiting_since),
                    inbound_count = conversations.inbound_count + 1,
                    last_result = CASE WHEN conversations.last_result IN
                        ('failed','unconfirmed','transfer_failed','transfer_waiting')
                        THEN conversations.last_result ELSE '' END,
                    updated_at = excluded.updated_at
                """,
                (shop_id, uid, nickname, stamp, stamp, stamp, waiting),
            )
            return True

    def record_outbound(
        self,
        *,
        uid: str,
        content: str,
        action: str = "",
        result: str = "",
        status: str = "sent",
        error: str = "",
        latency_ms: int = 0,
        created_at: Optional[datetime] = None,
        shop_id: str = DEFAULT_SHOP,
        rule_id: str = "",
        reason: str = "",
        question: str = "",
    ) -> None:
        stamp = iso(created_at or now_beijing())
        # 尝试、业务动作和真正发给买家的消息分开，避免失败文案进入 AI 上下文。
        delivered = status == "sent" and result not in ("transfer", "no_match") and bool(content.strip())
        failed = status in ("failed", "rejected")
        outcome = ("transfer_failed" if result == "transfer" else "failed") if failed else result
        if status == "unconfirmed":
            outcome = "unconfirmed"
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO replies (shop_id, uid, content, action, result, status, error,"
                " created_at, latency_ms, rule_id, reason, question)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (shop_id, uid, content, action, result, status, error, stamp,
                 latency_ms, rule_id, reason, question),
            )
            if not delivered:
                self._conn.execute(
                    "UPDATE conversations SET last_result=?, updated_at=?, "
                    "waiting_since=CASE WHEN ? THEN NULL ELSE waiting_since END "
                    "WHERE shop_id=? AND uid=?",
                    (outcome, stamp, status == "sent" and result == "transfer", shop_id, uid),
                )
                return
            self._conn.execute(
                "INSERT INTO messages (shop_id, uid, direction, role, context_type, content,"
                " msg_id, platform_time, created_at)"
                " VALUES (?, ?, 'out', 'SELF', 'text', ?, '', 0, ?)",
                (shop_id, uid, content, stamp),
            )
            self._conn.execute(
                """
                INSERT INTO conversations (shop_id, uid, last_reply_at, outbound_count,
                                           last_result, updated_at)
                VALUES (?, ?, ?, 1, ?, ?)
                ON CONFLICT(shop_id, uid) DO UPDATE SET
                    last_reply_at = excluded.last_reply_at,
                    outbound_count = conversations.outbound_count + 1,
                    waiting_since = CASE WHEN excluded.last_result='transfer_notice'
                                         THEN conversations.waiting_since ELSE NULL END,
                    last_result = CASE
                        WHEN conversations.last_result='unconfirmed' AND excluded.last_result='human'
                            THEN 'unconfirmed'
                        WHEN conversations.last_result='handled' AND excluded.last_result='transfer_notice'
                            THEN 'handled'
                        ELSE excluded.last_result END,
                    updated_at = excluded.updated_at
                """,
                (shop_id, uid, stamp, outcome, stamp),
            )

    def mark_result(self, uid: str, result: str, shop_id: str = DEFAULT_SHOP) -> None:
        self._execute(
            "UPDATE conversations SET last_result=CASE WHEN ?='human_takeover' "
            "AND last_result IN ('failed','unconfirmed','transfer_failed','transfer_waiting') "
            "THEN last_result ELSE ? END, updated_at=?, "
            "waiting_since=CASE WHEN ? THEN NULL ELSE waiting_since END WHERE shop_id=? AND uid=?",
            (result, result, iso(now_beijing()), result in ("blacklisted", "filtered"), shop_id, uid),
        )

    def set_last_order(self, uid: str, order: dict[str, Any], shop_id: str = DEFAULT_SHOP) -> None:
        """把最近一次订单卡片信息挂到会话上（客服后续可直接看到）。"""
        self._execute(
            "UPDATE conversations SET last_order=?, updated_at=? WHERE shop_id=? AND uid=?",
            (json.dumps(order, ensure_ascii=False), iso(now_beijing()), shop_id, uid),
        )

    @staticmethod
    def _conversation(row: sqlite3.Row) -> dict[str, Any]:
        conv = dict(row)
        if conv.get("last_order"):
            try:
                conv["last_order"] = json.loads(conv["last_order"])
            except (json.JSONDecodeError, TypeError):
                conv["last_order"] = None
        return conv

    def get_conversation(self, uid: str, shop_id: str = DEFAULT_SHOP) -> Optional[dict[str, Any]]:
        rows = self._query("SELECT * FROM conversations WHERE shop_id=? AND uid=?", (shop_id, uid))
        return self._conversation(rows[0]) if rows else None

    def conversation_snapshot(self, uid: str, limit: int, shop_id: str) -> dict[str, Any]:
        """消息、进线计数和接管状态一起取，避免关闭尚未显示的新进线。"""
        with self._lock:
            messages = self.get_messages(uid, limit, shop_id=shop_id) if uid else []
            conv = self.get_conversation(uid, shop_id=shop_id) if uid else None
            stamp = iso(now_beijing())
            if conv:
                conv["pending"] = conv["last_result"] != "handled" and bool(
                    conv["waiting_since"] or (conv["human_takeover_until"] or "") > stamp
                    or conv["last_result"] in _OPEN_RESULTS
                )
            return {"data": messages, "conversation": conv, "generated_at": stamp}

    def list_conversations(
        self, limit: int = 50, *, shop_id: Optional[str] = None, search: str = "", offset: int = 0,
    ) -> list[dict[str, Any]]:
        """按最近进线顺序分页，正文使用 EXISTS，避免把整段对话 JOIN 后再去重。"""
        clause, params = self._shop_clause(shop_id, "c.shop_id")
        search = search.strip()
        if search:
            clause += """
                AND (instr(lower(c.uid),lower(?)) OR instr(lower(c.nickname),lower(?))
                     OR instr(lower(c.last_order),lower(?)) OR EXISTS (
                        SELECT 1 FROM messages m WHERE m.shop_id=c.shop_id AND m.uid=c.uid
                        AND m.is_attempt=0 AND instr(lower(m.content),lower(?))
                     ))
            """
            params += (search,) * 4
        query = self._report if search else self._query
        rows = query(
            "SELECT c.*, (SELECT substr(m.content,1,96) FROM messages m "
            "WHERE m.shop_id=c.shop_id AND m.uid=c.uid AND m.direction='in' "
            "ORDER BY m.id DESC LIMIT 1) AS preview FROM conversations c WHERE 1=1" + clause +
            " ORDER BY COALESCE(c.last_in_at,c.updated_at) DESC,c.shop_id,c.uid LIMIT ? OFFSET ?",
            params + (max(1, limit), max(0, offset)),
        )
        return [self._conversation(row) for row in rows]

    def get_messages(
        self, uid: str, limit: int = 30, shop_id: str = DEFAULT_SHOP
    ) -> list[dict[str, Any]]:
        rows = self._query(
            "SELECT * FROM messages WHERE shop_id=? AND uid=? AND is_attempt=0 ORDER BY id DESC LIMIT ?",
            (shop_id, uid, max(1, limit)),
        )
        return [dict(row) for row in reversed(rows)]

    def recent_replies(self, uid: str, limit: int = 6, shop_id: str = DEFAULT_SHOP) -> list[str]:
        rows = self._query(
            "SELECT content FROM messages WHERE shop_id=? AND uid=? AND direction='out' AND is_attempt=0"
            " ORDER BY id DESC LIMIT ?",
            (shop_id, uid, max(1, limit)),
        )
        return [str(row["content"]) for row in reversed(rows)]

    def reply_times(
        self,
        *,
        uid: Optional[str] = None,
        since: Optional[datetime] = None,
        shop_id: Optional[str] = None,
    ) -> list[datetime]:
        sql = ("SELECT created_at FROM replies WHERE status='sent' "
               "AND COALESCE(result,'') NOT IN ('transfer','no_match') AND trim(content)<>''")
        params: list[Any] = []
        if shop_id:
            sql += " AND shop_id=?"
            params.append(shop_id)
        if uid:
            sql += " AND uid=?"
            params.append(uid)
        if since:
            sql += " AND created_at >= ?"
            params.append(iso(since))
        rows = self._query(sql, tuple(params))
        times: list[datetime] = []
        for row in rows:
            try:
                times.append(
                    datetime.strptime(row["created_at"], "%Y-%m-%d %H:%M:%S").replace(
                        tzinfo=now_beijing().tzinfo
                    )
                )
            except (ValueError, TypeError):
                continue
        return times

    def history_for_ai(
        self, uid: str, limit: int = 12, shop_id: str = DEFAULT_SHOP, *, skip_current: bool = False,
    ) -> list[dict[str, str]]:
        if limit <= 0:
            return []
        messages = self.get_messages(uid, limit=limit + int(skip_current), shop_id=shop_id)
        # 当前进线另以 question 传给模型。此前即使文本相同也是真实的历史追问。
        if skip_current and messages and messages[-1]["direction"] == "in":
            messages.pop()
        messages = messages[-limit:]
        history: list[dict[str, str]] = []
        for msg in messages:
            role = "user" if msg.get("direction") == "in" else "assistant"
            content = str(msg.get("content") or "").strip()
            if content:
                history.append({"role": role, "content": content})
        return history

    def count_repeat_asks(
        self, uid: str, text: str, minutes: int = 10, limit: int = 8, shop_id: str = DEFAULT_SHOP
    ) -> int:
        since = iso(now_beijing() - timedelta(minutes=max(1, minutes)))
        rows = self._query(
            "SELECT content FROM messages WHERE shop_id=? AND uid=? AND direction='in'"
            " AND created_at>=? ORDER BY id DESC LIMIT ?",
            (shop_id, uid, since, max(2, limit)),
        )
        from .utils import similarity

        return sum(1 for row in rows if similarity(text, str(row["content"] or "")) >= 0.75)

    def search_conversations(
        self, term: str, limit: int = 30, *, shop_id: Optional[str] = None
    ) -> list[dict[str, Any]]:
        """按 uid / 昵称 / 消息内容 / 订单号搜索会话。"""
        term = (term or "").strip()
        if not term:
            return []
        return self.list_conversations(limit, shop_id=shop_id, search=term)

    # ------------------------------------------------------------------
    # 人工接管
    # ------------------------------------------------------------------
    def set_human_takeover(
        self, uid: str, until: Optional[datetime], shop_id: str = DEFAULT_SHOP
    ) -> None:
        self._execute(
            "UPDATE conversations SET human_takeover_until=?, updated_at=?, "
            "last_result=CASE WHEN ? AND last_result='human_takeover' THEN '' ELSE last_result END "
            "WHERE shop_id=? AND uid=?",
            (iso(until) if until else None, iso(now_beijing()), until is None, shop_id, uid),
        )

    def get_human_takeover(self, uid: str, shop_id: str = DEFAULT_SHOP) -> Optional[datetime]:
        conv = self.get_conversation(uid, shop_id=shop_id)
        if not conv or not conv.get("human_takeover_until"):
            return None
        try:
            return datetime.strptime(
                conv["human_takeover_until"], "%Y-%m-%d %H:%M:%S"
            ).replace(tzinfo=now_beijing().tzinfo)
        except (ValueError, TypeError):
            return None

    def active_takeovers(self, shop_id: str) -> dict[str, datetime]:
        now = now_beijing()
        active = {}
        for row in self._query(
            "SELECT uid,human_takeover_until FROM conversations WHERE shop_id=? AND human_takeover_until>?",
            (shop_id, iso(now)),
        ):
            try:
                active[row["uid"]] = datetime.strptime(
                    row["human_takeover_until"], "%Y-%m-%d %H:%M:%S"
                ).replace(tzinfo=now.tzinfo)
            except (TypeError, ValueError):
                continue
        return active

    def finish_pending(self, uid: str, shop_id: str, inbound_count: int) -> bool:
        """只结束看到的这一轮。新的进线不能被过期页面误关闭，不改变人工接管期限。"""
        stamp = iso(now_beijing())
        result = self._execute(
            "UPDATE conversations SET waiting_since=NULL, last_result='handled', updated_at=? "
            f"WHERE shop_id=? AND uid=? AND inbound_count=? AND {_PENDING}",
            (stamp, shop_id, uid, inbound_count, stamp),
        )
        return result.rowcount == 1

    def expire_human_takeovers(self) -> int:
        cursor = self._execute(
            "UPDATE conversations SET human_takeover_until=NULL, "
            "last_result=CASE WHEN last_result='human_takeover' THEN '' ELSE last_result END "
            "WHERE human_takeover_until IS NOT NULL"
            " AND human_takeover_until <= ?",
            (iso(now_beijing()),),
        )
        return cursor.rowcount or 0

    # ------------------------------------------------------------------
    # 风控日志
    # ------------------------------------------------------------------
    def log_risk(
        self, uid: str, risk_type: str, detail: str, shop_id: str = DEFAULT_SHOP
    ) -> None:
        self._execute(
            "INSERT INTO risk_logs (shop_id, uid, risk_type, detail, created_at)"
            " VALUES (?, ?, ?, ?, ?)",
            (shop_id, uid, risk_type, detail, iso(now_beijing())),
        )

    def list_risk_logs(
        self, limit: int = 50, *, shop_id: Optional[str] = None
    ) -> list[dict[str, Any]]:
        sql = "SELECT * FROM risk_logs WHERE 1=1"
        params: list[Any] = []
        if shop_id:
            sql += " AND shop_id=?"
            params.append(shop_id)
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(max(1, limit))
        return [dict(row) for row in self._query(sql, tuple(params))]

    # ------------------------------------------------------------------
    # 统计 / 洞察
    # ------------------------------------------------------------------
    _METRICS = ("inbound_messages", "conversations", "auto_replies", "transfers",
                "failed_replies", "risk_events")

    @classmethod
    def empty_metrics(cls, date: str, shop_id: str) -> dict[str, Any]:
        return {"date": date, "shop_id": shop_id, **dict.fromkeys(cls._METRICS, 0)}

    def _metrics(self, start: datetime, *, shop_id: Optional[str] = None) -> list[dict[str, Any]]:
        """一次范围查询覆盖所有店铺和日期。同步记录、人工回复和转接不计为自动回复。"""
        clause, params = self._shop_clause(shop_id)
        window = " WHERE created_at>=?" + clause
        args = (start.strftime("%Y-%m-%d 00:00:00"),) + params
        rows = self._report(
            """
            WITH activity AS (
              SELECT substr(created_at,1,10) AS day,shop_id,
                     COUNT(*) AS inbound,COUNT(DISTINCT uid) AS buyers,0 AS sent,
                     0 AS transfers,0 AS failures,0 AS risk
              FROM messages""" + window + """
              AND direction='in' AND COALESCE(context_type,'')<>'sync' GROUP BY day,shop_id
              UNION ALL
              SELECT substr(created_at,1,10) AS day,shop_id,0,0,
                     SUM(CASE WHEN status='sent' AND COALESCE(action,'')<>'human'
                          AND COALESCE(result,'') NOT IN ('transfer','human','no_match')
                          AND trim(content)<>'' THEN 1 ELSE 0 END),
                     SUM(CASE WHEN status='sent' AND result='transfer' THEN 1 ELSE 0 END),
                     SUM(CASE WHEN status IN ('failed','rejected') THEN 1 ELSE 0 END),0
              FROM replies""" + window + """ GROUP BY day,shop_id
              UNION ALL
              SELECT substr(created_at,1,10) AS day,shop_id,0,0,0,0,0,COUNT(*)
              FROM risk_logs""" + window + """ GROUP BY day,shop_id
            )
            SELECT day AS date,shop_id,SUM(inbound) AS inbound_messages,SUM(buyers) AS conversations,
                   SUM(sent) AS auto_replies,SUM(transfers) AS transfers,SUM(failures) AS failed_replies,
                   SUM(risk) AS risk_events FROM activity GROUP BY day,shop_id ORDER BY day,shop_id
            """, args * 3,
        )
        return [dict(r) for r in rows]

    def today_overview(self) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
        now = now_beijing()
        today = now.strftime("%Y-%m-%d")
        total = self.empty_metrics(today, "all")
        shops = {}
        for row in self._metrics(now):
            if row["date"] == today:
                shops[row["shop_id"]] = row
                for key in self._METRICS:
                    total[key] += row[key]
        return total, shops

    def today_stats(self, shop_id: Optional[str] = None) -> dict[str, Any]:
        total, shops = self.today_overview()
        if not shop_id:
            return total
        return shops.get(shop_id, self.empty_metrics(total["date"], shop_id))

    def shop_today_summary(self) -> list[dict[str, Any]]:
        return list(self.today_overview()[1].values())

    def daily_counts(self, *, shop_id: Optional[str] = None, days: int = 7) -> list[dict[str, Any]]:
        """含今天的北京时间自然日。同一买家在不同店铺分别计数，空日期补零。"""
        days = min(30, max(1, days))
        start = now_beijing() - timedelta(days=days-1)
        result = {}
        for i in range(days):
            date = (start + timedelta(days=i)).strftime("%Y-%m-%d")
            result[date] = self.empty_metrics(date, shop_id or "all")
        for row in self._metrics(start, shop_id=shop_id):
            if row["date"] in result:
                for key in self._METRICS:
                    result[row["date"]][key] += row[key]
        return list(result.values())

    def reply_result_breakdown(self, shop_id: Optional[str] = None) -> dict[str, int]:
        sql = "SELECT result, COUNT(*) AS n FROM replies WHERE result <> ''"
        params: list[Any] = []
        if shop_id:
            sql += " AND shop_id=?"
            params.append(shop_id)
        rows = self._query(sql + " GROUP BY result", tuple(params))
        return {str(row["result"]): int(row["n"]) for row in rows}

    def hourly_counts(self, *, shop_id: Optional[str] = None, days: int = 1) -> list[dict[str, Any]]:
        """按小时统计进线量（最近 N 天，最多 48 小时窗口）。"""
        hours = min(2, max(1, days)) * 24
        now = now_beijing()
        since = now.replace(minute=0, second=0, microsecond=0) - timedelta(hours=hours - 1)
        clause, params = self._shop_clause(shop_id)
        rows = self._query(
            "SELECT substr(created_at, 1, 13) AS hour, COUNT(*) AS n FROM messages"
            " WHERE direction='in' AND COALESCE(context_type,'')<>'sync' AND created_at BETWEEN ? AND ?"
            + clause + " GROUP BY hour ORDER BY hour",
            (iso(since), iso(now)) + params,
        )
        counts = {r["hour"]: r["n"] for r in rows}
        slots = [iso(since + timedelta(hours=i))[:13] for i in range(hours)]
        return [{"hour": slot, "count": counts.get(slot, 0)} for slot in slots]

    def transfer_reasons(
        self, *, shop_id: Optional[str] = None, days: int = 7, limit: int = 10
    ) -> list[dict[str, Any]]:
        since = iso(now_beijing() - timedelta(days=max(1, days)))
        clause, params = self._shop_clause(shop_id)
        rows = self._query(
            "SELECT reason, COUNT(*) AS n FROM replies WHERE result='transfer' AND status='sent'"
            " AND created_at>=? AND reason <> ''" + clause + " GROUP BY reason ORDER BY n DESC LIMIT ?",
            (since,) + params + (max(1, limit),),
        )
        return [{"reason": str(row["reason"]), "count": int(row["n"])} for row in rows]

    def top_rules(
        self, *, shop_id: Optional[str] = None, days: int = 7, limit: int = 10
    ) -> list[dict[str, Any]]:
        since = iso(now_beijing() - timedelta(days=max(1, days)))
        clause, params = self._shop_clause(shop_id)
        rows = self._query(
            "SELECT rule_id, COUNT(*) AS n FROM replies WHERE status='sent' AND rule_id <> ''"
            " AND created_at>=?" + clause + " GROUP BY rule_id ORDER BY n DESC LIMIT ?",
            (since,) + params + (max(1, limit),),
        )
        return [{"rule_id": str(row["rule_id"]), "count": int(row["n"])} for row in rows]

    def knowledge_gaps(
        self, *, shop_id: Optional[str] = None, days: int = 7, limit: int = 10
    ) -> list[dict[str, Any]]:
        """知识缺口：没有自动答好（no_match / 转人工）的客户原话。"""
        since = iso(now_beijing() - timedelta(days=max(1, days)))
        clause, params = self._shop_clause(shop_id)
        rows = self._query(
            "SELECT question, COUNT(*) AS n FROM replies WHERE question <> ''"
            " AND (result='no_match' OR (result='transfer' AND"
            " (reason LIKE '%无匹配%' OR reason LIKE '%no_match%')))"
            " AND created_at>=?" + clause
            + " GROUP BY question ORDER BY n DESC LIMIT ?",
            (since,) + params + (max(1, limit),),
        )
        return [{"question": str(row["question"])[:120], "count": int(row["n"])} for row in rows]

    def dialogue_rows(
        self, *, shop_id: Optional[str] = None, days: int = 7, limit: int = 300
    ) -> list[dict[str, Any]]:
        """质检用：返回最近 N 天有消息的会话及其消息（按会话聚合）。"""
        since = iso(now_beijing() - timedelta(days=max(1, days)))
        clause, params = self._shop_clause(shop_id)
        rows = self._report(
            """WITH recent AS (
              SELECT shop_id, uid, nickname, last_in_at, last_result FROM conversations
              WHERE last_in_at>=?""" + clause + """
              ORDER BY last_in_at DESC,shop_id,uid LIMIT ?
            )
            SELECT c.*,m.id,m.direction,m.role,m.content,m.created_at FROM recent c
            LEFT JOIN messages m ON m.shop_id=c.shop_id AND m.uid=c.uid AND m.created_at>=?
              AND COALESCE(m.context_type,'')<>'sync' AND m.is_attempt=0
            ORDER BY c.last_in_at DESC,c.shop_id,c.uid,m.id
            """, (since,) + params + (max(1, limit), since),
        )
        grouped = {}
        for row in rows:
            key = (row["shop_id"], row["uid"])
            if key not in grouped:
                grouped[key] = {k: row[k] for k in ("shop_id", "uid", "nickname", "last_in_at", "last_result")}
                grouped[key]["messages"] = []
            if row["id"] is not None:
                grouped[key]["messages"].append(
                    {k: row[k] for k in ("direction", "role", "content", "created_at")}
                )
        return list(grouped.values())

    # ------------------------------------------------------------------
    # 待处理队列
    # ------------------------------------------------------------------
    def pending_page(
        self, *, shop_id: Optional[str] = None, overdue_seconds: int = 120,
        limit: int = 50, offset: int = 0, kind: str = "all",
    ) -> dict[str, Any]:
        """保留所有未结请求，按失败、超时、转接、等待、人工接管排序。"""
        now = now_beijing()
        threshold = iso(now - timedelta(seconds=max(30, overdue_seconds)))
        clause, params = self._shop_clause(shop_id)
        sql = f"""
            WITH queue AS (
                SELECT c.*, CASE
                  WHEN last_result='transfer_failed' THEN 'transfer_failed'
                  WHEN last_result IN ('failed','unconfirmed') THEN last_result
                  WHEN last_result='transfer_waiting' THEN 'transfer_waiting'
                  WHEN last_result='transfer' THEN 'transfer'
                  WHEN human_takeover_until>? THEN 'human'
                  WHEN waiting_since<=? THEN 'overdue'
                  ELSE 'waiting' END AS pending_reason
                FROM conversations c WHERE {_PENDING}
        """ + clause + ") "
        args = (iso(now), threshold, iso(now)) + params
        kinds = {
            "all": (), "overdue": ("overdue",), "waiting": ("waiting",),
            "failed": ("failed", "transfer_failed", "unconfirmed"),
            "human": ("human", "transfer", "transfer_waiting"),
        }
        if kind not in kinds:
            raise ValueError("未知的待处理筛选条件")
        values = kinds[kind]
        selection = " WHERE pending_reason IN (" + ",".join("?" for _ in values) + ")" if values else ""
        limit, offset = max(1, limit), max(0, offset)
        with self._lock:
            totals = self._query(sql + "SELECT pending_reason,COUNT(*) AS n FROM queue GROUP BY pending_reason", args)
            by_reason = {r["pending_reason"]: r["n"] for r in totals}
            counts = {key: sum(by_reason.get(v, 0) for v in options) for key, options in kinds.items()}
            counts["all"] = sum(by_reason.values())
            rows = self._query(
                sql + """SELECT q.*, (SELECT substr(m.content,1,96) FROM messages m
                         WHERE m.shop_id=q.shop_id AND m.uid=q.uid AND m.direction='in'
                         ORDER BY m.id DESC LIMIT 1) AS preview FROM queue q""" + selection +
                """ ORDER BY CASE pending_reason WHEN 'unconfirmed' THEN 0 WHEN 'transfer_failed' THEN 0 WHEN 'failed' THEN 1
                   WHEN 'overdue' THEN 2 WHEN 'transfer_waiting' THEN 3 WHEN 'waiting' THEN 4 ELSE 5 END,
                   COALESCE(waiting_since, last_in_at, updated_at), shop_id,uid LIMIT ? OFFSET ?""",
                args + values + (limit, offset),
            ) if counts[kind] else []
        result = []
        for row in rows:
            conv = self._conversation(row)
            conv["waiting_seconds"] = None
            if conv["waiting_since"]:
                try:
                    start = datetime.strptime(conv["waiting_since"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=now.tzinfo)
                    conv["waiting_seconds"] = max(0, int((now-start).total_seconds()))
                except (ValueError, TypeError):
                    pass
            conv["human_active"] = bool((conv.get("human_takeover_until") or "") > iso(now))
            result.append(conv)
        return {"data": result, "counts": counts, "total": counts[kind], "limit": limit,
                "offset": offset, "has_more": offset + len(result) < counts[kind]}

    def pending_conversations(
        self, *, shop_id: Optional[str] = None, overdue_seconds: int = 120,
        limit: int = 50, offset: int = 0,
    ) -> list[dict[str, Any]]:
        return self.pending_page(shop_id=shop_id, overdue_seconds=overdue_seconds,
                                 limit=limit, offset=offset)["data"]

    # ------------------------------------------------------------------
    # 导出
    # ------------------------------------------------------------------
    def export(
        self, path: Path, *, days: int = 30, shop_id: Optional[str] = None
    ) -> int:
        """在独立只读快照上逐行导出，同一窗口的消息、尝试和风控只带出相关会话。"""
        if not 1 <= days <= 36500:
            raise ValueError("导出天数需在 1 到 36500 之间")
        now = now_beijing()
        since = iso(now - timedelta(days=days))
        clause, params = self._shop_clause(shop_id)
        window = " WHERE created_at BETWEEN ? AND ?" + clause
        args = (since, iso(now)) + params
        related = " UNION ".join(
            "SELECT shop_id,uid FROM " + table + window for table in ("messages", "replies", "risk_logs")
        )
        queries = (
            ("conversations", "SELECT * FROM conversations WHERE (shop_id,uid) IN (" + related
             + ") ORDER BY COALESCE(last_in_at,updated_at) DESC,shop_id,uid", args * 3),
            ("messages", "SELECT * FROM messages" + window + " AND is_attempt=0 ORDER BY id", args),
            ("replies", "SELECT * FROM replies" + window + " ORDER BY id", args),
            ("risk_logs", "SELECT * FROM risk_logs" + window + " ORDER BY id", args),
        )
        meta = {"exported_at": iso(now), "since": since, "shop_id": shop_id or "all"}
        count = 0
        with private_output(path) as pending:
            with closing(sqlite3.connect(self.path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
                db.row_factory = sqlite3.Row
                db.execute("BEGIN")
                with pending.open("w", encoding="utf-8") as out:
                    out.write(json.dumps(meta, ensure_ascii=False)[:-1])
                    for name, statement, values in queries:
                        out.write(',\n  "' + name + '": [')
                        for i, row in enumerate(db.execute(statement, values)):
                            value = self._conversation(row) if name == "conversations" else dict(row)
                            out.write((",\n    " if i else "\n    ") + json.dumps(value, ensure_ascii=False))
                            if name == "messages":
                                count += 1
                        out.write("\n  ]")
                    out.write("\n}\n")
        return count

    # ------------------------------------------------------------------
    # KV
    # ------------------------------------------------------------------
    def set_kv(self, key: str, value: Any) -> None:
        self._execute(
            "INSERT INTO kv (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, json.dumps(value, ensure_ascii=False)),
        )

    def get_kv(self, key: str, default: Any = None) -> Any:
        rows = self._query("SELECT value FROM kv WHERE key=?", (key,))
        if not rows:
            return default
        try:
            return json.loads(rows[0]["value"])
        except json.JSONDecodeError:
            return default


def stored_message_from_row(row: dict[str, Any]) -> StoredMessage:
    return StoredMessage(
        uid=str(row.get("uid", "")),
        direction=str(row.get("direction", "")),
        role=str(row.get("role", "")),
        content=str(row.get("content", "")),
        context_type=str(row.get("context_type", "")),
        created_at=str(row.get("created_at", "")),
        msg_id=str(row.get("msg_id", "")),
        platform_time=float(row.get("platform_time") or 0.0),
        shop_id=str(row.get("shop_id") or DEFAULT_SHOP),
    )


__all__ = ["Store", "StoredMessage", "stored_message_from_row", "DEFAULT_SHOP"]
