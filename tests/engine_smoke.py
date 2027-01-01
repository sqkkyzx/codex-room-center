"""Opt-in Linux integration. Only run on a trusted isolated test network, not public PR CI."""

import asyncio
import json
import os
import re
import secrets
from pathlib import Path

import aiohttp
from aiohttp import web
from cryptography.fernet import Fernet

from node.__main__ import center_spec, start_center
from node.engine import Engine
from node.manager import Manager, Policy
from tests.test_assistant import DRAFT, FORM, stream
from tests.test_center import call, setup
from tests.test_codex import answer, sse
from tests.test_messages import EVENT


async def wait_for(fn, seconds=40):
    async with asyncio.timeout(seconds):
        while True:
            result = await fn()
            if result:
                return result
            await asyncio.sleep(1)


def lab_env(key, kind):
    value = os.getenv("ROOM_TEST_" + key)
    if not value and kind == "kiri":
        value = os.getenv("KIRI_TEST_" + key)
    if not value:
        raise ValueError("Set ROOM_TEST_" + key)
    return value


async def main(kind=None):
    kind = kind or os.environ["ROOM_ENGINE"]
    host = lab_env("HOST", kind)
    tag = os.getenv("IMAGE_TAG", "dev")
    root = await asyncio.to_thread(Path(lab_env("ROOT", kind)).resolve)
    root.mkdir(mode=0o700, exist_ok=False)
    assert re.fullmatch(r"[0-9.]+", host)
    async with Engine(kind) as k:
        # Never prune an engine with pre-existing workloads.
        if await k.list():
            raise ValueError("Use a dedicated, empty test engine")
        print(k.name, k.version, "API", k.api_version, flush=True)
        trial = None
        if os.getenv("ROOM_TEST_MEMORY") == "1":
            from tests.engine_memory import Trial, measure

            await measure(k, "empty", 0)
            trial = Trial()
        try:
            await run(k, host, tag, root, trial)
        finally:
            for ctr in await k.list():
                if any(n.startswith("/rc-check-") or n == "/room-center" for n in ctr["Names"]):
                    await k.remove(ctr["Id"])


def container_ip(info):
    networks = info["NetworkSettings"]
    return networks.get("IPAddress") or networks["Networks"]["bridge"]["IPAddress"]


