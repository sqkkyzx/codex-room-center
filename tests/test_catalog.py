"""Real app-server requests to local, scripted Responses endpoints; no external traffic."""

import asyncio
import base64
import io
import json
import zipfile
from dataclasses import replace

import aiohttp
import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from roomcenter.core import STORE, issue, one, uid
from roomcenter.endpoints import DEFAULT_BASE, public_socket
from roomcenter.server import app
from runtime.worker import Worker
from tests.test_center import EVENT, begin, call, setup
from tests.test_codex import answer, sse

DOC = "---\nname: lens-club\ndescription: 在群里聊摄影时使用。\n---\n先问用的什么胶卷。"
GUIDE = "胶卷分享会周六三点开始。"
SOURCE = dict(
    name="备用线路",
    base_url="https://models.example.com/custom/v1/",
    api_key="other-test-only",
    model="vendor/chat-1:mini",
    speed="fast",
    effort="high",
)


def archive(files):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as z:
        for path, value in files.items():
            z.writestr(path, value)
    return base64.b64encode(out.getvalue()).decode()


async def state(api, f):
    return await call(api, "/api/state", f.tenant_key, "GET")


async def connect(api, f, **values):
    return (await call(api, "/api/providers", f.tenant_key, **(SOURCE | values)))["id"]


async def create_profile(api, f, **options):
    return (
        await call(
            api,
            "/api/profiles",
            f.tenant_key,
            **(dict(name="新角色", instructions="适时接梗") | options),
        )
    )["id"]


async def test_provider_scopes_binding_switch_and_rotation(client):
    a, b = await setup(client, live=True), await setup(client, same="另一家")
    first = (await state(client, a))["providers"][0]
    pid = await connect(client, a)
    path = "/api/providers/" + pid
    info = await state(client, a)
    assert len(info["providers"]) == 2 and info["providers"][1]["base_url"] == SOURCE[
        "base_url"
    ].rstrip("/")
    assert SOURCE["api_key"] not in json.dumps(info)
    assert len((await state(client, b))["providers"]) == 1
    await call(client, path, b.tenant_key, "PATCH", expected=404, **SOURCE)
    await call(client, path + "/default", b.tenant_key, expected=404)
    await call(client, "/api/providers/models", b.tenant_key, id=pid, expected=404)
    await call(
        client,
        "/api/profiles",
        b.tenant_key,
        provider_id=pid,
        name="拒绝",
        instructions="不要绑定",
        expected=400,
    )
    await call(
        client,
        path,
        a.tenant_key,
        "PATCH",
        expected=400,
        **(SOURCE | dict(api_key="", base_url="https://new.example.org/v1")),
    )
    await call(
        client,
        "/api/providers/models",
        a.tenant_key,
        id=pid,
        base_url="https://new.example.org/v1",
        expected=400,
    )
    await call(client, path, a.tenant_key, "PATCH", **(SOURCE | dict(api_key="", name="备用")))
    key, run = await begin(client, a)
    await call(client, "/runtime/tools/room_send", key, run_id=run, arguments={"text": "待处理"})
    await call(client, path + "/default", a.tenant_key)
    await call(client, "/runtime/claim", key, expected=403)
    changed = await state(client, a)
    assert not changed["rooms"][0]["live"] and changed["rooms"][0]["thread_id"] == "test-thread"
    log = await call(client, a.path + "/history", a.tenant_key, "GET")
    assert log["runs"][0]["state"] == log["replies"][0]["state"] == "cancelled"
    key = (await call(client, "/node/sync", a.node))["desired"][0]["token"]
    job = await call(client, "/runtime/claim", key)
    assert (job["profile"]["model"], job["profile"]["speed"], job["profile"]["effort"]) == (
        "vendor/chat-1:mini",
        "fast",
        "high",
    )
    assert "models.example.com" not in str(job) and SOURCE["api_key"] not in str(job)
    bound = await create_profile(
        client, a, provider_id=first["id"], model="fixed", speed="default", effort="medium"
    )
    await call(client, a.path, a.tenant_key, "PATCH", profile_id=bound)
    await call(client, a.path, a.admin, "PATCH", live=True)
    await call(client, "/api/providers/" + first["id"], a.tenant_key, "DELETE", expected=409)
    await call(client, "/api/providers/" + first["id"] + "/default", a.tenant_key)
    await call(client, path + "/default", a.tenant_key)
    assert (await state(client, a))["rooms"][0]["live"]
    key = (await call(client, "/node/sync", a.node))["desired"][0]["token"]
    job = await call(client, "/runtime/claim", key)
    assert job["profile"]["model"] == "fixed" and job["profile"]["speed"] == "default"
    await call(client, path, a.tenant_key, "DELETE", expected=409)
    await call(client, "/api/providers/" + first["id"] + "/default", a.tenant_key)
    await call(client, path, a.tenant_key, "DELETE")
    await call(
        client, "/api/tenants/" + a.tenant["id"] + "/model", a.tenant_key, model_key="rotated-test"
    )
    async with client.app[STORE].db.connection() as c:
        db = await one(c, "SELECT secret FROM providers WHERE id=%s", (first["id"],))
        assert (
            "rotated-test" not in db["secret"]
            and client.app[STORE].unseal(db["secret"]) == "rotated-test"
        )


