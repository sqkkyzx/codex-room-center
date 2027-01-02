"""System model and writing assistant contracts. No real generation or secret is required."""

import asyncio
import json
from dataclasses import replace

from aiohttp import web
from aiohttp.test_utils import TestServer

from roomcenter.core import STORE, one
from roomcenter.endpoints import DEFAULT_BASE, endpoint
from scripts.preview import preview_config
from tests.test_center import call, setup

CONFIG = dict(
    name="系统代填", model="draft-model", api_key="only-for-drafts", speed="fast", effort="low"
)
FORM = dict(target="both", identity_text="摄影，毒舌，少说话", instructions="")
DRAFT = dict(
    identity_text="你是喜欢摄影的 AI 群友，寡言，偶尔调侃两句。",
    instructions="遇见想聊的摄影话题再接一句，不用每个梗都接。",
)
API = "/api/assistant/fill"
SYSTEM = "/api/system-model"


def completion(fields):
    return {
        "status": "completed",
        "output": [
            {
                "type": "message",
                "role": "assistant",
                "content": [
                    {"type": "output_text", "text": json.dumps(fields, ensure_ascii=False)}
                ],
            }
        ],
    }


def stream(fields):
    response = completion(fields)
    return web.Response(
        text="event: response.completed\ndata: "
        + json.dumps({"type": "response.completed", "response": response})
        + "\n\n",
        content_type="text/event-stream",
    )


async def test_system_model_permissions_draft_only_and_quota(client):
    f = await setup(client, live=True)
    store = client.app[STORE]
    captured = []

    async def fill(req):
        assert req.headers["Authorization"] == "Bearer only-for-drafts"
        data = await req.json()
        captured.append(data)
        assert "tenant" not in json.dumps(data)
        return stream(DRAFT)

    async def models(req):
        assert req.headers["Authorization"] == "Bearer only-for-drafts"
        return web.json_response({"data": [{"id": "draft-model"}]})

    gateway = web.Application()
    gateway.router.add_post("/sys/v1/responses", fill)
    gateway.router.add_get("/sys/v1/models", models)
    before = await call(client, "/api/state", f.admin, "GET")
    await call(client, API, f.admin, expected=403, **FORM)
    async with TestServer(gateway) as upstream:
        base = str(upstream.make_url("/sys/v1"))
        store.cfg = replace(store.cfg, model_base_urls=(base,))
        cfg = dict(**CONFIG, base_url=base, request_limit=2)
        for url, method in [(SYSTEM, "POST"), (SYSTEM + "/models", "POST"), (SYSTEM, "DELETE")]:
            await call(client, url, f.tenant_key, method, expected=403, **cfg)
        await call(client, SYSTEM, f.admin, **cfg)
        assert (await call(client, SYSTEM + "/models", f.admin, base_url=base))["models"] == [
            "draft-model"
        ]
        await call(
            client, SYSTEM + "/models", f.admin, base_url="https://new.example.com/v1", expected=400
        )
        await call(client, API, f.tenant_key, expected=403, **FORM)
        await call(client, API, f.admin, expected=400, **(FORM | dict(api_key="invalid")))
        await call(client, API, f.admin, expected=400, **(FORM | dict(identity_text=" ")))
        assert not captured
        result = await call(client, API, f.admin, **FORM)
        assert result == {"draft": DRAFT}
        text = captured[0]["input"][0]["content"][0]["text"]
        assert json.loads(text)["draft"] == {
            "identity_text": FORM["identity_text"],
            "instructions": "",
        }
        assert (
            captured[0]["model"] == "draft-model"
            and not captured[0]["store"]
            and captured[0]["stream"]
        )
        assert captured[0]["service_tier"] == "fast" and captured[0]["reasoning"]["effort"] == "low"
        assert "tools" not in captured[0] and "test-only-key" not in str(captured)
        assert "only-for-drafts" not in str(captured)
        assert captured[0]["text"]["format"]["schema"]["required"] == [
            "identity_text",
            "instructions",
        ]
        state = await call(client, "/api/state", f.admin, "GET")
        assert state["draft_enabled"] and state["system_model"]["requests"] == 1
        assert state["profiles"] == before["profiles"] and state["rooms"] == before["rooms"]
        assert state["providers"] == before["providers"] and state["tenants"] == before["tenants"]
        assert FORM["identity_text"] not in str(state) and CONFIG["api_key"] not in str(state)
        async with store.db.connection() as c:
            secret = (await one(c, "SELECT secret FROM system_model"))["secret"]
            assert store.unseal(secret) == CONFIG["api_key"] and secret not in str(state)
        await call(client, SYSTEM, f.admin, **(cfg | dict(api_key="", tenant_access=True)))
        tenant = await call(client, "/api/state", f.tenant_key, "GET")
        assert tenant["draft_enabled"] and not tenant["system_model"] and base not in str(tenant)

        async def run():
            async with client.post(
                API, headers={"Authorization": "Bearer " + f.tenant_key}, json=FORM
            ) as resp:
                await resp.read()
                return resp.status

        assert sorted(await asyncio.gather(run(), run())) == [200, 429]
        assert len(captured) == 2
        await call(client, SYSTEM, f.admin, **(cfg | dict(api_key="", enabled=False)))
        await call(client, API, f.admin, expected=403, **FORM)
        await call(client, SYSTEM, f.admin, "DELETE")
        assert not (await call(client, "/api/state", f.admin, "GET"))["system_model"]


