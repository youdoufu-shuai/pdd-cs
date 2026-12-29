"""生产平台不参与这些用例。模拟重复投递、慢响应、超时、人工接管和部分送达。"""
from __future__ import annotations

import asyncio
import threading
import urllib.request
from datetime import timedelta
from unittest.mock import Mock

import pytest

from pdd_cs.engine.decision import Decision
from pdd_cs.pdd.api import PDDClient, PDDError, PDDSendRejected
from pdd_cs.pdd.message import CTX_VOICE, ChatEvent
from pdd_cs.utils import now_beijing


def client():
    return PDDClient({}, base_url="http://127.0.0.1:1", user_agent="test",
                     timeout=1, max_retries=4, min_send_interval=0)


@pytest.mark.parametrize("op,args", [
    ("send_text", ("buyer", "你好")),
    ("send_image", ("buyer", "https://example.invalid/image")),
    ("send_goods_card", ("buyer", "1234")),
    ("move_conversation", ("buyer", "1001")),
])
def test_mutations_never_replay_on_timeout(monkeypatch, op, args):
    api = client()
    urlopen = Mock(side_effect=TimeoutError("模拟断线"))
    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(api, "_backoff", Mock())
    with pytest.raises(PDDError):
        getattr(api, op)(*args)
    assert urlopen.call_count == 1


@pytest.mark.parametrize("op", ["send_text", "move_conversation"])
@pytest.mark.parametrize("result", [{"error_code": 10002}, {"errorCode": 1201},
                                    {"success": False}, False])
def test_business_rejection_beats_outer_success(op, result):
    api = client()
    api.request = Mock(return_value={"success": True, "result": result})
    with pytest.raises(PDDError):
        getattr(api, op)("buyer", "1001")


def buyer(uid="buyer", msg_id="one", **kw):
    return ChatEvent(uid=uid, msg_id=msg_id, content="发货时间", **kw)


def reply(*_args):
    return Decision(action="keyword", reply_type="TEXT", log_result="auto_reply", content="请查看订单页。", should_reply=True)


def test_ambiguous_delivery_survives_followup_and_restart(service):
    worker = service.default_worker
    worker.api = Mock()
    worker.api.send_text.side_effect = TimeoutError("网络中断")
    worker.decision.decide = Mock(side_effect=reply)
    asyncio.run(worker.handle_events([buyer(), buyer(), buyer(msg_id="two")]))
    assert worker.api.send_text.call_count == 1
    assert worker.decision.decide.call_count == 1
    assert service.pending()[0]["pending_reason"] == "unconfirmed"
    assert service.store.get_conversation("buyer")["outbound_count"] == 0
    service._build_workers()
    worker = service.default_worker
    worker.api = Mock()
    worker.decision.decide = Mock(side_effect=reply)
    asyncio.run(worker.handle_events([buyer(msg_id="three")]))
    worker.api.send_text.assert_not_called()
    assert service.pending()[0]["inbound_count"] == 3
    asyncio.run(service.manage_conversation("takeover", "buyer", "default"))
    assert service.pending()[0]["pending_reason"] == "unconfirmed"
    assert asyncio.run(service.manage_conversation("finish", "buyer", "default", 3))["ok"]
    asyncio.run(service.manage_conversation("resume", "buyer", "default"))
    asyncio.run(worker.handle_events([buyer(msg_id="four")]))
    worker.api.send_text.assert_called_once()
    assert not service.pending()


@pytest.mark.parametrize("failure, expected", [
    (PDDError("客服不可用"), "transfer_failed"),
    (TimeoutError("超时"), "unconfirmed"),
])
def test_handoff_outcome_is_preserved(service, failure, expected):
    worker = service.default_worker
    worker.api = Mock()
    worker.api.get_assign_cs_list.return_value = [{"cs_uid": "1001", "cs_name": "小春"}]
    worker.api.move_conversation.side_effect = failure
    worker.config.human_hours.enabled = False
    worker.decision.decide = Mock(return_value=Decision(action="transfer", log_result="transfer"))
    asyncio.run(worker.handle_events([buyer()]))
    worker.api.move_conversation.assert_called_once()
    assert service.pending()[0]["pending_reason"] == expected
    assert not service.store.today_stats()["transfers"]
    assert all("转人工失败" not in m["content"] for m in service.store.get_messages("buyer"))


def test_card_sent_but_text_rejected(service):
    worker = service.default_worker
    worker.api = Mock()
    worker.api.send_text.side_effect = PDDSendRejected("拒绝")
    decision = reply()
    decision.content += " https://mobile.yangkeduo.com/goods.html?goods_id=99112"
    worker.decision.decide = Mock(return_value=decision)
    asyncio.run(worker.handle_events([buyer()]))
    worker.api.send_goods_card.assert_called_once()
    worker.api.send_text.assert_called_once()
    msgs = service.store.get_messages("buyer")
    assert [m["direction"] for m in msgs] == ["in", "out"]
    assert "99112" in msgs[-1]["content"] and "查看订单" not in msgs[-1]["content"]
    assert service.pending()[0]["pending_reason"] == "failed"


