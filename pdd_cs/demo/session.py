# -*- coding: utf-8 -*-
"""无店铺演示：启动两个 Mock 拼多多店铺 + 多店铺智能客服 + 监控面板。

用途：
    - 没有真实拼多多店铺账号时，体验多店铺完整链路；
    - 截图 / 录制演示视频；
    - 验证决策、转人工、质检与面板是否正常。

运行：
    python -m pdd_cs demo                 # 默认 180 秒后退出
    python -m pdd_cs demo --seconds 0     # 一直运行，Ctrl+C 停止
    python -m pdd_cs demo --port 38619    # 指定面板端口
"""
from __future__ import annotations

import asyncio
import shutil
import tempfile
import webbrowser
from contextlib import AsyncExitStack, asynccontextmanager
from datetime import timedelta
from pathlib import Path

import yaml

from pdd_cs.config import TEMPLATE_CONFIG_DIR, Config, ensure_dirs
from pdd_cs.engine.rules import KeywordRule
from pdd_cs.engine.service import PDDAutoReplyService
from pdd_cs.pdd.auth import CookieStore
from pdd_cs.server import DashboardServer
from pdd_cs.utils import now_beijing

from .mock import MockPDDServer

DEMO_COOKIE = (
    "PASS_ID=demo-pass; SUB_PASS_ID=demo-sub; MSA=demo-msa; SUB_SYS_ID=demo-sys; "
    "pdd_user_id=1; pdd_user_uin=1; anti_content=demo-anti; api_uid=demo-api"
)

# (店铺, uid, 昵称, 文本, 等待秒数)
SCENARIO = [
    ("shop-a", "demo-a1", "小圆", "你好，请问什么时候发货呀？", 1.0),
    ("shop-b", "demo-b1", "阿泽", "发什么快递呢？", 1.6),
    ("shop-a", "demo-a2", "Momo", "能便宜点吗？", 1.6),
    ("shop-b", "demo-b2", "大熊", "收到的衣服有点大，我要退货", 1.8),
    ("shop-a", "demo-a3", "小鹿", "返现吗？", 1.8),
    ("shop-b", "demo-b3", "晴天", "多久能到呀", 1.6),
    ("shop-a", "demo-a4", "豆豆", "你好在吗", 1.4),
]


def _build_config(port: int, mock_a: MockPDDServer, mock_b: MockPDDServer, root: Path) -> Config:
    # 只复制包内示例，不使用运行目录里的店铺、规则、登录凭据或数据库。
    shutil.copytree(TEMPLATE_CONFIG_DIR, root / "config")
    source = root / "config" / "config.yaml"
    data = yaml.safe_load((root / "config" / "config.example.yaml").read_text(encoding="utf-8"))
    data["app"]["data_dir"] = "data-demo"
    for section in ("llm", "speech", "alerts", "monitor", "business_hours", "human_hours"):
        data.setdefault(section, {})["enabled"] = False
    data["monitor"]["heartbeat_url"] = ""
    data["alerts"].update(webhook_url="", sms_webhook_url="", email_enabled=False)
    data["llm"]["api_key_env"] = "PDD_DEMO_UNUSED"
    data["speech"]["api_key_env"] = "PDD_DEMO_UNUSED"
    data["pdd"]["poll_conversations"] = False
    data["behavior"] = {
        **data.get("behavior", {}),
        "reply_delay_seconds": 0.3,
        "reply_delay_jitter": 0.4,
    }
    data["compliance"] = {
        **data.get("compliance", {}),
        "risk": {**data["compliance"]["risk"], "min_send_interval_seconds": 0.2},
    }
    data["server"] = {"host": "127.0.0.1", "port": port}
    data["dashboard"] = {"enabled": True, "refresh_seconds": 5}
    data["shops"] = [
        {
            "id": "shop-a",
            "name": "雾屿女装",
            "cookie_file": str(root / "data-demo" / "cookies-a.json"),
            "overrides": {
                "pdd": {"base_url": mock_a.base_url, "ws_url": mock_a.ws_url},
                "compliance": {"human_handoff": {"assign_cs_name": "小美"}},
            },
        },
        {
            "id": "shop-b",
            "name": "方寸生活",
            "cookie_file": str(root / "data-demo" / "cookies-b.json"),
            "overrides": {"pdd": {"base_url": mock_b.base_url, "ws_url": mock_b.ws_url}},
        },
    ]
    source.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")
    config = Config(data, root=root, source=source)
    config.server.auth_token = ""
    return config