async def run(k, host, tag, root, trial):
    fake = web.Application()
    hits = []
    sent = []

    async def model(req):
        if trial:
            return await trial.respond(req)
        hits.append(await req.json())
        if req.path == "/edge/v1/responses":
            assert req.headers["Authorization"] == "Bearer test-only-gateway"
            assert hits[-1]["model"] == "gpt-5.4-mini"
            assert hits[-1]["service_tier"] == "fast"
            assert hits[-1]["reasoning"]["effort"] == "low"
        i = len(hits)
        item = answer(i)
        if i in (1, 4, 6):
            reminder = i == 4
            args = (
                {"seconds": 60, "note": "检查报名情况"}
                if reminder
                else {"text": "测试回复" if i == 1 else "稍后跟进"}
            )
            if i == 1:
                args.update(reply_to=first_seq, mention=True)
            item = {
                "type": "function_call",
                "id": f"fc_{i}",
                "call_id": f"call_{i}",
                "name": "room_remind" if reminder else "room_send",
                "namespace": "mcp__room",
                "arguments": json.dumps(args),
                "status": "completed",
            }
        return web.Response(text=sse(i, item), content_type="text/event-stream")

    async def draft(req):
        assert req.headers["Authorization"] == "Bearer test-only-assistant"
        data = await req.json()
        form = json.loads(data["input"][0]["content"][0]["text"])
        assert form["draft"] == {k: FORM[k] for k in DRAFT}
        assert data["model"] == "gpt-5.4-mini" and "tools" not in data
        return stream(DRAFT)

    async def send(req):
        sent.append(await req.json())
        return web.json_response({"code": 0, "data": "test-ack"})

    async def receipt(req):
        return web.json_response({"code": 0, "data": [{"messageId": "test-ack", "rawSuccess": 0}]})

    fake.router.add_post("/author/v1/responses", draft)
    fake.router.add_post("/responses", model)
    fake.router.add_post("/edge/v1/responses", model)
    fake.router.add_post("/wework/sendRawMessage", send)
    fake.router.add_get("/robot/rawMsg/list", receipt)
    runner = web.AppRunner(fake, access_log=None)
    await runner.setup()
    await web.TCPSite(runner, host, 18877).start()
    local = f"http://{host}:18877"
    api = f"http://{host}:18878"
    admin = secrets.token_urlsafe(32)
    pwd = secrets.token_urlsafe(24)
    pg = await k.create(
        "rc-check-pg",
        {
            "Image": lab_env("PG_IMAGE", k.kind),
            "Env": ["POSTGRES_PASSWORD=" + pwd, "POSTGRES_DB=room"],
            "HostConfig": {"Tmpfs": {"/var/lib/postgresql/data": "rw,size=192m"}},
        },
    )
    pg_info = await k.request("GET", f"/containers/{pg}/json")
    ip = container_ip(pg_info)
    print("PG started", bool(ip), flush=True)
    assert ip
    spec = center_spec(
        "localhost/room-center:" + tag,
        {
            "LISTEN": "0.0.0.0",
            "PUBLIC_URL": api,
            "ADMIN_TOKEN": admin,
            "CENTER_KEY": Fernet.generate_key().decode(),
            "DATABASE_URL": f"postgresql://postgres:{pwd}@{ip}:5432/room",
            "ENABLE_LIVE_SEND": "1",
        },
        18878,
        "bridge",
    )
    # Boot the unmodified production entry point on its default loopback binding first.
    await start_center(k, spec)
    async with aiohttp.ClientSession(base_url="http://127.0.0.1:18878") as console:

        async def healthy():
            try:
                async with console.get("/healthz") as r:
                    return r.status == 200
            except (OSError, aiohttp.ClientConnectionError):
                return False

        await wait_for(healthy, 30)
        async with console.get("/") as r:
            assert r.status == 200 and "Room Center" in await r.text()
        async with console.get("/app.js") as r:
            assert r.status == 200 and "roomtable" in await r.text()
            assert r.headers.get("Content-Encoding") == "gzip"
        async with console.get("/style.css") as r:
            assert r.status == 200 and ".lobe-dashboard-" in await r.text()
            assert r.headers.get("Content-Encoding") == "gzip"
        async with console.get("/notices.txt") as r:
            assert r.status == 200 and "@lobehub/ui " in await r.text()
        state = await call(console, "/api/state", admin, "GET")
        assert state["admin"] and not state["rooms"]
    print("Stock Center + Lobe UI JS, CSS, gzip and notices verified over loopback", flush=True)
    # In the disposable Center only, inject local upstream addresses from this test.
    spec["Cmd"] = [
        "-c",
        "from dataclasses import replace;from roomcenter.server import app,Config,web;"
        f"cfg=replace(Config.env(),responses='{local}/responses',worktool='{local}',idle_seconds=20,model_base_urls=('https://api.openai.com/v1','{local}/edge/v1','{local}/author/v1'));"
        "web.run_app(app(cfg),host='0.0.0.0',port=8080,access_log=None)",
    ]
    spec["HostConfig"]["PortBindings"]["8080/tcp"][0]["HostIp"] = host
    del spec["HostConfig"]["RestartPolicy"]
    await start_center(k, spec, replace=True)
    async with aiohttp.ClientSession(base_url=api, timeout=aiohttp.ClientTimeout(total=10)) as http:

        async def ready():
            try:
                async with http.get("/healthz") as resp:
                    return resp.status == 200
            except (OSError, aiohttp.ClientConnectionError):
                return False

        await wait_for(ready, 25)
        print("Center + PostgreSQL healthy", flush=True)
        await call(
            http,
            "/api/system-model",
            admin,
            api_key="test-only-assistant",
            base_url=local + "/author/v1",
            model="gpt-5.4-mini",
            request_limit=3,
        )
        res = await call(http, "/api/assistant/fill", admin, **FORM)
        assert res == {"draft": DRAFT} and not sent and not hits
        print("AI keyword draft with isolated system model, no tenant or send required", flush=True)
        if trial:
            try:
                await trial.exercise(
                    k,
                    http,
                    admin,
                    api,
                    Policy(root, "localhost/room-runtime:" + tag, api),
                    wait_for,
                )
                assert not sent
                return
            finally:
                await runner.cleanup()
        f = await setup(http, live=True, admin_key=admin, public_url=api)
        other = await setup(
            http,
            live=False,
            admin_key=admin,
            public_url=api,
            same="北极星",
            shared_node=f.node_info,
        )
        policy = Policy(root, "localhost/room-runtime:" + tag, api)
        manager = Manager(k, policy, api, f.node, http)

        async def sync():
            await manager.sync()
            if manager.states.get(f.id) == "failed":
                raise RuntimeError("Room creation failed")
            h = await call(http, f.path + "/history", admin, "GET")
            if h["runs"] and h["runs"][0]["state"] not in ("running", "completed"):
                raise RuntimeError(h["runs"][0]["state"])
            return h

        async def delivered():
            h = await sync()
            return (
                h["runs"]
                and h["runs"][0]["state"] == "completed"
                and h["replies"]
                and h["replies"][0]["state"] == "succeeded"
            )

        async def silence():
            h = await sync()
            return len(h["runs"]) == 2 and h["runs"][0]["state"] == "completed"

        async def thread():
            state = await call(http, "/api/state", admin, "GET")
            return next(room["thread_id"] for room in state["rooms"] if room["id"] == f.id)

        try:
            for _ in range(2):
                await call(http, f.hook, **dict(EVENT, messageId="one"))
            first_seq = (await call(http, f.path + "/history", f.tenant_key, "GET"))["messages"][0][
                "seq"
            ]
            await wait_for(delivered, 60)
            original = await thread()
            assert original and len(sent) == 1
            assert sent[0]["list"][0]["titleList"] == [EVENT["groupRemark"]]
            assert sent[0]["list"][0]["atList"] == [EVENT["receivedName"]]
            print(
                "Unmentioned message -> room skill -> MCP -> mock WorkTool, execution confirmed",
                flush=True,
            )
            await call(http, f.path, admin, "PATCH", enabled=False)
            await manager.sync()
            assert not any(c["Labels"].get("io.roomcenter.room") == f.id for c in await k.list())
            provider = await call(
                http,
                "/api/providers",
                f.tenant_key,
                name="本地测试",
                api_key="test-only-gateway",
                model="gpt-5.4-mini",
                speed="fast",
                effort="low",
                base_url=local + "/edge/v1",
            )
            skill = await call(
                http,
                "/api/skills",
                f.tenant_key,
                content="---\nname: test-book\ndescription: 仅测试参考资料\n---\n\n本周活动时间另行通知。",
            )
            await call(
                http,
                "/api/profiles/" + f.tenant["profile_id"],
                f.tenant_key,
                "PATCH",
                provider_id=provider["id"],
                identity_text="热爱古籍的群友",
                skill_ids=[skill["id"]],
            )
            await call(http, f.path, admin, "PATCH", enabled=True, identity_text="本群使用昵称秋枫")
            await call(http, f.hook, **dict(EVENT, messageId="two", spoken="好的谢谢"))
            await wait_for(silence, 60)
            assert original == await thread()
            assert len(sent) == 1 and len(hits) == 3
            second = json.dumps(hits[-1]["input"], ensure_ascii=False)
            assert all(
                v in second
                for v in (
                    "今天开门吗",
                    "本周活动时间另行通知",
                    "热爱古籍的群友",
                    "本群使用昵称秋枫",
                )
            )
            assert hits[-1]["model"] == "gpt-5.4-mini" and hits[-1]["service_tier"] == "fast"
            print(
                "Targeted @, installed skill, updated identity, gateway, Fast and reasoning verified. PASS",
                flush=True,
            )
            print(
                "Removed and recreated runtime; same thread + history, silent follow-up. PASS",
                flush=True,
            )

            async def second_ready():
                await manager.sync()
                h = await call(http, other.path + "/history", other.tenant_key, "GET")
                return h["runs"] and h["runs"][0]["state"] == "completed"

            await call(
                http, other.hook, **dict(EVENT, messageId="one", spoken="另一个租户单独提问")
            )
            await wait_for(second_ready, 45)
            state = await call(http, "/api/state", other.tenant_key, "GET")
            assert len(state["rooms"]) == 1 and state["rooms"][0]["thread_id"] != original
            other_thread = state["rooms"][0]["thread_id"]
            assert other_thread and state["rooms"][0]["wake_at"] and len(hits) == 5
            last = json.dumps(hits[-1]["input"], ensure_ascii=False)
            assert "另一个租户单独提问" in last and "今天开门吗" not in last
            assert len(sent) == 1
            active = [
                c for c in await k.list() if (c.get("Labels") or {}).get("io.roomcenter.room")
            ]
            assert len(active) == 2 and all(c["State"] == "running" for c in active)
            details = [await k.request("GET", f"/containers/{ctr['Id']}/json") for ctr in active]
            assert len({c["HostConfig"]["NetworkMode"] for c in details}) == 2
            assert len({c["HostConfig"]["Binds"][0] for c in details}) == 2
            for info in details:
                policy = info["HostConfig"]
                assert policy["Memory"] == 640 * 1024 * 1024 and policy["PidsLimit"] == 192
                assert policy["ReadonlyRootfs"] and any(
                    s.upper() == "ALL" for s in policy["CapDrop"]
                )
                assert (
                    ".sock" not in str(policy["Binds"]) and info["Config"]["User"] == "10001:10001"
                )
            print(
                "Two tenants, same group and upstream ID, separate threads, networks and data paths. PASS",
                flush=True,
            )

            async def asleep():
                await manager.sync()
                return not any(
                    (ctr.get("Labels") or {}).get("io.roomcenter.room") for ctr in await k.list()
                )

            await wait_for(asleep, 45)
            print("Idle containers removed. Waiting for the scheduled wake-up.", flush=True)

            async def followed_up():
                await manager.sync()
                hist = await call(http, other.path + "/history", other.tenant_key, "GET")
                if len(hist["runs"]) == 2 and hist["runs"][0]["state"] == "completed":
                    return hist

            hist = await wait_for(followed_up, 85)
            assert [m["kind"] for m in hist["messages"]] == ["group", "reminder"]
            assert hist["messages"][-1]["body"] == "检查报名情况"
            assert [(r["state"], r["body"]) for r in hist["replies"]] == [("preview", "稍后跟进")]
            state = await call(http, "/api/state", other.tenant_key, "GET")
            room = state["rooms"][0]
            assert room["thread_id"] == other_thread and room["wake_at"] is None
            assert len(hits) == 7 and len(sent) == 1
            assert "检查报名情况" in json.dumps(hits[-1]["input"], ensure_ascii=False)
            await manager.sync()
            assert {s for s in manager.states if manager.states[s] == "running"} == {other.id}
            print(
                "60s reminder -> same thread, one preview, no new inbound event. PASS", flush=True
            )
        finally:
            await call(http, other.path, admin, "PATCH", enabled=False)
            await call(http, f.path, admin, "PATCH", enabled=False)
            await manager.sync()
            await runner.cleanup()


if __name__ == "__main__":
    asyncio.run(main())
