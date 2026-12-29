# -*- coding: utf-8 -*-
"""监控面板测试（商务版面板 + 全部接口）。"""
from __future__ import annotations

import json
import logging
import urllib.error
import urllib.request
from urllib.parse import quote

from pdd_cs.server import DashboardServer, PAGE_HTML


def _get(url: str) -> str:
    with urllib.request.urlopen(url, timeout=5) as resp:
        return resp.read().decode("utf-8")


def _post(url: str, payload: dict) -> dict:
    data = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(
        url, data=data, headers={"Content-Type": "application/json"}, method="POST"
    )
    with urllib.request.urlopen(request, timeout=5) as resp:
        return json.loads(resp.read().decode("utf-8"))


def test_dashboard_has_navigation_onboarding_and_interactive_queue():
    """可访问的六个独立页面和首次接待流程，在安装包内也应完整。"""
    for name, label in (("overview", "接待工作台"), ("insights", "运营洞察"),
                        ("testing", "决策测试台"), ("shops", "店铺与登录"),
                        ("settings", "系统设置"), ("content", "话术与知识库")):
        assert f'data-view="{name}"' in PAGE_HTML
        assert f'id="view-{name}"' in PAGE_HTML
        assert label in PAGE_HTML
    for marker in ("运行中心", "会话监控", "风控与合规事件", "接待策略", "待处理队列",
                   "会话质检", "全部店铺", "扫码登录", "粘贴 Cookie", 'id="login-modal"',
                   'id="queue-filters"', 'id="conv-search"', 'id="trend-plot"', 'id="resume-ai-btn"',
                   'id="finish-btn"', 'id="show-menu"', 'aria-label="工作台导航"', ":focus-visible",
                   "prefers-reduced-motion"):
        assert marker in PAGE_HTML, marker
    assert PAGE_HTML.index("准备话术") < PAGE_HTML.index("模拟咨询") < PAGE_HTML.index("连接店铺")
    for name in ("admin.css", "dashboard.css", "admin.js", "rules.js", "desk.js"):
        assert "{{" + name + "}}" not in PAGE_HTML


def test_dashboard_endpoints(service):
    service.config.server.port = 0
    dashboard = DashboardServer(service.config, service)
    dashboard.start()
    try:
        base = dashboard.url
        html = _get(base)
        assert "运行中心" in html

        health = json.loads(_get(base + "healthz"))
        assert health["ok"] is True

        status = json.loads(_get(base + "api/status"))
        assert status["app"]
        assert "sla" in status
        assert "today" in status
        assert "policy" in status
        assert status["shops_count"] >= 1
        assert status["shops"][0]["shop_id"]
        policy = status["policy"]
        assert policy["first_response_seconds"] == 180
        assert 0 < policy["duplicate_threshold"] <= 1
        assert policy["session_reply_limit"] >= 1

        conversations = json.loads(_get(base + "api/conversations"))
        assert "data" in conversations

        risk = json.loads(_get(base + "api/risk"))
        assert "data" in risk

        # GET 测试台
        pending = json.loads(_get(base + "api/pending"))
        assert "data" in pending
        insights = json.loads(_get(base + "api/insights"))
        for key in ("hourly", "transfer_reasons", "top_rules", "knowledge_gaps"):
            assert key in insights
        qc = json.loads(_get(base + "api/qc?force=1"))
        for key in ("hits", "summary", "scanned_conversations"):
            assert key in qc
        search = json.loads(_get(base + "api/search?q=" + quote("不存在")))
        assert search["data"] == []

        simulate = json.loads(_get(base + "api/simulate?text=" + quote("什么时候发货")))
        assert simulate["action"] == "keyword"
        assert simulate["content"]
        assert simulate.get("shop_id")

        # POST 测试台
        simulate2 = _post(base + "api/simulate", {"text": "我要退货"})
        assert simulate2["action"] == "transfer"

        # 缺少参数 -> 400
        try:
            _get(base + "api/simulate")
        except urllib.error.HTTPError as exc:
            assert exc.code == 400
        else:  # pragma: no cover
            raise AssertionError("缺少 text 参数应返回 400")

        # 未知路径 -> 404
        try:
            _get(base + "api/unknown")
        except urllib.error.HTTPError as exc:
            assert exc.code == 404
        else:  # pragma: no cover
            raise AssertionError("未知路径应返回 404")
    finally:
        dashboard.stop()


