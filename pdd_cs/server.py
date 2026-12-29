# -*- coding: utf-8 -*-
"""本地监控面板（零依赖，只用标准库 http.server）。

多店铺：所有列表接口支持 ``?shop=<店铺id>`` 过滤；``/api/status`` 返回聚合状态与
每个店铺的独立状态；另有运营洞察、待处理队列、质检命中、会话搜索等接口。

页面在 ``pdd_cs/web/dashboard.html``，浅色商务风格，无外部前端依赖。

接口：
    GET  /                          面板页面
    GET  /healthz                   健康检查
    GET  /api/status                聚合状态 + 各店铺状态
    GET  /api/desk                  工作台快照（队列或会话分页，可选趋势）
    GET  /api/conversations         会话列表（?shop=&limit=&search=）
    GET  /api/messages              会话消息（?shop=&uid=）
    GET  /api/risk                  风控日志（?shop=&limit=）
    GET  /api/pending               待处理队列（?shop=）
    GET  /api/insights              运营洞察（?shop=）
    GET  /api/qc                    会话质检（?shop=&days=&force=1）
    GET  /api/search                会话搜索（?q=&shop=）
    GET  /api/simulate              决策测试台（?text=&shop=）
    POST /api/simulate              {"text": "...", "shop": "..."}
    POST /api/human/takeover        仅暂停本地自动回复
    POST /api/human/resume          到下一条新进线恢复
    POST /api/pending/finish        关闭已核实的会话轮次
"""
from __future__ import annotations

import hmac
import json
import logging
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Optional
from urllib.parse import parse_qs, urlparse

from . import __version__
from .config import Config
from .engine.service import PDDAutoReplyService
from .knowledge_templates import ensure_knowledge_templates
from .web_admin import (
    LoginManager,
    config_path,
    SettingsError,
    add_shop,
    apply_settings,
    apply_style,
    delete_shop,
    delete_shop_cookie,
    list_knowledge,
    KeywordConflict,
    keyword_snapshot,
    read_knowledge,
    read_persona,
    update_keywords,
    settings_snapshot,
    shop_snapshots,
    style_options_snapshot,
    test_alert,
    test_llm,
    update_shop,
    write_knowledge,
    write_persona,
)

logger = logging.getLogger("pdd_cs.server")

_WEB_DIR = Path(__file__).resolve().parent / "web"
_PAGE_PATH = _WEB_DIR / "dashboard.html"

_FALLBACK_PAGE = (
    "<!DOCTYPE html><html lang='zh-CN'><head><meta charset='utf-8'>"
    "<title>拼多多智能客服</title></head><body style='font-family:sans-serif;padding:40px'>"
    "<h1>拼多多智能客服</h1><p>面板页面文件缺失，请检查 pdd_cs/web/dashboard.html。</p>"
    "<p><a href='/api/status'>/api/status</a></p></body></html>"
)


def _load_page() -> str:
    try:
        html = _PAGE_PATH.read_text(encoding="utf-8")
        for name in ("admin.css", "dashboard.css", "admin.js", "rules.js", "desk.js"):
            html = html.replace("{{" + name + "}}", (_WEB_DIR / name).read_text(encoding="utf-8"))
        return html.replace("{{VERSION}}", __version__)
    except OSError as exc:  # pragma: no cover
        logger.error("读取面板页面失败: %s", exc)
        return _FALLBACK_PAGE


PAGE_HTML = _load_page()

_LOGIN_PAGE_PATH = _WEB_DIR / "login.html"
_LOGIN_FALLBACK = (
    "<!DOCTYPE html><html lang='zh-CN'><head><meta charset='utf-8'>"
    "<title>登录 · 拼多多智能客服</title></head>"
    "<body style='font-family:Sans-Serif;background:#0a1a33;color:#fff;display:grid;"
    "place-items:center;height:100vh;margin:0'><div><h1>安全登录</h1>"
    "<p>登录页文件缺失，请检查 pdd_cs/web/login.html。</p></div></body></html>"
)


def _load_login_page() -> str:
    try:
        html = _LOGIN_PAGE_PATH.read_text(encoding="utf-8")
    except OSError as exc:  # pragma: no cover
        logger.error("读取登录页面失败: %s", exc)
        return _LOGIN_FALLBACK
    return html.replace("{{VERSION}}", __version__)


