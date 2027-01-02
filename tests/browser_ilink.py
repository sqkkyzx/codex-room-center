"""Real console, Center and temporary PostgreSQL with a local-only iLink transport."""

import asyncio
import json
import os
import tempfile
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pgserver
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from cryptography.fernet import Fernet
from playwright.async_api import async_playwright, expect

from roomcenter import ilink_login, inbox
from roomcenter.core import STORE, Config, issue
from roomcenter.ilink_api import BASE_URL, ILink, Login, QRCode
from roomcenter.server import app
from scripts.frontend import ensure_frontend
from tests.test_assistant import CONFIG, SYSTEM, stream
from tests.test_center import call
from tests.test_ilink import ACCOUNT, begin, finish, ingest, message, reply

# Even if a test screenshot is scanned, the contents cannot start a real binding.
QR = QRCode("fake-scan-handle", "https://example.invalid/scan/example-only")


async def check_ilink(page, api, phases, qr, pins, send):
    store = api.app[STORE]
    admin = store.cfg.admin
    tenant = await call(api, "/api/tenants", admin, name="青苔阅读室", model_key="test-only")
    key = tenant["token"]
    await call(api, "/api/profiles/" + tenant["profile_id"], key, "PATCH", name="阅读助理")
    await call(
        api, "/api/channels", key, name="活动群助理", bot_name="小青", robot_id="fake-worktool"
    )
    node = await call(api, "/api/nodes", admin, name="上海节点")
    name = "我的阅读助手"
    modal = page.locator("#modal")
    panel = page.locator("#panel")
    card = page.locator(".entity").filter(has_text=name)

    def button(label, scope=page):
        return scope.get_by_role("button", name=label, exact=True).first

    def link(label):
        return page.get_by_role("link", name=label, exact=True).first

    async def login(secret):
        await page.locator("#login [name=token]").fill(secret)
        await button("进入工作区").click()
        await link("机器人接入").click()

    async def start():
        await button("接入机器人").click()
        await expect(modal.locator("[name=robot_id]")).to_be_visible()
        await modal.get_by_text("微信 iLink", exact=True).click()
        await expect(modal.locator("[name=robot_id]")).to_have_count(0)

    async def snap(label, area=modal):
        # A resized segmented control and a freshly opened drawer both animate.
        await page.wait_for_function(
            """el => el.scrollWidth <= el.clientWidth + 1 &&
            el.getBoundingClientRect().right <= innerWidth + 1 &&
            Math.abs(el.getBoundingClientRect().width - el.offsetWidth) < 0.7""",
            arg=await area.element_handle(),
            timeout=2500,
        )
        assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
        if os.getenv("UI_CAPTURE"):
            await page.mouse.move(1, 1)
            await page.screenshot(
                path=Path(os.environ["UI_CAPTURE"]) / (label + ".png"), animations="disabled"
            )

    await page.goto(str(api.make_url("/")))
    await login(admin)
    await start()
    await expect(modal).to_contain_text("未启用微信 iLink")
    await expect(button("生成二维码", modal)).to_have_count(0)
    await button("取消", modal).click()
    qr.assert_not_awaited()

    store.cfg = replace(store.cfg, allow_ilink=True, allow_console_models=True)
    await call(api, SYSTEM, admin, **CONFIG)
    async with page.expect_response("**/api/state"):
        await button("刷新数据").click()
    await start()
    await expect(modal).to_contain_text("接收并保存私信")
    await modal.locator("[name=name]").fill(name)
    await modal.locator("[name=bot_name]").fill("林林")
    await modal.locator("[data-choice=node_id] [role=combobox]").click()
    await page.get_by_role("option", name="上海节点", exact=True).click()
    await snap("ilink-setup")
    await page.set_viewport_size({"width": 360, "height": 820})
    await snap("ilink-mobile")
    await button("生成二维码", modal).click()
    image = modal.locator(".ilink-qr svg")
    await expect(image).to_be_visible()
    assert QR.url not in await page.content()
    await snap("ilink-qr")
    phases.put_nowait("expired")
    await expect(modal).to_contain_text("二维码已过期")
    await expect(image).to_have_count(0)
    assert qr.await_count == 1

    await button("重新生成二维码", modal).click()
    await expect(image).to_be_visible()
    phases.put_nowait("scaned")
    await expect(modal).to_contain_text("已扫码")
    await expect(image).to_have_count(0)
    phases.put_nowait("need_verifycode")
    pin = modal.locator("[name=code]")
    await expect(pin).to_be_visible()
    await snap("ilink-code")
    await pin.fill("12x")
    await button("提交验证码", modal).click()
    assert not pins
    await pin.fill("000918")
    await button("提交验证码", modal).click()
    await expect(modal).to_contain_text("数字不匹配")
    await expect(pin).to_have_value("")
    await pin.fill("00441")
    await button("提交验证码", modal).click()
    await expect(modal).to_contain_text("微信私聊已绑定")
    assert pins == ["000918", "00441"]
    state = await call(api, "/api/state", key, "GET")
    room = state["rooms"][0]
    assert room["room_type"] == 2 and room["group_name"] == name and room["node_id"] == node["id"]
    assert not room["enabled"] and not room["live"] and room["mode"] == "adaptive"
    assert len(state["channels"]) == 2 and len(state["rooms"]) == 1
    await button("查看私聊", modal).click()
    await expect(panel).to_contain_text("微信私聊")
    await expect(panel).not_to_contain_text("内部群")
    await button("配置", panel).click()
    await expect(modal).to_contain_text("私聊补充设定")
    note = modal.locator("[name=identity_text]")
    await note.fill("小满，举例")

    async def draft(req):
        data = await req.json()
        assert "一对一私聊" in data["instructions"]
        assert json.loads(data["input"][0]["content"][0]["text"]) == {
            "edit_only": ["room_identity"],
            "draft": {"room_identity": "小满，举例"},
        }
        return stream({"room_identity": "叫我小满，回答时多举例。"})

    gateway = web.Application()
    gateway.router.add_post("/responses", draft)
    async with TestServer(gateway) as local:
        with patch(
            "roomcenter.assistant.endpoint",
            return_value=(api.session, local.make_url("/responses")),
        ):
            await button("AI 优化私聊设定", modal).click()
            await expect(note).to_have_value("叫我小满，回答时多举例。")
    await button("撤销代填", modal).click()
    await expect(note).to_have_value("小满，举例")
    await button("取消", modal).click()
    await call(api, SYSTEM, admin, "DELETE")
    store.cfg = replace(store.cfg, allow_console_models=False)
    await button("启用会话", panel).click()
    await button("启用会话", modal).click()
    await expect(button("暂停会话", panel)).to_be_visible()
    await button("授权实发", panel).click()
    await expect(modal).to_contain_text("30 分钟")
    await modal.locator("[name=target]").fill(name)
    await button("授权实发", modal).click()
    await expect(button("切回预览", panel)).to_be_visible()

    # Dispatch one synthetic reply to the fake transport. No node or model is started.
    b = SimpleNamespace(api=api, store=store, node=node, cid=room["channel_id"], rid=room["id"])
    await ingest(b, message(text="阅读室周六几点开门？"))
    runtime, job = await begin(b)
    await reply(b, runtime, job, text="周六上午十点开门。")
    await finish(b, runtime, job)
    await inbox.dispatch(store)
    send.assert_awaited_once()
    await button("刷新详情").click()
    await expect(panel).to_contain_text("接口已受理")
    await expect(panel).to_contain_text("周六上午十点开门")
    await page.get_by_text("操作已保存").first.wait_for(state="hidden", timeout=6500)
    await snap("ilink-room-mobile", panel)
    await button("关闭").click()
    await page.set_viewport_size({"width": 1440, "height": 980})
    await expect(card).to_contain_text("微信 iLink")
    await expect(card).to_contain_text("在线")
    await expect(button("绑定会话", card)).to_have_count(0)
    await expect(button("重置回调地址", card)).to_have_count(0)
    await snap("ilink-channels", card)
    await button("绑定会话").click()
    await modal.locator("[data-choice=channel_id] [role=combobox]").click()
    await expect(page.get_by_role("option", name=name, exact=True)).to_have_count(0)
    await page.get_by_role("option", name="活动群助理", exact=True).click()
    await button("取消", modal).click()

    await button("断开连接", card).click()
    await button("确认断开", modal).click()
    await expect(card).to_contain_text("已断开")
    await button("重新扫码", card).click()
    await expect(modal).to_contain_text("原微信")
    await button("生成二维码", modal).click()
    await expect(image).to_be_visible()
    await button("取消扫码", modal).click()
    await expect(modal).to_have_count(0)
    await button("重新扫码", card).click()
    await button("生成二维码", modal).click()
    await expect(image).to_be_visible()
    phases.put_nowait("verify_code_blocked")
    await expect(modal).to_contain_text("停止本次验证")
    assert qr.await_count == 4
    await button("重新生成二维码", modal).click()
    await expect(image).to_be_visible()
    phases.put_nowait("another_account")
    await expect(modal).to_contain_text("微信账号与原绑定不符")
    await expect(image).to_have_count(0)
    await button("重新生成二维码", modal).click()
    await expect(image).to_be_visible()
    phases.put_nowait("confirmed")
    await button("完成", modal).click()
    restored = await call(api, "/api/state", key, "GET")
    assert len(restored["rooms"]) == 1
    current = restored["rooms"][0]
    assert current["id"] == b.rid and current["thread_id"]
    assert not current["enabled"] and not current["live"]
    assert ACCOUNT.token not in str(restored) and ACCOUNT.user_id not in str(restored)

    other = await call(api, "/api/tenants", admin, name="个人空间")
    await button("退出登录").click()
    await login(other["token"])
    await expect(card).to_have_count(0)
    await start()
    await expect(modal.locator("[name=node_id]")).to_have_count(0)
    await modal.locator("[name=name]").fill("我的私聊")
    await modal.locator("[name=bot_name]").fill("北辰")
    await button("生成二维码", modal).click()
    await expect(image).to_be_visible()
    phases.put_nowait("another_account")
    await button("完成", modal).click()
    await link("会话管理").click()
    await expect(button("绑定会话")).to_have_count(0)
    await button("查看 我的私聊").click()
    await expect(button("授权实发", panel)).to_have_count(0)
    storage = await page.evaluate("JSON.stringify([localStorage,sessionStorage])")
    assert all(
        s not in storage
        for s in (*pins, QR.url, QR.qrcode, ACCOUNT.token, admin, key, other["token"])
    )
    print(
        "iLink UI passed: local QR, expiry, PIN, DM, simulated acceptance, tenant scope, disconnect and rebind."
    )


