"""用临时双店铺做本机浏览器验收。可选 Playwright，不接入真实店铺或外部 AI。"""
from __future__ import annotations

import argparse
import asyncio
import csv
import secrets
import shutil
import sys
import tempfile
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pdd_cs.config import TEMPLATE_CONFIG_DIR, Config  # noqa: E402
from pdd_cs.demo.session import SCENARIO, demo_session  # noqa: E402
from pdd_cs.engine.service import PDDAutoReplyService  # noqa: E402
from pdd_cs.server import DashboardServer  # noqa: E402


async def check_first_run(browser, screenshots: Path | None) -> None:
    """只启动本地面板，不启动真实平台连接、AI 或通知任务。"""
    from playwright.async_api import expect

    with tempfile.TemporaryDirectory(prefix="pdd-cs-first-run-") as name:
        root = Path(name)
        shutil.copytree(TEMPLATE_CONFIG_DIR, root / "config")
        source = root / "config" / "config.yaml"
        shutil.copyfile(root / "config" / "config.example.yaml", source)
        config = Config(yaml.safe_load(source.read_text(encoding="utf-8")), root=root, source=source)
        config.server.host, config.server.port, config.server.auth_token = "127.0.0.1", 0, ""
        config.llm.enabled = False
        service = PDDAutoReplyService(config)
        desk = DashboardServer(config, service)
        errors = []
        page = await browser.new_page(locale="zh-CN", reduced_motion="reduce")
        page.set_default_timeout(7000)
        page.on("pageerror", lambda error: errors.append(str(error)))

        async def local_only(route):
            if route.request.url.startswith(desk.url):
                await route.continue_()
            else:
                errors.append("初次访问时出现外部页面请求")
                await route.abort()

        try:
            desk.start()
            await page.route("**/*", local_only)
            await page.goto(desk.url)
            await expect(page.locator("#guide-card")).to_be_visible()
            if screenshots:
                await page.screenshot(path=screenshots / "first-run.png")
            await page.click("#guide-style-btn")
            await expect(page.locator("#kw-save-btn")).to_be_enabled()
            original = service.default_worker
            await page.click("#kw-next")
            await expect(page.locator(".rule-number").first).to_have_text("#006")
            await page.fill("#kw-search", "thanks")
            await expect(page.locator(".rule-row")).to_have_count(1)
            await expect(page.locator('[data-k="match"]')).to_have_value("exact")
            await expect(page.locator('[data-k="priority"]')).to_have_value("60")
            await page.fill('[data-k="reply"]', "谢谢您的支持。")
            await page.click(".rule-del")
            await expect(page.locator(".rule-row")).to_have_count(0)
            await page.click("#kw-undo-btn")
            await page.fill("#kw-search", "thanks")
            await expect(page.locator('[data-k="reply"]')).to_have_value("谢谢您的支持。")
            await page.click('#tabs [data-view="testing"]')
            await page.click('#tabs [data-view="content"]')
            await expect(page.locator('[data-k="reply"]')).to_have_value("谢谢您的支持。")
            await page.click("#kw-save-btn")
            await expect(page.locator("#kw-state")).to_contain_text("已保存")
            saved = yaml.safe_load(config.rules.keyword_file.read_text(encoding="utf-8"))
            thanks = next(rule for rule in saved if rule["id"] == "thanks")
            assert thanks["priority"] == 60 and thanks["match"] == "exact" and thanks["reply"] == "谢谢您的支持。"
            assert service.default_worker is original
            assert service.rules.match_keyword("谢谢").reply == "谢谢您的支持。"
            assert service.rules.match_keyword("很谢谢你") != service.rules.match_keyword("谢谢")
            await page.click("#kw-add-btn")
            await page.locator('.rule-row').last.locator('[data-k="keywords"]').fill("试运行")
            await page.locator('.rule-row').last.locator('[data-k="reply"]').fill("模拟新回复")
            config.rules.keyword_file.write_text("# 另一位编辑者的改动\n", encoding="utf-8")
            async with page.expect_response(lambda r: "/api/rules/keywords" in r.url and r.status == 409):
                await page.click("#kw-save-btn")
            await expect(page.locator("#kw-state")).to_contain_text("原文件已被修改")
            assert config.rules.keyword_file.read_text(encoding="utf-8").startswith("# 另一位编辑者")
            print("✓ 话术翻页、精确匹配、跨页编辑、撤销、即时生效、并发修改保护")
            await page.click('#tabs [data-view="overview"]')
            await page.click("#guide-tips-btn")
            await page.click('[data-sim-text="我要退货"]')
            await expect(page.locator("#sim-output")).to_contain_text("模拟转接")
            await page.click('#tabs [data-view="overview"]')
            await page.set_viewport_size({"width": 360, "height": 800})
            assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            await page.click("#copy-login-btn")
            await expect(page.locator("#view-shops")).to_be_visible()
            for _ in range(2):
                await page.click('#shop-cards [data-act="cookie"]')
                await expect(page.locator("#login-cookie-text")).to_have_value("")
                await page.fill("#login-cookie-text", "未提交的模拟输入")
                await page.click("#login-close")
                await expect(page.locator("#login-modal")).to_be_hidden()
            assert not errors, errors
            print("✓ 首次接待引导、话术设置、模拟转接、窄屏登录弹窗及输入清理")
        finally:
            await page.close()
            await asyncio.to_thread(desk.stop)
            service.store.close()