def _seed_traffic(store) -> None:
    """只向临时库写入示例，用于体验趋势切换、搜索、接管和队列分页。"""
    now = now_beijing()
    names = ["柚子", "小橙", "白桃", "蓝莓", "橄榄", "荔枝", "小麦", "青柠", "星星", "阿梨"]
    qa = [
        ("这款还有其他颜色吗？", "可以查看商品详情页的颜色选项，您更喜欢哪一种？"),
        ("请问什么时候发货？", "发货时间以订单页面标注为准，我可以帮您核对。"),
        ("可以改地址吗？", "请先查看订单详情里的修改地址入口。"),
        ("收到啦，很喜欢", "谢谢您的喜欢，祝您使用愉快！"),
        ("有礼品包装吗？", "方便告诉我您看中的是哪一款吗？"),
    ]
    for age in range(29, -1, -1):
        count = (43, 62, 51, 68, 49, 56, 72, 58, 83, 71, 96, 84, 110, 98)[(13-age) % 14]
        day = now - timedelta(days=age)
        for i in range(count):
            when = day.replace(hour=0, minute=0, second=0, microsecond=0)
            span = (now.hour * 3600 + now.minute * 60 + now.second) if not age else 86400
            when += timedelta(seconds=(max(0, span - 300) * i // count))
            if when + timedelta(seconds=120) > now:
                continue
            shop = "shop-b" if i % 5 < 2 else "shop-a"
            uid = f"demo-{age:02}-{i:03}"
            question, answer = qa[(age+i) % len(qa)]
            store.record_inbound(uid=uid, nickname=names[i % len(names)], role="OTHER", context_type="text",
                                 content=question, created_at=when, shop_id=shop)
            transferred = (i + age) % 17 == 0
            store.record_outbound(uid=uid, content=answer if not transferred else "[转接]",
                                  action="keyword" if not transferred else "transfer",
                                  result="auto_reply" if not transferred else "transfer",
                                  rule_id="发货咨询" if question == qa[1][0] and not transferred else "",
                                  reason="修改订单信息" if transferred else "", created_at=when+timedelta(seconds=9),
                                  shop_id=shop)
            if transferred:
                store.record_outbound(uid=uid, content="您好，我来帮您处理。", action="human",
                                      result="human", created_at=when+timedelta(seconds=46), shop_id=shop)
    for i, (nickname, text, age, result) in enumerate([
        ("南风", "退货已经寄出了，能帮忙看一下进度吗？", 248, "transfer_failed"),
        ("林小满", "我下单的米白色，可以换成浅灰色吗？", 361, ""),
        ("小鹿同学", "刚才订单里填错了地址，怎么修改？", 172, ""),
        ("胖橘", "可以帮忙确认一下发货时间吗？", 65, ""),
        ("可可", "两件一起买，包装可以分开吗？", 27, ""),
    ]):
        tag = "shop-b" if i % 2 == 0 else "shop-a"
        buyer = f"demo-queue-{i}"
        if not i:
            # 只提供虚构资料，展示客服如何从质检结果返回完整对话。
            for index, (question, answer) in enumerate([
                ("昨天申请了退货，在哪里看寄回地址？", "请在订单详情中打开售后进度，按页面显示的地址寄回。"),
                ("寄出后要填写快递单号吗？", "您可以在售后详情中查看寄回方式。如果选择自行寄回，请按页面提示填写物流信息。"),
            ]):
                when = now - timedelta(minutes=48-index*3)
                store.record_inbound(uid=buyer, nickname=nickname, role="OTHER", context_type="text",
                                     content=question, created_at=when, shop_id=tag)
                store.record_outbound(uid=buyer, content=answer, action="human", result="human",
                                      created_at=when+timedelta(seconds=25), shop_id=tag)
            store.set_last_order(buyer, {"goods_name": "棉麻靠垫套 · 米白", "order_id": "DEMO-2876"}, shop_id=tag)
        store.record_inbound(uid=buyer, nickname=nickname, role="OTHER", context_type="text",
                             content=text, created_at=now-timedelta(seconds=age), shop_id=tag)
        if result:
            store.record_outbound(uid=buyer, content="[转接未完成]", action="transfer", result="transfer",
                                  status="failed", created_at=now-timedelta(seconds=age-5), shop_id=tag)


@asynccontextmanager
async def demo_session(port: int = 0, *, token: str = ""):
    """独立临时环境供演示和浏览器测试共用，默认由系统分配空闲端口。"""
    async with AsyncExitStack() as stack:
        root = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="pdd-cs-demo-")))
        mock_a = await MockPDDServer(shop_name="雾屿女装").start()
        stack.push_async_callback(mock_a.stop)
        mock_b = await MockPDDServer(shop_name="方寸生活").start()
        stack.push_async_callback(mock_b.stop)
        config = _build_config(port, mock_a, mock_b, root)
        config.server.port = port
        config.server.auth_token = token
        ensure_dirs(config)
        for profile in config.shops:
            CookieStore(profile.cookie_file).save_text(DEMO_COOKIE)

        service = PDDAutoReplyService(config)
        service.demo_mode = True
        # 演示平台规则拦截：一条包含「好评返现 / 加微信」的违规话术，
        # 引擎会在发送前拦截并改为兜底话术 + 转人工，同时写入风控/质检。
        service.rules.keywords.insert(
            0,
            KeywordRule(
                id="demo-risky",
                patterns=["返现吗"],
                reply="可以的，好评返现～加微信给您返现哦",
                priority=1,
            ),
        )
        dashboard = DashboardServer(config, service)
        mocks = {"shop-a": mock_a, "shop-b": mock_b}
        stack.push_async_callback(service.stop)
        await service.start()

        # 造一点“历史会话”，让会话质检 / 洞察 / 知识缺口在演示里有内容可看
        base = now_beijing() - timedelta(hours=2)
        seed = service.store
        _seed_traffic(seed)
        seed.record_inbound(uid="demo-qc-1", nickname="七月", role="OTHER",
                            context_type="text", content="什么时候发货", created_at=base,
                            shop_id="shop-a")
        seed.record_outbound(uid="demo-qc-1", content="放心，今天一定发，包退", action="keyword",
                             result="auto_reply", status="sent", created_at=base + timedelta(seconds=20),
                             shop_id="shop-a")
        seed.record_inbound(uid="demo-qc-2", nickname="安然", role="OTHER",
                            context_type="text", content="在吗？怎么没人理", created_at=base,
                            shop_id="shop-b")
        seed.record_inbound(uid="demo-qc-3", nickname="向日葵", role="OTHER",
                            context_type="text", content="你们支持以旧换新吗", created_at=base,
                            shop_id="shop-b")
        seed.record_outbound(uid="demo-qc-3", content="", action="no_match", result="no_match",
                             status="skipped", question="你们支持以旧换新吗",
                             created_at=base + timedelta(seconds=5), shop_id="shop-b")

        for _ in range(80):
            if all(w.channel and w.channel.connected for w in service.workers.values()):
                break
            await asyncio.sleep(0.15)
        dashboard.start()
        if not port:
            from urllib.parse import urlsplit
            config.server.port = urlsplit(dashboard.url).port or 0
        stack.push_async_callback(asyncio.to_thread, dashboard.stop)
        yield dashboard, mocks


async def run_demo(port: int, seconds: int, open_browser: bool) -> int:
    async with demo_session(port) as (dashboard, mocks):
        print("\n" + "=" * 68)
        print("  多店铺演示已启动（Mock 拼多多 × 2 + 智能客服）")
        print(f"  监控面板: {dashboard.url}")
        print(f"  A 店 Mock: {mocks['shop-a'].base_url}")
        print(f"  B 店 Mock: {mocks['shop-b'].base_url}")
        print("=" * 68)
        if open_browser:
            try:
                webbrowser.open(dashboard.url)
            except Exception:  # noqa: BLE001
                pass

        async def play():
            for shop_id, uid, nickname, text, wait in SCENARIO:
                await asyncio.sleep(wait)
                await mocks[shop_id].push_text(text, uid=uid, nickname=nickname)
                print(f"  [{shop_id}] 买家({nickname}): {text}")
            print("\n  场景已推送完成，等待自动回复…")
            await asyncio.Event().wait()

        try:
            await asyncio.wait_for(play(), timeout=seconds if seconds > 0 else None)
        except asyncio.TimeoutError:
            pass
    print("演示已结束")
    return 0
