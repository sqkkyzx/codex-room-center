"""Optional headless UI test. Uses a temporary database and simulated console data."""

import asyncio
import os
import tempfile
from dataclasses import replace
from pathlib import Path

import pgserver
from aiohttp.test_utils import TestServer
from cryptography.fernet import Fernet
from playwright.async_api import async_playwright, expect

from roomcenter.core import STORE, Config, issue
from roomcenter.server import app
from scripts.demo import sample_activity
from scripts.frontend import ensure_frontend
from tests.browser_catalog import configure_assistant, settings


async def interact(browser, server, cfg):
    page = await browser.new_page(viewport={"width": 1440, "height": 1000}, locale="zh-CN")
    page.set_default_timeout(4500)
    errors = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))

    page.on("console", lambda msg: errors.append(msg.text[:140]) if msg.type == "error" else None)
    page.on(
        "request",
        lambda r: (
            errors.append("Unexpected network origin")
            if not r.url.startswith(str(server.make_url("/")))
            else None
        ),
    )

    def link(label):
        return page.get_by_role("link", name=label, exact=True).first

    def btn(label):
        return page.get_by_role("button", name=label, exact=True).first

    async def screenshot(name):
        if os.getenv("UI_CAPTURE"):
            # Wait for the modal's spring transition before capturing the documentation.
            if await page.locator("#modal").is_visible():
                await page.wait_for_function("""() => {
                    const modal = document.querySelector('#modal');
                    return !modal || Math.abs(modal.getBoundingClientRect().width - modal.offsetWidth) < 0.6;
                }""")
            await page.screenshot(
                animations="disabled", path=os.path.join(os.environ["UI_CAPTURE"], name + ".png")
            )

    async def login(secret):
        await page.locator("#login [name=token]").fill(secret)
        await btn("进入工作区").click()
        await expect(page.locator("#main h1")).to_have_text("会话总览")

    async def submit(values, save="保存"):
        for k, v in values.items():
            field = page.locator(f'#modal [name="{k}"]')
            if await field.get_attribute("type") == "hidden":
                await page.locator(f'#modal [data-choice="{k}"] [role="combobox"]').click()
                await page.get_by_role("option", name=v, exact=True).click()
            else:
                await field.fill(v)
        await page.locator("#modal").get_by_role("button", name=save, exact=True).click()

    async def copy_value():
        await page.locator("#onetime").wait_for()
        value = await page.locator("#onetime").input_value()
        await btn("已保存").click()
        await expect(page.locator("#onetime")).to_have_count(0)
        return value

    try:
        await page.goto(str(server.make_url("/")))
        await page.locator("#login").wait_for()
        await screenshot("login")
        await page.emulate_media(color_scheme="dark")
        await expect(page.locator("html")).to_have_attribute("data-theme", "dark")
        await page.emulate_media(color_scheme="light")
        await expect(page.locator("html")).to_have_attribute("data-theme", "light")
        await login(cfg.admin)
        await btn("收起侧栏").click()
        await expect(btn("展开侧栏")).to_be_visible()
        await btn("展开侧栏").click()
        await screenshot("start")
        await configure_assistant(page, btn, link, submit, screenshot)
        await btn("新建租户").click()
        await submit(dict(name="青苔阅读室", model_key="mock-key"))
        tenant = await copy_value()
        await btn("接入机器人").click()
        await submit(dict(name="阅读室小助手", bot_name="小助手", robot_id="synthetic-robot"))
        callback = await copy_value()
        await link("租户管理").click()
        await btn("请求上限").click()
        await submit(dict(request_limit="125"))
        await expect(page.get_by_text("0 / 125", exact=False)).to_be_visible()
        await link("计算节点").click()
        await btn("注册节点").click()
        await submit(dict(name="kiri-east", capacity="8"))
        await copy_value()
        await link("群会话").click()
        await btn("绑定会话").click()
        await screenshot("binding")
        await submit(dict(group_name="活动交流群", remark="阅读室活动", node_id="kiri-east"))
        await btn("查看 活动交流群").click()
        await btn("启用会话").click()
        await submit({}, "启用会话")
        await expect(page.locator("#modal")).not_to_be_visible()
        event = dict(
            groupName="活动交流群",
            groupRemark="阅读室活动",
            receivedName="林同学",
            roomType=1,
            spoken="周三开门吗？<img src=x onerror=alert(1)>",
            atMe=False,
            textType=1,
        )
        response = await page.request.post(
            str(server.make_url("/hooks/" + callback.split("/hooks/")[1])), data=event
        )
        assert response.ok
        await btn("刷新详情").click()
        await expect(page.locator(".bubble").first).to_contain_text("<img")
        await expect(page.locator(".bubble img")).to_have_count(0)
        await btn("追加指令").click()
        await submit(dict(text="仅回答公开活动安排"), "加入收件箱")
        await expect(page.locator(".bubble")).to_have_count(2)
        await btn("执行记录").click()
        await expect(page.get_by_text("尚无执行记录")).to_be_visible()
        await btn("最近消息").click()
        await expect(page.locator(".bubble")).to_have_count(2)
        await screenshot("drawer")
        await btn("暂停会话").click()
        await submit({}, "暂停会话")
        await expect(btn("启用会话")).to_be_visible()
        await btn("关闭").click()
        await link("Agent 模板").click()
        await btn("复制为新模板").click()
        await page.locator("#modal").get_by_role("button", name="Skills", exact=True).click()
        await submit(dict(name="活动助理", skill="仅参考阅读室公告。"))
        await expect(page.get_by_text("活动助理", exact=True)).to_be_visible()
        await settings(page, server.app[STORE], btn, link, submit, screenshot)
        await sample_activity(server.app[STORE])
        await link("会话总览").click()
        await btn("刷新数据").click()
        await expect(page.locator(".roomtable tr")).to_have_count(7)
        await page.mouse.move(1, 1)
        await page.get_by_text("操作已保存").first.wait_for(state="hidden", timeout=6500)
        await screenshot("overview")
        chart = page.get_by_role("slider", name="过去 24 小时消息趋势")
        await chart.focus()
        await chart.press("ArrowLeft")
        await expect(chart).to_have_attribute("aria-valuenow", "22")
        await chart.press("Escape")

        await btn("深色模式").click()
        await expect(page.locator("html")).to_have_attribute("data-theme", "dark")
        await page.mouse.move(1, 1)
        await screenshot("dark")
        await btn("浅色模式").click()
        await page.mouse.move(1, 1)
        await link("群会话").click()
        await expect(page.locator(".roomtable tbody tr")).to_have_count(7)
        search = page.get_by_placeholder("搜索群名、备注或机器人")
        await search.fill("周末阅读")
        await expect(page.locator(".roomtable tbody tr")).to_have_count(1)
        await search.fill("")
        await page.locator(".room-filter [role=combobox]").click()
        await page.get_by_role("option", name="暂停", exact=True).click()
        await expect(page.locator(".roomtable tbody tr")).to_have_count(1)
        await link("操作记录").click()
        await expect(page.get_by_role("cell", name="绑定会话").first).to_be_visible()
        await link("机器人接入").click()
        await expect(btn("重置回调地址")).to_be_visible()
        await link("会话总览").click()
        await page.mouse.move(1, 1)
        await page.set_viewport_size({"width": 390, "height": 844})
        assert await page.evaluate("document.documentElement.scrollWidth===innerWidth")
        await expect(btn("导航菜单")).to_be_visible()
        await expect(link("群会话")).not_to_be_visible()
        await expect(page.locator(".mobile-room").first).to_be_attached()
        tiles = page.locator(".lobe-dashboard-metric-strip__card")
        await expect(tiles).to_have_count(4)
        assert await tiles.evaluate_all("(els)=>new Set(els.map(el=>el.offsetTop)).size===2")
        await expect(page.get_by_text("全局预览", exact=True)).to_be_visible()
        await screenshot("mobile")
        await btn("查看 活动交流群").click()
        await expect(page.locator("#panel")).to_be_visible()
        assert await page.locator("#panel").evaluate(
            "(panel)=>panel.scrollWidth===panel.clientWidth"
        )
        await btn("配置").click()
        await expect(page.locator("#modal")).to_be_visible()
        assert await page.locator("#modal").evaluate("el=>el.scrollWidth<=el.clientWidth")
        await btn("取消").click()
        await expect(page.locator("#modal")).to_have_count(0)
        await btn("关闭").click()
        await page.set_viewport_size({"width": 1440, "height": 1000})
        await expect(link("群会话")).to_be_visible()
        # Exercise the administrative confirmation in a server with no dispatcher or model.
        store = server.app[STORE]
        store.cfg = replace(cfg, live=True)
        await btn("刷新数据").click()
        await expect(page.get_by_text("按群实发", exact=True)).to_be_visible()
        await btn("查看 活动交流群").click()
        await btn("授权实发").click()
        await submit(dict(target="其他群"), "授权实发")
        await expect(page.get_by_text("发送目标不匹配")).to_be_visible()
        await submit(dict(target="阅读室活动"), "授权实发")
        await expect(btn("切回预览")).to_be_visible()
        await btn("切回预览").click()
        await submit({}, "切回预览")
        await expect(btn("授权实发")).to_be_visible()
        await btn("关闭").click()
        store.cfg = cfg
        await link("租户管理").click()
        await btn("新建租户").click()
        await submit(dict(name="另一家阅读室"))
        await copy_value()
        await page.locator("#scope").click()
        await page.get_by_role("option", name="另一家阅读室", exact=True).click()
        await expect(page.locator(".entity")).to_have_count(1)
        await link("群会话").click()
        await expect(page.get_by_text("尚未绑定群会话")).to_be_visible()
        await page.locator("#scope").click()
        await page.get_by_role("option", name="全部租户", exact=True).click()
        await expect(btn("查看 活动交流群")).to_be_visible()
        await page.set_viewport_size({"width": 390, "height": 844})
        await btn("导航菜单").click()
        await btn("退出登录").click()
        await login(tenant)
        await btn("导航菜单").click()
        await expect(link("租户管理")).to_be_visible()
        await expect(link("计算节点")).to_have_count(0)
        await expect(link("系统模型")).to_have_count(0)
        await link("租户管理").click()
        await expect(btn("模型配置")).to_be_visible()
        await expect(btn("请求上限")).to_have_count(0)
        await expect(btn("轮换访问密钥")).to_have_count(0)
        assert "另一家阅读室" not in await page.locator("#main").inner_text()
        strings = await page.evaluate("JSON.stringify([localStorage,sessionStorage])")
        assert tenant not in strings and cfg.admin not in strings and callback not in strings
        await expect(page.locator("#scope")).to_be_disabled()
        assert not errors, errors
        print(
            "Console acceptance passed: Lobe UI, themes, webhook, search, filters, room controls, tenant isolation, mobile, sending gates."
        )
    except Exception:
        await screenshot("failed")
        print("UI errors:", errors)
        raise
    finally:
        await page.close()


async def main(dsn):
    cfg = Config(
        dsn, issue(), Fernet.generate_key().decode(), "https://demo.invalid", dispatcher=False
    )
    async with TestServer(app(cfg)) as server, async_playwright() as p:
        browser = await p.chromium.launch()
        try:
            await interact(browser, server, cfg)
        finally:
            await browser.close()


if __name__ == "__main__":
    ensure_frontend()
    with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
        db = pgserver.get_server(Path(tmp) / "db")
        try:
            asyncio.run(main(db.get_uri()))
        finally:
            db.cleanup()
