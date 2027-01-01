"""Optional headless UI test. Uses a temporary database and simulated console data."""

import asyncio
import os
import tempfile
from pathlib import Path

import pgserver
from aiohttp.test_utils import TestServer
from cryptography.fernet import Fernet
from playwright.async_api import async_playwright, expect

from roomcenter.core import STORE, Config, issue, now, uid
from roomcenter.server import app


async def seed(store):
    # Only synthetic content is used for documentation screenshots.
    stamp = now()
    groups = ["周末阅读小组", "展览志愿者", "新书共读会", "读者服务群", "图书交换区", "周三写作课"]
    activity = [
        4,
        4,
        2,
        1,
        0,
        2,
        1,
        4,
        7,
        10,
        14,
        11,
        16,
        21,
        18,
        13,
        15,
        12,
        16,
        24,
        29,
        22,
        18,
        20,
    ]
    async with store.db.connection() as c:
        tenant = await (await c.execute("SELECT id FROM tenants LIMIT 1")).fetchone()
        room = await (await c.execute("SELECT * FROM rooms LIMIT 1")).fetchone()
        await c.execute("UPDATE nodes SET seen=%s,online_count=3", (stamp,))
        await c.execute(
            "INSERT INTO nodes VALUES(%s,'kiri-west',%s,12,%s,2,'')", (uid(), issue(), stamp)
        )
        for i, name in enumerate([room["group_name"], *groups]):
            rid = room["id"] if not i else uid()
            if i:
                await c.execute(
                    """INSERT INTO rooms(id,tenant_id,channel_id,profile_id,node_id,room_type,group_name,mode,created)
                        VALUES(%s,%s,%s,%s,%s,1,%s,'adaptive',%s)""",
                    (
                        rid,
                        tenant["id"],
                        room["channel_id"],
                        room["profile_id"],
                        room["node_id"],
                        name,
                        stamp - 90000,
                    ),
                )
            await c.execute(
                """UPDATE rooms SET enabled=%s,node_state=%s,agent_seen=%s,last_event=%s WHERE id=%s""",
                (
                    i != 5,
                    "running" if i not in (2, 5) else "stopped",
                    stamp - 5,
                    stamp - 60 * i * i - 5,
                    rid,
                ),
            )
            for hour, count in enumerate(activity):
                for j in range(i, count, 7):
                    ts = stamp - 86400 + 3600 * hour + 70 * j + 300
                    seq = (
                        await (
                            await c.execute(
                                """INSERT INTO messages(room_id,kind,sender,body,mentioned,received)
                          VALUES(%s,'group','阿林','下周的读书会在哪间教室？',%s,%s) RETURNING seq""",
                                (rid, j % 5 == 0, ts),
                            )
                        ).fetchone()
                    )["seq"]
                    if (j + hour) % 5 == 0:
                        run = uid()
                        await c.execute(
                            """INSERT INTO runs VALUES(%s,%s,%s,%s,'completed',%s,%s,438)""",
                            (run, rid, seq, seq, ts, ts + 1),
                        )
                        await c.execute(
                            """INSERT INTO replies(id,room_id,run_id,anchor,body,state,created,changed,generation)
                            VALUES(%s,%s,%s,%s,'下周在一楼阅览室。','preview',%s,%s,1)""",
                            (uid(), rid, run, seq, ts + 1, ts + 1),
                        )
            await c.execute(
                "UPDATE rooms SET cursor_seq=(SELECT max(seq) FROM messages WHERE room_id=%s) WHERE id=%s",
                (rid, rid),
            )


async def interact(browser, server, cfg):
    page = await browser.new_page(viewport={"width": 1440, "height": 1000}, locale="zh-CN")
    page.set_default_timeout(4500)
    errors = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))

    def btn(label):
        return page.get_by_role("button", name=label, exact=True).first

    async def screenshot(name):
        if os.getenv("UI_CAPTURE"):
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
            if await field.evaluate("(el) => el.tagName") == "SELECT":
                await field.select_option(label=v)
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
        await screenshot("login")
        await login(cfg.admin)
        await btn("新建租户").click()
        await submit(dict(name="青苔阅读室", model_key="mock-key"))
        tenant = await copy_value()
        await btn("接入机器人").click()
        await submit(dict(name="阅读室小助手", bot_name="小助手", robot_id="synthetic-robot"))
        callback = await copy_value()
        await btn("租户管理").click()
        await btn("请求上限").click()
        await submit(dict(request_limit="125"))
        await expect(page.get_by_text("0 / 125", exact=False)).to_be_visible()
        await btn("计算节点").click()
        await btn("注册节点").click()
        await submit(dict(name="kiri-east", capacity="8"))
        await copy_value()
        await btn("群会话").click()
        await btn("绑定会话").click()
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
        await btn("暂停会话").click()
        await submit({}, "暂停会话")
        await expect(btn("启用会话")).to_be_visible()
        await btn("关闭").click()
        await btn("Agent 模板").click()
        await btn("复制为新模板").click()
        await submit(dict(name="活动助理", skill="仅参考阅读室公告。"))
        await expect(page.get_by_text("活动助理", exact=True)).to_be_visible()
        await seed(server.app[STORE])
        await btn("会话总览").click()
        await btn("刷新数据").click()
        await expect(page.locator(".roomtable tr")).to_have_count(7)
        await page.mouse.move(1, 1)
        await page.locator("#toast").wait_for(state="hidden", timeout=6000)
        await screenshot("overview")
        await page.set_viewport_size({"width": 390, "height": 844})
        assert await page.evaluate("document.documentElement.scrollWidth===innerWidth")
        await page.locator("#rail").evaluate(
            "(el) => Promise.all(el.getAnimations().map(a => a.finished))"
        )
        assert await page.locator("#rail").evaluate("(el) => el.getBoundingClientRect().right <= 0")
        await screenshot("mobile")
        await btn("查看 活动交流群").click()
        await expect(page.locator("#panel")).to_be_visible()
        assert await page.locator("#panel").evaluate(
            "(panel)=>panel.scrollWidth===panel.clientWidth"
        )
        await btn("关闭").click()
        await btn("导航菜单").click()
        await btn("退出登录").click()
        await login(tenant)
        await expect(btn("计算节点")).to_have_count(0)
        await expect(page.locator("#scope")).to_be_disabled()
        assert not errors, errors
        print(
            "Console acceptance passed: setup, webhook, room controls, templates, mobile, tenant access."
        )
    except Exception:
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
    with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
        db = pgserver.get_server(Path(tmp) / "db")
        try:
            asyncio.run(main(db.get_uri()))
        finally:
            db.cleanup()