LOGIN_HTML = _load_login_page()

#: 登录失败限速（内存；服务重启后清零）
_LOGIN_MAX_FAILURES = 8
_LOGIN_WINDOW_SECONDS = 300
_LOGIN_LOCK = threading.Lock()
_LOGIN_FAILURES: dict[str, list[float]] = {}


def _normalized_origin(value: str) -> tuple[str, str, int] | None:
    """解析一个 HTTP Origin，拒绝 Origin 不允许携带的路径/参数等。"""
    if not value or "?" in value or "#" in value or any(char.isspace() for char in value):
        return None
    try:
        parsed = urlparse(value)
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.path
            or parsed.params
            or parsed.query
            or parsed.fragment
            or parsed.netloc.endswith(":")
        ):
            return None
        port = parsed.port
        return (
            parsed.scheme,
            parsed.hostname.lower(),
            port if port is not None else (443 if parsed.scheme == "https" else 80),
        )
    except ValueError:
        return None


class _DashboardSessions:
    """当前面板进程的浏览器会话。访问令牌仅供登录验证，不直接写到 Cookie。"""

    lifetime = 7 * 24 * 60 * 60
    capacity = 128

    def __init__(self):
        self._lock = threading.Lock()
        self._expires: dict[str, float] = {}

    def issue(self, previous: str) -> str:
        now = time.monotonic()
        value = secrets.token_urlsafe(32)
        with self._lock:
            self._expires.pop(previous, None)
            while self._expires:
                first = next(iter(self._expires))
                if len(self._expires) < self.capacity and self._expires[first] > now:
                    break
                self._expires.pop(first)
            self._expires[value] = now + self.lifetime
        return value

    def valid(self, value: str) -> bool:
        with self._lock:
            if self._expires.get(value, 0) > time.monotonic():
                return True
            self._expires.pop(value, None)
        return False

    def revoke(self, value: str) -> None:
        with self._lock:
            self._expires.pop(value, None)