def _request(url: str, token: str = "", method: str = "GET", payload: dict | None = None,
             headers: dict | None = None):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    request_headers = {"Content-Type": "application/json"}
    if token:
        request_headers["X-Auth-Token"] = token
    request_headers.update(headers or {})
    request = urllib.request.Request(url, data=data, headers=request_headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=5) as resp:
            return resp.status, resp.read().decode("utf-8"), dict(resp.headers)
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8"), dict(exc.headers)


def test_dashboard_auth_token(service):
    token = "t" * 32
    service.config.server.port = 0
    service.config.server.auth_token = token
    service.config.server.host = "127.0.0.1"
    dashboard = DashboardServer(service.config, service)
    dashboard.start()
    try:
        base = dashboard.url
        # 健康检查始终放行（给容器/监控用）
        code, body, _ = _request(base + "healthz")
        assert code == 200 and json.loads(body) == {"ok": True}
        code, body, _ = _request(base + "healthz?strict=1")
        assert code == 503 and json.loads(body) == {"ok": False}
        code, body, _ = _request(base + "healthz?strict=1", token=token)
        assert code == 503 and {"shops", "degraded", "startup_errors"} <= json.loads(body).keys()

        # 未登录：页面展示漂亮登录页（200），API 仍返回 401
        code, body, headers = _request(base)
        assert code == 200 and "安全登录" in body and "login-form" in body
        assert token not in body
        assert "pdd_cs_token=" not in headers.get("Set-Cookie", "")
        code, body, _ = _request(base + "api/status")
        assert code == 401
        code, body, _ = _request(base + "api/simulate", method="POST", payload={"text": "你好"})
        assert code == 401

        # 错误令牌 -> 401；正确令牌 -> 写入 HttpOnly Cookie
        code, body, _ = _request(
            base + "api/auth/login", method="POST", payload={"token": "wrong-token"}
        )
        assert code == 401 and "不正确" in body
        code, body, headers = _request(
            base + "api/auth/login", method="POST", payload={"token": token}
        )
        assert code == 200 and json.loads(body)["ok"] is True
        set_cookie = headers.get("Set-Cookie", "")
        assert "pdd_cs_token=" in set_cookie and "HttpOnly" in set_cookie and "SameSite=Lax" in set_cookie
        assert token not in set_cookie
        cookie = set_cookie.split(";", 1)[0]
        code, body, _ = _request(base, headers={"Cookie": cookie})
        assert code == 200 and "运行中心" in body
        code, body, _ = _request(base + "api/status", headers={"Cookie": cookie})
        assert code == 200

        # 跨站登录请求被拒绝
        code, body, _ = _request(
            base + "api/auth/login", method="POST", payload={"token": token},
            headers={"Origin": "https://evil.example"},
        )
        assert code == 403

        # ?token= 访问页面会写入 Cookie
        code, body, headers = _request(base + "?token=" + token)
        assert code == 200 and "运行中心" in body
        assert "pdd_cs_token=" in headers.get("Set-Cookie", "")

        # 退出登录：清除 Cookie
        code, body, headers = _request(
            base + "api/auth/logout", method="POST", payload={}, headers={"Cookie": cookie}
        )
        assert code == 200 and "Max-Age=0" in headers.get("Set-Cookie", "")
        code, _, _ = _request(base + "api/desk", headers={"Cookie": cookie})
        assert code == 401
        code, body, _ = _request(base + "api/status")
        assert code == 401

        # 请求头带令牌 -> 正常
        code, body, _ = _request(base + "api/status", token=token)
        assert code == 200
        assert json.loads(body)["app"]
        code, body, _ = _request(base + "api/simulate", token=token, method="POST", payload={"text": "什么时候发货"})
        assert code == 200
    finally:
        dashboard.stop()