@pytest.mark.parametrize(
    "invalid",
    [
        {"base_url": "http://localhost:8080/v1"},
        {"base_url": "https://127.0.0.1/v1"},
        {"base_url": "https://models.example.org@elsewhere.test/v1"},
        {"base_url": "https://models.example.org/?key=value"},
        {"base_url": "https://example.org/../x"},
        {"base_url": "https://[::1]/v1"},
        {"base_url": "https://10.10.10.1"},
        {"effort": "ultra"},
        {"model": "x\nnew"},
        {"speed": "true"},
        {"api_key": "s\nbad"},
    ],
)
async def test_settings_validation(client, invalid):
    f = await setup(client)
    await call(client, "/api/providers", f.tenant_key, expected=400, **(SOURCE | invalid))


def test_model_socket_checks_actual_address():
    with pytest.raises(OSError):
        public_socket((0, 0, 0, None, ("192.168.0.2", 443)))


async def test_migrate_without_plaintext_or_duplication(client):
    from aiohttp.test_utils import TestClient

    s = client.app[STORE]
    tid, pid = uid(), uid()
    secret = s.seal("old-test-credential")
    async with s.db.connection() as c:
        await c.execute(
            "INSERT INTO tenants(id,name,key_hash,model_secret,created) VALUES(%s,'旧配置',%s,%s,1)",
            (tid, issue(), secret),
        )
        await c.execute(
            "INSERT INTO profiles VALUES(%s,%s,'旧模板','legacy','原话','资料')", (pid, tid)
        )
    for _ in range(2):
        async with TestClient(TestServer(app(s.cfg))) as second:
            data = await call(second, "/api/state", s.cfg.admin, "GET")
            assert (
                data["profiles"][0]["model"] == "legacy" and data["profiles"][0]["skill"] == "资料"
            )
            assert len(data["providers"]) == 1 and data["tenants"][0]["model_ready"]
            assert secret not in str(data) and "old-test-credential" not in str(data)
    async with s.db.connection() as c:
        assert (await one(c, "SELECT model_secret FROM tenants WHERE id=%s", (tid,)))[
            "model_secret"
        ] is None
        assert (await one(c, "SELECT secret FROM providers WHERE tenant_id=%s", (tid,)))[
            "secret"
        ] == secret


async def test_skill_import_assignment_and_uninstall(client):
    a = await setup(client, live=True)
    b = await setup(client, same="另一个租户")
    for bad in [
        {"content": "无头部"},
        {"content": DOC.replace("lens-club", "room-chat")},
        {"content": DOC.replace("lens-club", "../x")},
        {"content": DOC.replace("lens-club", "&name test")},
        {"zip": "abc"},
        {"zip": archive({"SKILL.md": DOC, "scripts/test.py": "pass"})},
        {"zip": archive({"SKILL.md": DOC, "references/../../text.md": "x"})},
        {"zip": archive({"SKILL.md": DOC, "references/text.txt": "a" * 65537})},
    ]:
        await call(client, "/api/skills", a.tenant_key, expected=400, **bad)
    sid = (await call(client, "/api/skills", a.tenant_key, content=DOC))["id"]
    path = "/api/skills/" + sid
    assert (await call(client, path, a.tenant_key, "GET"))["description"] == "在群里聊摄影时使用。"
    await call(client, path, b.tenant_key, "GET", expected=404)
    await call(client, path, b.tenant_key, "DELETE", expected=404)
    await call(
        client,
        "/api/profiles",
        b.tenant_key,
        expected=400,
        skill_ids=[sid],
        name="非法",
        instructions="测试",
    )
    await call(
        client,
        "/api/profiles",
        a.tenant_key,
        expected=400,
        skill_ids=[sid, sid],
        name="重复",
        instructions="测试",
    )
    profile = "/api/profiles/" + a.tenant["profile_id"]
    await call(
        client, profile, a.tenant_key, "PATCH", name="摄影", instructions="随便聊", skill_ids=[sid]
    )
    assert not (await state(client, a))["rooms"][0]["live"]
    await call(client, path, a.tenant_key, "DELETE", expected=409)
    await call(
        client, path, a.tenant_key, "PATCH", expected=400, content=DOC.replace("lens-club", "other")
    )
    key, run = await begin(client, a)
    await call(client, path, a.tenant_key, "PATCH", content=DOC + " 更新")
    await call(client, "/runtime/claim", key, expected=403)
    assert "更新" in (await call(client, path, a.tenant_key, "GET"))["content"]
    await call(
        client, profile, a.tenant_key, "PATCH", name="摄影", instructions="随便聊", skill_ids=[]
    )
    await call(client, path, a.tenant_key, "DELETE")
    assert not (await state(client, a))["skills"]