async def test_private_draft_uses_only_the_requested_field_and_private_prompt(client):
    f = await setup(client)
    store = client.app[STORE]
    calls = []
    draft = {"room_identity": "叫我小北，回答简短。"}

    async def upstream(req):
        calls.append(await req.json())
        return stream(draft)

    gateway = web.Application()
    gateway.router.add_post("/responses", upstream)
    async with TestServer(gateway) as server:
        store.cfg = replace(store.cfg, responses=str(server.make_url("/responses")))
        await call(client, SYSTEM, f.admin, tenant_access=True, **CONFIG)
        form = {"target": "direct_identity", "room_identity": "小北，简短"}
        for extra in ("identity_text", "instructions", "room_id", "messages", "prompt"):
            await call(client, API, f.tenant_key, expected=400, **form, **{extra: "不外发"})
        assert not calls
        assert await call(client, API, f.tenant_key, **form) == {"draft": draft}
        await call(client, API, f.tenant_key, **(form | {"target": "room_identity"}))
    private, group = calls
    assert "一对一私聊" in private["instructions"] and "群聊" not in private["instructions"]
    assert "群聊" in group["instructions"]
    assert private["input"] == group["input"]
    assert json.loads(private["input"][0]["content"][0]["text"]) == {
        "edit_only": ["room_identity"],
        "draft": {"room_identity": form["room_identity"]},
    }
    assert private["text"]["format"]["schema"]["required"] == ["room_identity"]
    assert private["store"] is False


async def test_partial_edits_and_invalid_outputs(client):
    f = await setup(client)
    store = client.app[STORE]
    calls = []

    async def upstream(req):
        data = await req.json()
        calls.append(data)
        i = len(calls)
        if i == 1:
            return web.json_response(completion({"identity_text": "爱看老电影。"}))
        if i == 2:
            payload = json.dumps({"instructions": "先看别人有没有接话。"})
            return web.Response(
                text="".join(
                    "data: " + json.dumps(event) + "\n\n"
                    for event in (
                        {"type": "response.output_text.delta", "delta": payload[:8]},
                        {"type": "response.output_text.delta", "delta": payload[8:]},
                        {
                            "type": "response.completed",
                            "response": {"status": "completed", "output": []},
                        },
                    )
                ),
                content_type="text/event-stream",
            )
        if i == 3:
            return stream({"room_identity": "本群叫小北。"})
        if i == 4:
            return stream({"identity_text": "超范围", "instructions": "额外"})
        if i == 5:
            return stream({"identity_text": CONFIG["api_key"]})
        if i == 6:
            return web.Response(
                text='data: {"type":"response.failed"}\n\n', content_type="text/event-stream"
            )
        if i == 7:
            return web.Response(status=401, text=CONFIG["api_key"])
        if i == 8:
            return web.Response(status=302, headers={"Location": "/moved"})
        return web.json_response({"status": "incomplete"})

    app = web.Application()
    app.router.add_route("*", "/{path:.*}", upstream)
    async with TestServer(app) as server:
        store.cfg = replace(store.cfg, responses=str(server.make_url("/responses")))
        await call(client, SYSTEM, f.admin, **CONFIG)
        for key in ["identity_text", "instructions", "room_identity"]:
            inputs = (
                {"room_identity": "叫小北"}
                if key == "room_identity"
                else {"identity_text": "电影", "instructions": "少说话"}
            )
            reply = await call(client, API, f.admin, target=key, **inputs)
            assert list(reply["draft"]) == [key]
            assert json.loads(calls[-1]["input"][0]["content"][0]["text"])["draft"] == inputs
        for _ in range(6):
            async with client.post(
                API,
                headers={"Authorization": "Bearer " + f.admin},
                json={"target": "identity_text", "identity_text": "摄影"},
            ) as reply:
                assert reply.status == 502 and CONFIG["api_key"] not in await reply.text()
        assert len(calls) == 9
        store.cfg = replace(store.cfg, allow_console_models=False)
        await call(client, API, f.admin, expected=409, **FORM)
        await call(client, SYSTEM + "/models", f.admin, expected=409)
        assert len(calls) == 9


async def test_preview_opt_in_only_enables_console_calls(client):
    store = client.app[STORE]
    original = store.cfg
    for opt_in in (False, True):
        preview = preview_config(original.dsn, "http://localhost", opt_in)
        assert not preview.allow_room_models and not preview.dispatcher and not preview.live
        assert preview.allow_console_models is opt_in
        store.cfg = replace(preview, admin=original.admin, encryption_key=original.encryption_key)
        await call(client, "/runtime/v1/responses", original.admin, expected=409, stream=True)
        if not opt_in:
            await call(client, API, original.admin, expected=409, **FORM)
        else:
            session, url = endpoint(store, DEFAULT_BASE, "responses")
            assert session is store.public_client and url == "https://api.openai.com/v1/responses"
    store.cfg = original