def test_dashboard_request_metadata_is_not_logged(service, caplog):
    token = "synthetic-dashboard-secret-for-test"
    customer_search = "synthetic-private-customer-search"
    caller_address = "192.0.2.19"
    service.config.server.port = 0
    service.config.server.auth_token = token
    dashboard = DashboardServer(service.config, service)
    dashboard.start()
    try:
        base = dashboard.url
        with caplog.at_level(logging.DEBUG, logger="pdd_cs.server"):
            code, _, headers = _request(base + "?token=" + quote(token))
            assert code == 200
            assert headers["Referrer-Policy"] == "no-referrer"
            code, _, headers = _request(base + "api/search?q=" + quote(customer_search), token=token)
            assert code == 200
            assert headers["Referrer-Policy"] == "no-referrer"
            code, _, _ = _request(
                base + "api/auth/login",
                method="POST",
                payload={"token": token},
                headers={"X-Real-IP": caller_address},
            )
            assert code == 200
        dashboard_log = "\n".join(
            record.getMessage() for record in caplog.records if record.name == "pdd_cs.server"
        )
        assert "method=GET status=200" in dashboard_log
        assert "登录成功" in dashboard_log
        assert all(item not in dashboard_log for item in (token, customer_search, caller_address))
    finally:
        dashboard.stop()


def test_public_bind_requires_token(service):
    import pytest

    service.config.server.host = "0.0.0.0"
    service.config.server.port = 0
    service.config.server.auth_token = ""
    dashboard = DashboardServer(service.config, service)
    with pytest.raises(RuntimeError) as excinfo:
        dashboard.start()
    assert "auth_token" in str(excinfo.value)

def _ask(service, uid, shop_id="default"):
    service.store.record_inbound(
        uid=uid, nickname="小雨", role="OTHER", context_type="text", content="还有其他颜色吗？",
        shop_id=shop_id,
    )


def test_desk_pagination_scope_and_validation(service, monkeypatch):
    for i in range(17):
        _ask(service, f"c-{i:03}")
    _ask(service, "c-000", "other")
    service.config.server.port = 0
    service.config.pending.max_items = 5
    dashboard = DashboardServer(service.config, service)
    dashboard.start()
    try:
        base = dashboard.url + "api/desk?"
        monkeypatch.setattr(service.qc, "scan", lambda *a, **kw: (_ for _ in ()).throw(AssertionError("不应质检")))
        full = json.loads(_get(base + "days=7&limit=100"))
        assert full["page"]["counts"]["all"] == full["status"]["pending_count"] == 18
        assert len(full["page"]["data"]) == 5
        assert "pending" not in full["status"]
        assert len(full["daily"]) == 7
        assert full["daily"][-1]["inbound_messages"] == full["status"]["today"]["inbound_messages"]
        page = json.loads(_get(base + "shop=default&offset=15&limit=5"))
        assert "daily" not in page
        assert not page["page"]["has_more"] and page["page"]["total"] == 17
        assert [row["uid"] for row in page["page"]["data"]] == ["c-015", "c-016"]
        assert {row["shop_id"] for row in page["page"]["data"]} == {"default"}
        search = json.loads(_get(base + "shop=default&mode=conversations&search=c-00&limit=3"))
        assert search["page"]["has_more"] and len(search["page"]["data"]) == 3
        assert json.loads(_get(base + "kind=failed"))["page"]["total"] == 0
        for bad in ("days=1", "days=month", "mode=all", "kind=bad", "offset=99999999999999999999999"):
            assert _request(base + bad)[0] == 400
        for days in (14, 30):
            assert len(json.loads(_get(base+f"days={days}"))["daily"]) == days
    finally:
        dashboard.stop()