def test_paused_voice_does_not_call_external_transcription(service):
    worker = service.default_worker
    worker.api = Mock()
    worker.api.cookies = {}
    worker.transcriber = Mock(available=True)
    asyncio.run(service._activate_human_takeover("buyer"))
    asyncio.run(worker.handle_events([buyer(context_type=CTX_VOICE, audio_url="https://example.invalid/v")]))
    worker.transcriber.transcribe.assert_not_called()
    worker.api.send_text.assert_not_called()
    assert service.store.get_messages("buyer")[0]["context_type"] == "voice"


def test_slow_ai_does_not_block_other_customer_or_overrule_takeover(service):
    worker = service.default_worker
    started, release, sent = threading.Event(), threading.Event(), threading.Event()

    def decide(event, ctx):
        if event.uid == "slow":
            started.set()
            release.wait(timeout=5)
        return reply()

    worker.api = Mock()
    worker.api.send_text.side_effect = lambda *_: sent.set()
    worker.decision.decide = decide

    async def scenario():
        try:
            await worker._accept_events([buyer("slow")])
            assert await asyncio.to_thread(started.wait, 2)
            await worker._accept_events([buyer("fast"), buyer("fast")])
            assert await asyncio.to_thread(sent.wait, 2)
            await service.manage_conversation("takeover", "slow", "default")
            await service.manage_conversation("resume", "slow", "default")
        finally:
            release.set()
            await asyncio.gather(*list(worker._background))

    asyncio.run(scenario())
    assert [call.args[0] for call in worker.api.send_text.call_args_list] == ["fast"]
    assert service.store.get_conversation("fast")["inbound_count"] == 1
    assert service.pending()[0]["uid"] == "slow"


def test_context_includes_real_previous_turn_but_not_the_current_question_twice(service):
    worker = service.default_worker
    worker.api = Mock()
    worker.decision.decide = Mock(side_effect=reply)
    asyncio.run(worker.handle_events([buyer(), buyer(msg_id="two")]))
    calls = worker.decision.decide.call_args_list
    assert calls[0].args[1].history == []
    assert [m["role"] for m in calls[1].args[1].history] == ["user", "assistant"]
    assert calls[1].args[1].history[0]["content"] == "发货时间"
    worker.simulate("发货时间", uid="buyer")
    assert worker.decision.decide.call_args.args[1].history == []
    assert worker.api.send_text.call_count == 2

def test_simulation_previews_disclosure_without_sending_or_writing_history(service):
    worker = service.default_worker
    disclosure = worker.guard.config.disclosure
    disclosure.enabled = True
    disclosure.first_message = "本条由智能客服回复。"
    worker.api = Mock()
    worker.decision.decide = Mock(side_effect=reply)
    result = worker.simulate("发货时间")
    assert result["content"] == reply().content
    assert result["preview"].startswith(disclosure.first_message + "\n" + result["content"])
    assert not worker.api.mock_calls
    assert not service.store.get_conversation("simulate-user")

@pytest.mark.parametrize("marker,link", [
    ("【商品卡片 goods_id=789123】", "https://mobile.yangkeduo.com/goods.html?goods_id=789123"),
    ("https://example.invalid/image.jpg", "https://example.invalid/image.jpg"),
])
def test_split_card_echo_never_pauses_auto_reply_and_human_reply_still_works(service, marker, link):
    worker = service.default_worker
    caption = "商品详情如下。\n尺码请看第二张图。"
    service.store.record_outbound(uid="buyer", content=marker + "\n" + caption,
                                  action="keyword", result="auto_reply")
    for text in [link, caption]:
        asyncio.run(worker.handle_events([ChatEvent(uid="buyer", role="SELF", content=text)]))
    assert not worker.sla.is_human_active("buyer")
    assert not worker._is_own_echo("buyer", "https://mobile.yangkeduo.com/goods.html?goods_id=789")
    assert not worker._is_own_echo("buyer", "尺码请看第二张图。")
    asyncio.run(worker.handle_events([ChatEvent(uid="buyer", role="SELF", content="我来处理这个问题。")]))
    assert worker.sla.is_human_active("buyer")
    service.store.record_outbound(uid="old", content=marker + "\n" + caption, action="ai",
                                  result="ai_reply", created_at=now_beijing() - timedelta(hours=1))
    assert not worker._is_own_echo("old", link)
    assert not worker._is_own_echo("old", caption)


def test_human_echo_does_not_implicitly_resolve_unconfirmed_delivery(service):
    worker = service.default_worker
    worker.api = Mock()
    worker.api.send_text.side_effect = TimeoutError("测试断开")
    worker.decision.decide = Mock(side_effect=reply)
    asyncio.run(worker.handle_events([buyer(), ChatEvent(uid="buyer", role="SELF", content="已跟进。")]))
    worker.resume_ai("buyer")
    asyncio.run(worker.handle_events([buyer(msg_id="two")]))
    assert worker.api.send_text.call_count == 1
    assert service.pending()[0]["pending_reason"] == "unconfirmed"