async def main(dsn):
    cfg = Config(
        dsn,
        issue(),
        Fernet.generate_key().decode(),
        "https://demo.invalid",
        live=True,
        dispatcher=False,
        allow_ilink=False,
        allow_room_models=False,
        allow_console_models=False,
    )
    phases = asyncio.Queue()
    pins = []
    qr = AsyncMock(return_value=QR)
    send = AsyncMock(return_value=None)

    async def status(self, handle, code=None):
        assert handle == QR.qrcode
        if code is not None:
            pins.append(code)
            return ACCOUNT if code == "00441" else Login("need_verifycode", BASE_URL)
        phase = await phases.get()
        if phase == "confirmed":
            return ACCOUNT
        if phase == "another_account":
            return replace(
                ACCOUNT, user_id="other@im.wechat", bot_id="another@im.bot", token="dummy"
            )
        return Login(phase, BASE_URL)

    errors = []

    def reject_external(*args, **kwargs):
        errors.append("External API call")
        raise AssertionError("External API call")

    with (
        patch.object(ILink, "qr", qr),
        patch.object(ILink, "status", status),
        patch.object(ILink, "send", send),
        patch.object(ILink, "notify", AsyncMock()),
        patch.object(ilink_login, "POLL_DELAY", 0.01),
    ):
        async with TestClient(TestServer(app(cfg))) as api, async_playwright() as p:
            store = api.app[STORE]
            browser = await p.chromium.launch()
            page = await browser.new_page(locale="zh-CN", viewport={"width": 1440, "height": 980})
            page.set_default_timeout(6500)
            page.on("pageerror", lambda exc: errors.append(str(exc)))
            page.on("console", lambda m: errors.append(m.text[:128]) if m.type == "error" else None)

            async def local_only(route):
                if route.request.url.startswith(str(api.make_url("/"))):
                    return await route.continue_()
                errors.append("External browser request")
                return await route.abort()

            await page.route("**/*", local_only)
            try:
                with (
                    patch.object(store.client, "_request", reject_external),
                    patch.object(store.public_client, "_request", reject_external),
                ):
                    await check_ilink(page, api, phases, qr, pins, send)
                assert not errors, errors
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