def test_desk_requires_auth_and_ends_only_this_round(service):
    _ask(service, "buyer")
    _ask(service, "buyer", "other")
    token = "temporary-desk-access-for-test"
    service.config.server.auth_token = token
    service.config.server.port = 0
    dashboard = DashboardServer(service.config, service)
    dashboard.start()
    try:
        api = dashboard.url + "api/"
        data = {"uid": "buyer", "shop": "default", "inbound_count": 1}

        def post(path, **updates):
            return _request(api+path, token, "POST", {**data, **updates})[0]

        for path in ("desk", "messages?uid=buyer"):
            assert _request(api+path)[0] == 401
        for path in ("human/takeover", "human/resume", "pending/finish"):
            assert _request(api+path, method="POST", payload=data)[0] == 401
        assert post("human/takeover", shop="missing") == 400
        assert post("human/takeover") == 200
        assert service.store.get_human_takeover("buyer") is not None
        assert service.store.get_human_takeover("buyer", shop_id="other") is None
        snapshot = json.loads(_request(api+"messages?uid=buyer&shop=default", token)[1])
        assert snapshot["conversation"]["pending"]
        assert snapshot["conversation"]["inbound_count"] == len(snapshot["data"]) == 1
        _ask(service, "buyer")
        assert post("pending/finish", inbound_count=True) == 400
        assert post("pending/finish") == 409
        assert post("pending/finish", inbound_count=2) == 200
        assert post("pending/finish", inbound_count=2) == 409
        assert service.store.get_human_takeover("buyer") is not None
        assert not service.pending("default")
        assert post("human/resume") == 200
        assert not service.store.get_human_takeover("buyer")
        assert len(service.pending("other")) == 1
        _ask(service, "buyer")
        assert len(service.pending("default")) == 1
        assert len(service.store.get_messages("buyer")) == 3
        assert service.store.get_conversation("buyer")["outbound_count"] == 0
    finally:
        dashboard.stop()


def test_html_protection_and_demo_write_barrier(service):
    service.demo_mode = True
    service.config.server.port = 0
    dashboard = DashboardServer(service.config, service)
    dashboard.start()
    try:
        base = dashboard.url
        code, html, headers = _request(base)
        assert code == 200 and "{{" + "desk.js}}" not in html
        assert headers["X-Frame-Options"] == "DENY"
        policy = headers["Content-Security-Policy"]
        assert "script-src 'nonce-" in policy and '<script nonce="' in html
        assert _request(base)[2]["Content-Security-Policy"] != policy
        assert json.loads(_get(base + "api/desk"))["demo"]
        assert _request(base + "api/login/export?shop_id=default")[0] == 403
        for path in ("settings", "settings/test-llm", "settings/test-alert", "login/browser", "login/cookie",
                     "shops/delete", "service/reload", "content/persona", "rules/keywords"):
            assert _request(base + "api/" + path, method="POST", payload={})[0] == 403
        assert _request(base+"api/simulate", method="POST", payload={"text": "你好"})[0] == 200
        ext = {"Origin": "chrome-extension://test"}
        assert _request(base+"api/simulate", method="POST", payload={"text": "你好"}, headers=ext)[0] == 403
        assert "Access-Control-Allow-Origin" not in _request(base+"api/desk", headers=ext)[2]
        for raw in (b"", b"{", b"null", b"[]", b"\xff"):
            req = urllib.request.Request(base+"api/settings", data=raw, headers={"Content-Type":"application/json"})
            try:
                with urllib.request.urlopen(req, timeout=3):
                    raise AssertionError("错误请求不应被当成配置")
            except urllib.error.HTTPError as exc:
                assert exc.code == 400
    finally:
        dashboard.stop()