async def test_real_codex_selected_skills_persona_and_fast(client, tmp_path):
    received = []

    async def fake(req):
        assert req.headers["Authorization"] == "Bearer provider-test-only"
        data = await req.json()
        received.append(data)
        n = len(received)
        item = answer(n)
        if n in (1, 2):
            tool, args = (
                ("room_reference", {"skill": "lens-club", "path": "references/notes.md"})
                if n == 1
                else ("room_send", {"text": "周六三点，带上你的相机吧。", "reply_to": 1})
            )
            if n == 2:
                args["reply_to"] = first_seq
            item = dict(
                type="function_call",
                id=f"fc_{n}",
                call_id=f"call_{n}",
                name=tool,
                namespace="mcp__room",
                arguments=json.dumps(args),
                status="completed",
            )
        return web.Response(text=sse(n, item), content_type="text/event-stream")

    async def models(req):
        assert req.headers["Authorization"] == "Bearer provider-test-only"
        return web.json_response(
            {
                "data": [
                    {"id": "gpt-5.4"},
                    {"id": "gpt-5.4-mini"},
                    {"id": "gpt-5.4"},
                    {"id": "provider-test-only"},
                ]
            }
        )

    gateway = web.Application()
    gateway.router.add_post("/custom/v1/responses", fake)
    gateway.router.add_get("/custom/v1/models", models)
    async with TestServer(gateway) as upstream, aiohttp.ClientSession() as http:
        store = client.app[STORE]
        base = str(upstream.make_url("/custom/v1"))
        store.cfg = replace(store.cfg, model_base_urls=(DEFAULT_BASE, base))
        f = await setup(client)
        provider = await connect(
            client, f, base_url=base + "/responses/", model="gpt-5.4", api_key="provider-test-only"
        )
        assert (await call(client, "/api/providers/models", f.tenant_key, id=provider))[
            "models"
        ] == ["gpt-5.4", "gpt-5.4-mini"]
        skill = (
            await call(
                client,
                "/api/skills",
                f.tenant_key,
                zip=archive({"photo/SKILL.md": DOC, "photo/references/notes.md": GUIDE}),
            )
        )["id"]
        pid = await create_profile(
            client,
            f,
            provider_id=provider,
            identity_text="带胶卷的风铃",
            skill_ids=[skill],
            skill="有关照片风格时再参与。",
        )
        await call(
            client, f.path, f.tenant_key, "PATCH", profile_id=pid, identity_text="本群叫小风"
        )

        async def post(mid, sender, text):
            await call(
                client, f.hook, **dict(EVENT, messageId=mid, receivedName=sender, spoken=text)
            )

        await post("1", "小孟", "这次胶卷分享会几点？")
        await post("2", "小凡", "今天吃的面。")
        first_seq = (await call(client, f.path + "/history", f.tenant_key, "GET"))["messages"][0][
            "seq"
        ]

        async def step():
            key = (await call(client, "/node/sync", f.node))["desired"][0]["token"]
            w = Worker(http, str(client.make_url("/")).rstrip("/"), key, tmp_path)
            try:
                async with asyncio.timeout(45):
                    assert await w.step() == 0
                    return w.codex.thread
            finally:
                await w.codex.close()

        thread = await step()
        assert thread and len(received) == 3
        first = json.dumps(received[0]["input"], ensure_ascii=False)
        for marker in (
            "小孟",
            "小凡",
            "本群叫小风",
            "带胶卷的风铃",
            "有关照片风格",
            "先问用的什么胶卷",
            "references/notes.md",
        ):
            assert marker in first, marker
        assert GUIDE in json.dumps(received[1]["input"], ensure_ascii=False)
        assert received[0]["model"] == "gpt-5.4" and received[0]["service_tier"] == "fast"
        assert received[0]["reasoning"]["effort"] == "high"
        assert "provider-test-only" not in json.dumps(received)
        log = await call(client, f.path + "/history", f.tenant_key, "GET")
        assert (
            log["replies"][0]["reply_to"] == first_seq and log["replies"][0]["state"] == "preview"
        )
        await call(
            client,
            "/api/profiles/" + pid,
            f.tenant_key,
            "PATCH",
            provider_id=provider,
            identity_text="喜欢夜拍的木鱼",
            name="新角色",
            instructions="自然接话",
            model="gpt-5.4-mini",
            speed="default",
            effort="medium",
            skill_ids=[],
        )
        await post("3", "小孟", "下周见。")
        assert await step() == thread
        final = received[-1]
        assert final["model"] == "gpt-5.4-mini" and final["service_tier"] == "default"
        assert final["reasoning"]["effort"] == "medium"
        transcript = json.dumps(final["input"], ensure_ascii=False)
        assert "喜欢夜拍的木鱼" in transcript and "这次胶卷分享会几点" in transcript
        assert not (tmp_path / "workspace/.agents/skills/lens-club").exists()
        assert len((await call(client, f.path + "/history", f.tenant_key, "GET"))["replies"]) == 1
