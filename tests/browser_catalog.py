"""Exercise the same Lobe UI forms an operator uses. All credentials are synthetic."""

import asyncio
import base64
import json
from unittest.mock import patch

from aiohttp import web
from aiohttp.test_utils import TestServer
from playwright.async_api import expect

from tests.test_assistant import stream
from tests.test_catalog import DOC, GUIDE, archive


async def configure_assistant(page, btn, link, submit, screenshot):
    # Platform setup is independent of creating a tenant or supplying a group key.
    modal = page.locator("#modal")
    await link("系统模型").click()
    await btn("配置系统模型").click()
    await submit(dict(api_key="synthetic-assistant-only", model="gpt-5.4-mini", request_limit="50"))
    await expect(modal).to_have_count(0)
    await expect(page.locator(".system-grid")).to_contain_text("平台代填")
    await page.get_by_text("操作已保存").first.wait_for(state="hidden", timeout=7000)
    await page.mouse.move(1, 1)
    await screenshot("system-model")
    await btn("编辑系统模型").click()
    await expect(modal.locator('[name="api_key"]')).to_have_value("")
    await screenshot("system-model-editor")
    await modal.get_by_role("button", name="取消", exact=True).click()
    await link("会话总览").click()


async def settings(page, store, btn, link, submit, screenshot):
    modal = page.locator("#modal")

    def field(name):
        return modal.locator(f'[name="{name}"]')

    def action(name):
        return modal.get_by_role("button", name=name, exact=True)

    async def choice(name, label):
        await modal.locator(f'[data-choice="{name}"] [role=combobox]').click()
        await page.get_by_role("option", name=label, exact=True).click()

    async def check_mobile(label):
        await page.set_viewport_size({"width": 360, "height": 820})
        await expect(modal).to_be_visible()
        assert await modal.evaluate("el=>el.scrollWidth<=el.clientWidth+1"), label
        assert await page.evaluate("document.documentElement.scrollWidth<=innerWidth+1"), label
        await screenshot(label)
        await page.set_viewport_size({"width": 1440, "height": 1000})

    await link("模型服务").click()
    await btn("添加服务").click()
    await field("name").fill("阅读室网关")
    await field("base_url").fill("https://gateway.example.org/v1")
    await field("api_key").fill("synthetic-demo-key")
    lookups = []

    async def models(req):
        assert req.headers["Authorization"] == "Bearer synthetic-demo-key"
        lookups.append(True)
        return web.json_response({"data": [{"id": "gpt-5.4-mini"}, {"id": "gpt-5.4"}]})

    gateway = web.Application()
    gateway.router.add_get("/v1/models", models)
    async with TestServer(gateway) as server:
        with patch(
            "roomcenter.providers.endpoint",
            return_value=(store.client, server.make_url("/v1/models")),
        ):
            await action("获取模型").click()
            await (
                modal.locator(".choice").filter(has_text="可用模型").get_by_role("combobox").click()
            )
            await page.get_by_role("option", name="gpt-5.4-mini", exact=True).click()
    assert lookups == [True]
    await expect(field("model")).to_have_value("gpt-5.4-mini")
    await choice("effort", "低")
    await action("Fast").click()
    await expect(field("speed")).to_have_value("fast")
    await submit({})
    await expect(modal).to_have_count(0)
    await btn("设为默认").click()
    await submit({}, "确认切换")
    await expect(modal).to_have_count(0)
    await expect(page.locator(".current-provider")).to_contain_text("阅读室网关")
    await expect(page.locator(".current-provider")).to_contain_text("Fast")
    await page.get_by_text("操作已保存").first.wait_for(state="hidden", timeout=7000)
    await page.mouse.move(1, 1)
    await screenshot("providers")
    await page.locator(".current-provider").get_by_role("button", name="编辑", exact=True).click()
    await expect(field("api_key")).to_have_value("")
    await expect(field("speed")).to_have_value("fast")
    await screenshot("provider-editor")
    await check_mobile("provider-mobile")
    await action("标准").click()
    await expect(field("speed")).to_have_value("default")
    await action("取消").click()
    await link("Skill 库").click()
    await btn("安装 Skill").click()
    await modal.locator("input[type=file]").set_input_files(
        dict(
            name="lens-club.zip",
            mimeType="application/zip",
            buffer=base64.b64decode(
                archive({"lens-club/SKILL.md": DOC, "lens-club/references/notes.md": GUIDE})
            ),
        )
    )
    await expect(modal.get_by_text("lens-club.zip")).to_be_visible()
    await action("检查内容").click()
    await modal.locator("summary").click()
    await expect(modal).to_contain_text(GUIDE)
    await page.mouse.move(1, 1)
    await screenshot("skill")
    await check_mobile("skill-mobile")
    await action("确认安装").click()
    await expect(modal).to_have_count(0)
    await btn("查看").click()
    await expect(modal).to_contain_text("先问用的什么胶卷")
    await action("知道了").click()
    await btn("安装 Skill").click()
    await action("填入示例").click()
    await action("检查内容").click()
    await action("确认安装").click()
    await expect(modal).to_have_count(0)
    await (
        page.locator(".entity")
        .filter(has_text="photo-club")
        .get_by_role("button", name="卸载")
        .click()
    )
    await submit({}, "确认卸载")
    await expect(page.locator(".entity")).to_have_count(1)

    await link("Agent 模板").click()
    await btn("编辑模板").click()
    original = await field("identity_text").input_value()
    keywords = "阿禾，摄影，毒舌，话少"
    proposed = dict(
        identity_text="你是 AI 群友阿禾，喜欢拍街景，话少，嘴有点毒。点评照片时常用一句短评，偶尔拿自己的废片开玩笑。",
        instructions="几个人同时说话时，挑感兴趣的摄影话题接一句。有人认真请教就好好答，调侃照片不调侃人。别人正聊得起劲，安静看着就好。",
        room_identity="在这个群叫小满。",
    )
    release = asyncio.Event()
    started = asyncio.Event()
    calls = []

    async def draft(req):
        assert req.headers["Authorization"] == "Bearer synthetic-assistant-only"
        data = await req.json()
        assert data["model"] == "gpt-5.4-mini"
        content = json.loads(data["input"][0]["content"][0]["text"])
        calls.append(content["edit_only"])
        if calls[-1] == ["room_identity"]:
            assert content["draft"] == {"room_identity": "小满"}
        elif calls[-1] == ["identity_text"]:
            started.set()
            await asyncio.wait_for(release.wait(), 10)
        else:
            assert content["draft"] == {"identity_text": keywords, "instructions": ""}
        return stream({key: proposed[key] for key in content["edit_only"]})

    def fake_fill():
        gateway = web.Application()
        gateway.router.add_post("/responses", draft)
        return TestServer(gateway)

    await page.get_by_text("操作已保存").first.wait_for(state="hidden", timeout=7000)
    await field("identity_text").fill(keywords)
    await field("instructions").fill("")
    async with fake_fill() as server:
        with patch(
            "roomcenter.assistant.endpoint",
            return_value=(store.client, server.make_url("/responses")),
        ):
            await page.mouse.move(1, 1)
            await screenshot("ai-keywords")
            await action("AI 代填").click()
            for key in ("identity_text", "instructions"):
                await expect(field(key)).to_have_value(proposed[key])
            await page.mouse.move(1, 1)
            await screenshot("ai-filled")
            await check_mobile("ai-filled-mobile")
            await action("撤销代填").click()
            await expect(field("identity_text")).to_have_value(keywords)
            await expect(field("instructions")).to_have_value("")
            await action("只优化行为").click()
            await expect(field("instructions")).to_have_value(proposed["instructions"])
            await expect(field("identity_text")).to_have_value(keywords)
            await action("只优化身份").click()
            await expect(action("停止代填")).to_be_visible()
            await field("identity_text").fill("我刚刚修改了关键词")
            release.set()
            await expect(modal).to_contain_text("已保留最新输入")
            await expect(field("identity_text")).to_have_value("我刚刚修改了关键词")
            # A cancelled request can still reach the upstream. It must never replace edits.
            started.clear()
            release.clear()
            await action("只优化身份").click()
            await asyncio.wait_for(started.wait(), 5)
            await expect(action("保存")).to_be_disabled()
            await action("停止代填").click()
            release.set()
            await expect(action("保存")).to_be_enabled()
            await expect(field("identity_text")).to_have_value("我刚刚修改了关键词")
            await field("identity_text").fill("  ")
            await field("instructions").fill("")
            await action("AI 代填").click()
            await expect(modal).to_contain_text("请先写几个关键词")
    await action("取消").click()
    await btn("编辑模板").click()
    await expect(field("identity_text")).to_have_value(original)
    await action("爱接梗").click()
    await expect(field("identity_text")).to_have_value(
        "你是随和的 AI 群友阿禾。对摄影、电影和日常趣事感兴趣，喜欢轻松的双关和短句。"
    )
    await page.mouse.move(1, 1)
    await page.get_by_text("操作已保存").first.wait_for(state="hidden", timeout=7000)
    await screenshot("persona")
    await check_mobile("persona-mobile")
    await action("模型与速度").click()
    await choice("provider_id", "OpenAI")
    await choice("speed", "标准")
    await choice("effort", "中")
    await field("model").fill("gpt-5.4")
    await screenshot("profile-model")
    await action("Skills").click()
    await modal.get_by_text("lens-club", exact=True).click()
    await expect(modal.get_by_text("已安装的 Skill · 已选 1 / 8")).to_be_visible()
    await screenshot("profile-skills")
    await submit({})
    await expect(modal).to_have_count(0)
    card = page.locator(".entity").filter(has_text="群聊助手")
    await expect(card).to_contain_text("lens-club")
    await expect(card).to_contain_text("OpenAI")
    await expect(card).to_contain_text("标准 · 中")
    await expect(card).to_contain_text("群友阿禾")
    await expect(page.locator(".entity").filter(has_text="活动助理")).to_contain_text("阅读室网关")
    await link("群会话").click()
    await btn("查看 活动交流群").click()
    await btn("配置").click()
    await modal.get_by_text("记住本群成员的称呼和兴趣", exact=True).click()
    await field("identity_text").fill("小满")
    async with fake_fill() as server:
        with patch(
            "roomcenter.assistant.endpoint",
            return_value=(store.client, server.make_url("/responses")),
        ):
            await action("AI 优化本群设定").click()
            await expect(field("identity_text")).to_have_value(proposed["room_identity"])
    await submit({})
    assert calls == [
        ["identity_text", "instructions"],
        ["instructions"],
        ["identity_text"],
        ["identity_text"],
        ["room_identity"],
    ]
    assert "synthetic-assistant-only" not in await page.evaluate(
        "JSON.stringify([localStorage,sessionStorage,document.body.innerText])"
    )
    print(
        "AI fill passed: platform model, keyword drafts, undo, selective polish, stop, concurrent edit and per-room save."
    )
    await expect(modal).to_have_count(0)
    await expect(page.locator("#panel")).to_contain_text("在这个群叫小满。")
    await btn("偏好").click()
    await expect(page.get_by_text("暂无偏好")).to_be_visible()
    await btn("关闭").click()
    assert "synthetic-demo-key" not in await page.evaluate(
        "JSON.stringify([localStorage,sessionStorage,document.body.innerText])"
    )
    print(
        "Catalog passed: model listing and manual selection, Fast, templates, room identity, ZIP references and mobile forms."
    )