async def check(engine: str, channel: str | None, screenshots: Path | None) -> None:
    from playwright.async_api import async_playwright, expect

    if screenshots:
        screenshots.mkdir(parents=True, exist_ok=True)
    token = secrets.token_urlsafe(32)
    errors = []
    async with demo_session(token=token) as (dashboard, mocks), async_playwright() as playwright:
        browser = await getattr(playwright, engine).launch(channel=channel)
        page = await browser.new_page(locale="zh-CN", timezone_id="Asia/Shanghai", reduced_motion="reduce")
        page.set_default_timeout(8000)
        page.on("pageerror", lambda error: errors.append(str(error)))

        async def local_only(route):
            if route.request.url.startswith((dashboard.url, "blob:")):
                await route.continue_()
            else:
                errors.append("出现外部页面请求")
                await route.abort()

        async def capture(name, width=1440, height=1030):
            await page.set_viewport_size({"width": width, "height": height})
            await page.evaluate("() => new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)))")
            assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth"), name
            if screenshots:
                await page.screenshot(path=screenshots / (name + ".png"), animations="disabled")

        async def view(name):
            if await page.locator("#show-menu").is_visible():
                await page.click("#show-menu")
            await page.click(f'#tabs [data-view="{name}"]')
            await expect(page.locator(f"#view-{name}")).to_be_visible()
            await expect(page.locator("#refresh-now")).not_to_have_attribute("aria-busy", "true")
            await expect(page.locator("#load-error")).to_be_hidden()

        await page.route("**/*", local_only)
        await page.goto(dashboard.url)
        await expect(page.locator("#login-form")).to_be_visible()
        await capture("login", 1240, 780)
        await capture("login-mobile", 375, 760)
        await page.click("#submit")
        await expect(page.locator("#error")).to_be_visible()
        await page.click("#reveal")
        await expect(page.locator("#token")).to_have_attribute("type", "text")
        await page.click("#reveal")
        await page.fill("#token", token)
        await page.click("#submit")
        await expect(page.locator(".case-button").first).to_be_visible()
        assert token not in page.url
        print("✓ 登录页、表单、令牌登录")

        for shop, uid, nickname, text, _ in SCENARIO:
            await mocks[shop].push_text(text, uid=uid, nickname=nickname)
        for _ in range(100):
            # Mock 接收请求和工作单元拿到回执是两个时刻。面板要等后者完成。
            settled = all(not w._in_progress for w in dashboard.service.workers.values())
            if settled and sum(len(m.state.transfers) for m in mocks.values()) >= 3 and all(
                any(item["uid"] == uid for item in mocks[shop].state.sent)
                for shop, uid, *_ in SCENARIO
            ):
                break
            await asyncio.sleep(.1)
        else:
            raise AssertionError("模拟店铺未完成预期的回复和转接")
        sent = [len(m.state.sent) for m in mocks.values()]
        assert dashboard.service.pending_page()["counts"]["all"] > 8
        async with page.expect_response(lambda r: "/api/desk?" in r.url and "days=" in r.url) as ready:
            await page.click("#refresh-now")
        response = await ready.value
        assert response.ok and (await response.json())["page"]["has_more"]
        await expect(page.locator("#page-next")).to_be_enabled()
        await expect(page.locator("#trend-plot svg")).to_be_visible()
        await capture("dashboard")
        await capture("desk-mobile", 390, 844)
        await capture("desk-small", 320, 740)
        await capture("desk-tablet", 820, 1000)
        await page.click("#page-next")
        await expect(page.locator("#page-number")).to_have_text("2")
        await page.click("#page-prev")
        await expect(page.locator("#page-number")).to_have_text("1")
        await page.select_option("#shop-select", "shop-a")
        await expect(page.locator("#shops .shop-row")).to_have_count(1)
        assert set(await page.locator(".customer small").all_inner_texts()) == {"雾屿女装"}
        await page.select_option("#shop-select", "all")
        await expect(page.locator("#shops .shop-row")).to_have_count(2)
        await page.click("#open-search")
        await page.fill("#conv-search", "DEMO-2876")
        await page.press("#conv-search", "Enter")
        await expect(page.locator(".case-button")).to_have_count(1)
        await expect(page.locator(".customer strong")).to_have_text("南风")
        await page.click("#mode-pending")
        await page.click('[data-kind="failed"]')
        await expect(page.locator(".case-button")).to_have_count(1)
        await page.click(".case-button")
        await expect(page.locator(".bubble")).to_have_count(5)
        await capture("conversation", 390, 844)
        await page.click("#takeover-btn")
        await expect(page.locator("#resume-ai-btn")).to_be_enabled()
        await expect(page.locator("#case-context")).to_contain_text("人工接管")
        await page.click("#resume-ai-btn")
        await expect(page.locator("#takeover-btn")).to_be_enabled()
        await page.click("#finish-btn")
        await expect(page.locator("#detail-card")).to_be_hidden()
        await expect(page.locator("#case-list .no-cases")).to_be_visible()
        await page.click('[data-kind="all"]')
        print("✓ 宽窄屏、翻页、切店、订单搜索、接管、恢复、结束本轮")

        await page.set_viewport_size({"width": 1440, "height": 1030})
        for days in [14, 30, 7]:
            await page.select_option("#trend-range", str(days))
            await expect(page.locator("#trend-plot circle")).to_have_count(days * 2)
            await page.focus("#trend-plot")
            await page.press("#trend-plot", "ArrowLeft")
            await expect(page.locator(".chart-popup")).to_be_visible()
            await page.press("#trend-plot", "Escape")
            async with page.expect_download() as event:
                await page.click("#export-stats")
            download = await event.value
            rows = list(csv.reader((await download.path()).read_text(encoding="utf-8-sig").splitlines()))
            assert len(rows) == days+1
            assert all(len(row) == 7 and all(v.isnumeric() for v in row[1:]) for row in rows[1:])
        print("✓ 趋势范围、键盘查数、导出汇总 CSV")

        await view("insights")
        await expect(page.locator("#hourly .bar")).to_have_count(24)
        await capture("insights")
        await page.click("#qc button.tr >> nth=0")
        await expect(page.locator(".bubble").first).to_be_visible()
        await page.click("#close-case")
        await view("testing")
        await page.click(".sim-chip >> nth=0")
        await expect(page.locator(".sim-content")).to_be_visible()
        await capture("decision-test-optimized")
        for name in ("shops", "settings", "content"):
            await view(name)
            await expect(page.locator("#demo-notice")).to_be_visible()
            await capture("admin-" + name)
        await capture("content-mobile", 360, 800)
        await expect(page.locator("#kw-save-btn")).to_be_disabled()
        await page.click('[data-content="knowledge"]')
        await expect(page.locator(".file-item").first).to_be_visible()
        await capture("knowledge-mobile", 320, 740)
        await page.click('[data-content="style"]')
        await expect(page.locator(".style-tile")).to_have_count(5)
        await capture("style-mobile", 390, 800)
        await capture("admin-style")
        assert await page.locator(".style-tile").evaluate_all(
            "(tiles) => tiles.every(e=>e.scrollWidth<=e.clientWidth+1)")
        await view("insights")
        await capture("insights-mobile", 390, 840)
        await view("overview")
        await page.click("#logout-btn")
        await expect(page.locator("#login-form")).to_be_visible()
        assert sent == [len(m.state.sent) for m in mocks.values()], "操作工作台时多发了消息"
        assert not errors, errors
        print("✓ 运营洞察、质检、决策预览、管理页、退出登录，操作期间没有新增外发消息")
        await check_first_run(browser, screenshots)
        await browser.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--engine", choices=["chromium", "webkit", "firefox"], default="chromium")
    parser.add_argument("--channel", help="例如 chrome。省略时使用 Playwright 已安装的浏览器")
    parser.add_argument("--screenshots", type=Path, help="另存模拟页面截图的目录")
    opts = parser.parse_args()
    asyncio.run(check(opts.engine, opts.channel, opts.screenshots))