class DashboardServer:
    """把服务状态通过本地 HTTP 暴露给浏览器面板。"""

    def __init__(self, config: Config, service: PDDAutoReplyService):
        self.config = config
        self.service = service
        self.admin = LoginManager(config)
        self._httpd: Optional[ThreadingHTTPServer] = None
        self._thread: Optional[threading.Thread] = None

    @property
    def url(self) -> str:
        if self._httpd is not None:
            host, port = self._httpd.server_address[:2]
            return f"http://{host}:{port}/"
        return f"http://{self.config.server.host}:{self.config.server.port}/"

    def bind(self) -> None:
        """在连接店铺前占用面板端口，避免重复启动时出现看不见的后台接待。"""
        if self._httpd is not None:
            return
        host = (self.config.server.host or "").strip()
        token = (self.config.server.auth_token or "").strip()
        if host not in {"127.0.0.1", "localhost", "::1", "[::1]"} and not token:
            raise RuntimeError(
                f"server.host={host} 不是本机地址，必须设置 server.auth_token"
                "（或环境变量 PDD_CS_AUTH_TOKEN）后再启动面板；"
                "更安全的做法是保持 127.0.0.1，用 SSH 隧道访问。"
            )
        if token and len(token) < 16:
            logger.warning("server.auth_token 长度不足 16 位，建议改用更长的随机字符串")
        handler = self._make_handler()
        self._httpd = ThreadingHTTPServer(
            (self.config.server.host, self.config.server.port), handler
        )
        self._httpd.daemon_threads = True

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self.bind()
        assert self._httpd is not None
        self._thread = threading.Thread(target=self._httpd.serve_forever, name="dashboard", daemon=True)
        self._thread.start()
        logger.info("监控面板已启动: %s", self.url)

    def stop(self) -> None:
        if self._httpd:
            if self._thread and self._thread.is_alive():
                self._httpd.shutdown()
                self._thread.join(timeout=2)
            self._thread = None
            self._httpd.server_close()
            self._httpd = None

    # ------------------------------------------------------------------
    def _make_handler(self):
        service = self.service
        config = self.config
        admin = self.admin
        auth_token = (config.server.auth_token or "").strip()

        sessions = _DashboardSessions()

        class Handler(BaseHTTPRequestHandler):
            server_version = f"pdd-cs/{__version__}"

            def log_request(self, code: int | str = "-", size: int | str = "-") -> None:
                # Do not log the request target, client IP, headers, or body.
                # Targets may contain a legacy login token or customer searches.
                method = self.command if self.command in {"GET", "HEAD", "POST", "OPTIONS"} else "OTHER"
                logger.debug("dashboard: method=%s status=%s", method, code)

            def log_message(self, fmt: str, *args) -> None:  # noqa: A003
                # BaseHTTPRequestHandler's protocol errors can include raw request input.
                logger.debug("dashboard: HTTP protocol diagnostic")

            def end_headers(self) -> None:
                self.send_header("Referrer-Policy", "no-referrer")
                self.send_header("X-Content-Type-Options", "nosniff")
                super().end_headers()

            def _send_json(
                self, payload: Any, status: int = 200, headers: list | None = None
            ) -> None:
                body = json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                for name, value in headers or []:
                    self.send_header(name, value)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_OPTIONS(self) -> None:  # noqa: N802
                self.send_response(204)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def _send_html(self, html: str, status: int = 200, headers: list | None = None) -> None:
                nonce = secrets.token_urlsafe(18)
                body = html.replace("<script>", f'<script nonce="{nonce}">', 1).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("X-Frame-Options", "DENY")
                self.send_header(
                    "Content-Security-Policy",
                    "default-src 'none'; style-src 'unsafe-inline'; "
                    f"script-src 'nonce-{nonce}'; img-src 'self' data: blob:; "
                    "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
                )
                self.send_header("Cache-Control", "no-store")
                for name, value in headers or []:
                    self.send_header(name, value)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _session_id(self) -> str:
                for part in (self.headers.get("Cookie") or "").split(";"):
                    name, _, value = part.strip().partition("=")
                    if name == "pdd_cs_token":
                        return value.strip()
                return ""

            def _cookie_header(self) -> str:
                token = sessions.issue(self._session_id())
                secure = (
                    "; Secure"
                    if (self.headers.get("X-Forwarded-Proto") or "").strip().lower() == "https"
                    else ""
                )
                return (
                    f"pdd_cs_token={token}; Path=/; HttpOnly; SameSite=Lax; "
                    f"Max-Age={sessions.lifetime}{secure}"
                )

            def _clear_cookie_header(self) -> str:
                sessions.revoke(self._session_id())
                secure = (
                    "; Secure"
                    if (self.headers.get("X-Forwarded-Proto") or "").strip().lower() == "https"
                    else ""
                )
                return f"pdd_cs_token=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0{secure}"

            def _serve_login(self) -> None:
                self._send_html(LOGIN_HTML)

            def _client_ip(self) -> str:
                ip = (self.headers.get("X-Real-IP") or "").strip()
                if not ip:
                    ip = (self.headers.get("X-Forwarded-For") or "").split(",")[0].strip()
                return ip or (self.client_address[0] if self.client_address else "unknown")

            def _login_state(self) -> tuple[str, int, int]:
                now = time.monotonic()
                ip = self._client_ip()
                with _LOGIN_LOCK:
                    times = [
                        item
                        for item in _LOGIN_FAILURES.get(ip, [])
                        if now - item < _LOGIN_WINDOW_SECONDS
                    ]
                    if times:
                        _LOGIN_FAILURES[ip] = times
                    else:
                        _LOGIN_FAILURES.pop(ip, None)
                    retry = 0
                    if len(times) >= _LOGIN_MAX_FAILURES:
                        retry = max(1, int(_LOGIN_WINDOW_SECONDS - (now - min(times)) + 0.999))
                    return ip, len(times), retry

            def _record_login_failure(self, ip: str) -> None:
                now = time.monotonic()
                with _LOGIN_LOCK:
                    times = [
                        item
                        for item in _LOGIN_FAILURES.get(ip, [])
                        if now - item < _LOGIN_WINDOW_SECONDS
                    ]
                    times.append(now)
                    _LOGIN_FAILURES[ip] = times

            def _clear_login_failures(self, ip: str) -> None:
                with _LOGIN_LOCK:
                    _LOGIN_FAILURES.pop(ip, None)

            def _token_ok(self, query: dict[str, list[str]]) -> bool:
                if not auth_token:
                    return True
                supplied = (self.headers.get("X-Auth-Token") or "").strip()
                if supplied:
                    return hmac.compare_digest(supplied.encode(), auth_token.encode())
                if sessions.valid(self._session_id()):
                    return True
                # 旧书签只允许在首页交换会话。API 使用请求头或已登录 Cookie。
                if self.command == "GET" and urlparse(self.path).path == "/":
                    token = (query.get("token", [""])[0] or "").strip()
                    return bool(token) and hmac.compare_digest(token.encode(), auth_token.encode())
                return False

            def _reject(self) -> None:
                if self.path.startswith("/api/"):
                    self._send_json(
                        {
                            "error": "unauthorized",
                            "message": "需要登录：请打开面板登录页输入访问令牌，或使用 X-Auth-Token 请求头",
                        },
                        status=401,
                    )
                    return
                self._send_html(LOGIN_HTML, status=401)

            def _read_json(self) -> dict | None:
                """拒绝损坏的请求，不能把错误的 JSON 当成空表单保存。"""
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                    if length > 2 * 1024 * 1024:
                        self.close_connection = True
                        self._send_json({"error": "请求体超过 2 MiB，请分批提交"}, status=413)
                        return None
                    if length <= 0 or self.headers.get("Transfer-Encoding"):
                        raise ValueError
                    raw = self.rfile.read(length)
                    data = json.loads(raw.decode("utf-8"))
                    if not isinstance(data, dict):
                        raise ValueError
                    return data
                except (ValueError, RecursionError):
                    self.close_connection = True
                    self._send_json({"error": "请求体必须是有效的 JSON 对象"}, status=400)
                    return None

            def _discard_post_body(self) -> None:
                """拒绝请求时安全排空请求体，避免连接被重置。"""
                self.close_connection = True
                previous_timeout = self.connection.gettimeout()
                try:
                    length = int(self.headers.get("Content-Length") or 0)
                    if 0 < length <= 128 * 1024:
                        self.connection.settimeout(1.0)
                        self.rfile.read(length)
                except (ValueError, OSError):
                    pass
                finally:
                    try:
                        self.connection.settimeout(previous_timeout)
                    except OSError:
                        pass

            def _post_origin_ok(self) -> bool:
                # 反向代理的访问凭据也是浏览器的隐式权限，必须阻止跨站 POST。
                origin = self.headers.get("Origin")
                if (self.headers.get("Sec-Fetch-Site") or "").strip().lower() == "cross-site":
                    return False
                if origin is None:
                    return True  # 非浏览器 JSON 客户端不发送 Origin。
                scheme = (self.headers.get("X-Forwarded-Proto") or "http").strip().lower()
                host = (self.headers.get("Host") or "").strip()
                expected = _normalized_origin(f"{scheme}://{host}")
                supplied = _normalized_origin(origin)
                return expected is not None and supplied == expected

            def _handle_login(self) -> None:
                ip, failures, retry = self._login_state()
                if retry:
                    self._discard_post_body()
                    self._send_json(
                        {
                            "error": "too_many_attempts",
                            "message": f"尝试次数过多，请 {retry} 秒后再试",
                        },
                        status=429,
                        headers=[("Retry-After", str(retry))],
                    )
                    return
                media_type = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
                if media_type != "application/json":
                    self._discard_post_body()
                    self._send_json(
                        {"error": "unsupported_media_type", "message": "登录请求必须是 JSON"},
                        status=415,
                    )
                    return
                if not self._post_origin_ok():
                    self._discard_post_body()
                    self._send_json(
                        {"error": "cross_origin", "message": "跨站登录请求已拒绝"},
                        status=403,
                    )
                    return
                data = self._read_json()
                if data is None:
                    return
                supplied = str(data.get("token") or "").strip()
                if not auth_token:
                    self._send_json({"ok": True, "auth_required": False})
                    return
                if supplied and hmac.compare_digest(supplied.encode(), auth_token.encode()):
                    self._clear_login_failures(ip)
                    logger.info("dashboard: 登录成功")
                    self._send_json(
                        {"ok": True, "auth_required": True},
                        headers=[("Set-Cookie", self._cookie_header())],
                    )
                    return
                self._record_login_failure(ip)
                logger.warning("dashboard: 登录失败 attempts=%s", failures + 1)
                self._send_json(
                    {"error": "invalid_token", "message": "访问令牌不正确，请检查后重试"},
                    status=401,
                )

            @staticmethod
            def _shop(query: dict[str, list[str]]) -> Optional[str]:
                value = (query.get("shop", [""])[0] or "").strip()
                return value or None

            def _sync_config(self) -> None:
                service.config = service.config
                admin.config = service.config
                self.admin_sync()

            def admin_sync(self) -> None:
                admin.config = service.config

            def _reload(self) -> dict:
                """应用磁盘上的最新配置（网页保存后调用）。"""
                result = service.submit(service.reload_from_disk(allow_degraded=True), timeout=180)
                admin.config = service.config
                return {
                    "ok": True,
                    "setup_mode": result.get("setup_mode"),
                    "online_shops": result.get("online_shops"),
                    "shops": shop_snapshots(service.config, service.workers),
                    "warnings": result.get("startup_errors", {}),
                }

            def _reload_with(self, new_config) -> dict:
                result = service.submit(service.reload(new_config, allow_degraded=True), timeout=180)
                admin.config = service.config
                return {
                    "ok": True,
                    "setup_mode": result.get("setup_mode"),
                    "online_shops": result.get("online_shops"),
                    "shops": shop_snapshots(service.config, service.workers),
                    "warnings": result.get("startup_errors", {}),
                }

            # -- GET ----------------------------------------------------
            def do_GET(self) -> None:  # noqa: N802
                parsed = urlparse(self.path)
                path = parsed.path.rstrip("/") or "/"
                query = parse_qs(parsed.query)
                shop = self._shop(query)

                if path != "/healthz" and not self._token_ok(query):
                    if path in {"/", ""}:
                        self._serve_login()
                    else:
                        self._reject()
                    return

                if path == "/":
                    headers: list[tuple[str, str]] = []
                    query_token = (query.get("token", [""])[0] or "").strip()
                    if auth_token and query_token and hmac.compare_digest(query_token.encode(), auth_token.encode()):
                        headers.append(("Set-Cookie", self._cookie_header()))
                    self._send_html(PAGE_HTML, headers=headers)
                    return
                if path == "/healthz":
                    strict = query.get("strict", ["0"])[0] in {"1", "true", "yes"}
                    authorized = self._token_ok({})
                    # Liveness checks must not compete with customer data queries.
                    if not strict and not authorized:
                        self._send_json({"ok": True})
                        return
                    health = service.health()
                    if strict:
                        ok = health["ok"]
                        payload = {"ok": ok}
                        if authorized:
                            payload.update({key: health[key] for key in ("shops", "degraded", "startup_errors")})
                        self._send_json(payload, status=200 if ok else 503)
                        return
                    self._send_json(
                        {
                            "ok": True,
                            "state": health["state"],
                            "shops": len(health["shops"]),
                            "connected": len(health["shops"]) - len(health["degraded"]),
                        }
                    )
                    return
                if path == "/api/setup":
                    status = service.status()
                    self._send_json(
                        {
                            "config_path": str(service.config.source or ""),
                            "setup_mode": status.get("setup_mode"),
                            "shops": shop_snapshots(service.config, service.workers),
                            "capability": admin.capability(),
                            "settings": settings_snapshot(service.config),
                            "status": {
                                "started": status.get("started"),
                                "online_shops": status.get("online_shops"),
                                "shops_count": status.get("shops_count"),
                            },
                        }
                    )
                    return
                if path == "/api/shops":
                    self._send_json(
                        {
                            "ok": True,
                            "shops": shop_snapshots(service.config, service.workers),
                            "capability": admin.capability(),
                        }
                    )
                    return
                if path == "/api/settings":
                    self._send_json(
                        {
                            "ok": True,
                            "settings": settings_snapshot(service.config),
                            "capability": admin.capability(),
                        }
                    )
                    return
                if path == "/api/login/capability":
                    self._send_json({"ok": True, **admin.capability()})
                    return
                if path == "/api/login/chrome/session":
                    self._send_json({"ok": True, **admin.get_chrome_install()})
                    return
                if path == "/api/login/export" and getattr(service, "demo_mode", False):
                    self._send_json({"error": "演示模式不导出登录信息"}, status=403)
                    return
                if path == "/api/login/export":
                    shop_id = (query.get("shop_id", [""])[0] or "").strip()
                    if not shop_id:
                        self._send_json({"error": "缺少 shop_id 参数"}, status=400)
                        return
                    try:
                        self._send_json(admin.export_bundle(shop_id))
                    except SettingsError as exc:
                        self._send_json({"error": str(exc)}, status=400)
                    except Exception as exc:  # noqa: BLE001
                        logger.exception("导出登录态失败")
                        self._send_json({"error": f"导出失败：{exc}"}, status=500)
                    return
                if path.startswith("/api/login/sessions/"):
                    session_id = path.rsplit("/", 1)[-1]
                    try:
                        self._send_json({"ok": True, **admin.get_session(session_id)})
                    except SettingsError as exc:
                        self._send_json({"error": str(exc)}, status=404)
                    return
                if path == "/api/content/style/options":
                    self._send_json({"ok": True, **style_options_snapshot(service.config)})
                    return
                if path == "/api/content/persona":
                    self._send_json({"ok": True, "text": read_persona(service.config)})
                    return
                if path == "/api/content/knowledge":
                    file_name = (query.get("file", [""])[0] or "").strip()
                    if file_name:
                        self._send_json(
                            {
                                "ok": True,
                                "name": file_name,
                                "text": read_knowledge(service.config, file_name),
                            }
                        )
                    else:
                        self._send_json({"ok": True, "files": list_knowledge(service.config)})
                    return
                if path == "/api/rules/keywords":
                    try:
                        self._send_json({"ok": True, **keyword_snapshot(service.config)})
                    except SettingsError as exc:
                        self._send_json({"error": str(exc)}, status=400)
                    return
                if path == "/api/service/lint":
                    report = service.lint()
                    self._send_json(
                        {
                            "ok": report.ok,
                            "summary": report.summary(),
                            "issues": [
                                {
                                    "level": issue.level,
                                    "source": issue.source,
                                    "category": issue.category,
                                    "matched": issue.matched,
                                    "text": issue.text,
                                }
                                for issue in report.issues[:50]
                            ],
                        }
                    )
                    return
                if path == "/api/desk":
                    limit = max(1, min(100, _int(query.get("limit", ["8"])[0], 8)))
                    offset = max(0, _int(query.get("offset", ["0"])[0], 0))
                    days = _int(query.get("days", ["0"])[0], -1)
                    mode = query.get("mode", ["pending"])[0]
                    if days not in (0, 7, 14, 30) or mode not in ("pending", "conversations") or offset > 10000000:
                        self._send_json({"error": "列表或日期范围无效"}, status=400)
                        return
                    try:
                        result = service.desk(
                            shop_id=shop, limit=limit, offset=offset, days=days,
                            kind=query.get("kind", ["all"])[0],
                            search=query.get("search", [""])[0][:200], conversations=mode == "conversations",
                        )
                    except ValueError as exc:
                        self._send_json({"error": str(exc)}, status=400)
                        return
                    self._send_json(result)
                    return
                if path == "/api/status":
                    status = service.status()
                    status["refresh_seconds"] = config.dashboard.refresh_seconds
                    self._send_json(status)
                    return
                if path == "/api/conversations":
                    limit = min(500, max(1, _int(query.get("limit", ["50"])[0], 50)))
                    search = query.get("search", [""])[0]
                    self._send_json(
                        {"data": service.store.list_conversations(limit, shop_id=shop, search=search)}
                    )
                    return
                if path == "/api/messages":
                    uid = query.get("uid", [""])[0]
                    limit = min(500, max(1, _int(query.get("limit", ["50"])[0], 50)))
                    target_shop = shop or (service.default_worker.shop_id if service.default_worker else "default")
                    self._send_json(service.store.conversation_snapshot(uid, limit, target_shop))
                    return
                if path == "/api/risk":
                    limit = min(500, max(1, _int(query.get("limit", ["50"])[0], 50)))
                    self._send_json({"data": service.store.list_risk_logs(limit, shop_id=shop)})
                    return
                if path == "/api/pending":
                    self._send_json(service.pending_page(shop_id=shop))
                    return
                if path == "/api/insights":
                    self._send_json(service.insights(shop_id=shop))
                    return
                if path == "/api/qc":
                    days = _int(query.get("days", ["0"])[0], 0) or None
                    force = query.get("force", ["0"])[0] in {"1", "true", "yes"}
                    self._send_json(service.qc_scan(shop_id=shop, days=days, force=force))
                    return
                if path == "/api/search":
                    term = query.get("q", [""])[0]
                    limit = min(500, max(1, _int(query.get("limit", ["30"])[0], 30)))
                    self._send_json({"data": service.search(term, shop_id=shop, limit=limit)})
                    return
                if path == "/api/simulate":
                    text = query.get("text", [""])[0]
                    if not text:
                        self._send_json({"error": "缺少 text 参数"}, status=400)
                        return
                    self._send_json(service.simulate(text, shop_id=shop))
                    return
                self._send_json({"error": "not found"}, status=404)

            # -- POST ---------------------------------------------------
            def do_POST(self) -> None:  # noqa: N802
                parsed = urlparse(self.path)
                path = parsed.path.rstrip("/") or "/"
                query = parse_qs(parsed.query)
                if path == "/api/auth/login":
                    self._handle_login()
                    return
                if not self._token_ok(query):
                    self._discard_post_body()
                    self._reject()
                    return
                media_type = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
                if media_type != "application/json":
                    self._discard_post_body()
                    self._send_json(
                        {"error": "POST requests require application/json"}, status=415
                    )
                    return
                if not self._post_origin_ok():
                    self._discard_post_body()
                    self._send_json(
                        {"error": "Cross-origin POST requests are not allowed"}, status=403
                    )
                    return
                data = self._read_json()
                if data is None:
                    return
                try:
                    self._dispatch_post(path, data)
                except KeywordConflict as exc:
                    self._send_json({"error": str(exc)}, status=409)
                except SettingsError as exc:
                    self._send_json({"error": str(exc)}, status=400)
                except Exception as exc:  # noqa: BLE001
                    logger.exception("网页后台操作失败: %s", path)
                    self._send_json({"error": f"操作失败：{exc}"}, status=500)

            def _dispatch_post(self, path: str, data: dict) -> None:
                if getattr(service, "demo_mode", False) and path not in {
                    "/api/auth/logout", "/api/simulate", "/api/human/resume",
                    "/api/human/takeover", "/api/pending/finish",
                }:
                    self._send_json({"error": "演示模式只允许模拟接待与决策测试，未保存任何设置"}, status=403)
                    return
                if path == "/api/auth/logout":
                    self._send_json(
                        {"ok": True},
                        headers=[("Set-Cookie", self._clear_cookie_header())],
                    )
                    return
                if path == "/api/simulate":
                    text = str(data.get("text") or "").strip()
                    if not text:
                        self._send_json({"error": "缺少 text"}, status=400)
                        return
                    self._send_json(service.simulate(text, shop_id=data.get("shop") or None))
                    return
                if path in ("/api/human/resume", "/api/human/takeover", "/api/pending/finish"):
                    try:
                        result = service.submit(service.manage_conversation(
                            path.rsplit("/", 1)[1], str(data.get("uid") or "").strip(),
                            str(data.get("shop") or data.get("shop_id") or "").strip() or None,
                            data.get("inbound_count"),
                        ))
                    except ValueError as exc:
                        self._send_json({"error": str(exc)}, status=400)
                        return
                    self._send_json(result, status=200 if result.get("ok") else 409)
                    return
                if path == "/api/settings":
                    apply_settings(service.config, data)
                    new_config = Config.load(config_path(service.config))
                    result = self._reload_with(new_config)
                    result["settings"] = settings_snapshot(service.config)
                    result["restart_required"] = bool(data.get("server"))
                    self._send_json(result)
                    return
                if path == "/api/settings/test-llm":
                    self._send_json({"ok": True, **test_llm(service.config)})
                    return
                if path == "/api/settings/test-alert":
                    self._send_json({"ok": True, **test_alert(service.config)})
                    return
                if path == "/api/shops/add":
                    add_shop(service.config, str(data.get("id") or ""), str(data.get("name") or ""))
                    self._send_json(self._reload())
                    return
                if path == "/api/shops/update":
                    update_shop(
                        service.config,
                        str(data.get("shop_id") or ""),
                        name=data.get("name") if "name" in data else None,
                        enabled=bool(data["enabled"]) if "enabled" in data else None,
                    )
                    self._send_json(self._reload())
                    return
                if path == "/api/shops/delete":
                    delete_shop(service.config, str(data.get("shop_id") or ""))
                    self._send_json(self._reload())
                    return
                if path == "/api/login/chrome/install":
                    session = admin.start_chrome_install()
                    self._send_json({"ok": True, **session})
                    return
                if path == "/api/login/qr/cancel":
                    result = admin.cancel_qr_login(str(data.get("session_id") or ""))
                    self._send_json({"ok": True, **result})
                    return
                if path == "/api/login/qr":
                    session = admin.start_qr_login(str(data.get("shop_id") or ""))
                    self._send_json({"ok": True, **session})
                    return
                if path == "/api/login/browser":
                    session = admin.start_browser_login(str(data.get("shop_id") or ""))
                    self._send_json({"ok": True, **session})
                    return
                if path == "/api/login/cookie":
                    result = admin.cookie_login(
                        str(data.get("shop_id") or ""),
                        str(data.get("cookie") or ""),
                        anti_content=str(data.get("anti_content") or ""),
                    )
                    reload_result = self._reload()
                    self._send_json({"ok": True, **result, "reload": reload_result})
                    return
                if path == "/api/login/import":
                    result = admin.import_bundle(
                        str(data.get("shop_id") or ""), str(data.get("text") or "")
                    )
                    reload_result = self._reload()
                    self._send_json({"ok": True, **result, "reload": reload_result})
                    return
                if path == "/api/login/logout":
                    removed = delete_shop_cookie(service.config, str(data.get("shop_id") or ""))
                    self._send_json({"ok": True, "removed": removed, **self._reload()})
                    return
                if path == "/api/content/style/apply":
                    style_result = apply_style(service.config, data)
                    reload_result = self._reload()
                    self._send_json({**style_result, "reload": reload_result})
                    return
                if path == "/api/content/persona":
                    write_persona(service.config, str(data.get("text") or ""))
                    result = self._reload()
                    result["message"] = "人设已保存并生效"
                    self._send_json(result)
                    return
                if path == "/api/content/knowledge/templates":
                    result = ensure_knowledge_templates(service.config)
                    reload_result = self._reload()
                    self._send_json(
                        {
                            **result,
                            "ok": True,
                            "files": list_knowledge(service.config),
                            "reload": reload_result,
                        }
                    )
                    return
                if path == "/api/content/knowledge":
                    write_knowledge(
                        service.config,
                        str(data.get("name") or ""),
                        str(data.get("text") or ""),
                    )
                    result = self._reload()
                    result["message"] = "知识库已保存并生效"
                    self._send_json(result)
                    return
                if path == "/api/rules/keywords":
                    rules = data.get("rules") or []
                    saved = update_keywords(service.config, rules, data.get("revision"), active_rules=service.rules)
                    status = service.status()
                    reload_result = {
                        "setup_mode": status["setup_mode"],
                        "online_shops": status["online_shops"],
                        "shops": shop_snapshots(service.config, service.workers),
                        "warnings": status["startup_errors"],
                    }
                    lint_report = service.lint()
                    self._send_json(
                        {
                            **reload_result,
                            "ok": True,
                            **saved,
                            "lint": {
                                "ok": lint_report.ok,
                                "summary": lint_report.summary(),
                                "issues": [
                                    {
                                        "level": issue.level,
                                        "source": issue.source,
                                        "category": issue.category,
                                        "matched": issue.matched,
                                    }
                                    for issue in lint_report.issues[:20]
                                ],
                            },
                        }
                    )
                    return
                if path == "/api/service/reload":
                    self._send_json(self._reload())
                    return
                self._send_json({"error": "not found"}, status=404)

        return Handler


def _int(value: str, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


__all__ = ["DashboardServer", "PAGE_HTML", "LOGIN_HTML"]
