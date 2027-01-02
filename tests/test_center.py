import asyncio
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from roomcenter.core import STORE, issue, now, one
from roomcenter.inbox import dispatch
from roomcenter.worktool import WorkToolError
from tests.test_messages import EVENT


async def call(api, path, auth=None, method="POST", expected=None, **payload):
    headers = {"Authorization": "Bearer " + auth} if auth else {}
    r = await api.request(method, path, json=payload if method != "GET" else None, headers=headers)
    assert r.status in ([expected] if expected else (200, 201)), (path, r.status, await r.text())
    if r.status >= 400:
        return
    return await r.json()


async def setup(
    api,
    live=False,
    mode="adaptive",
    same="北辰",
    admin_key=None,
    public_url="http://localhost",
    shared_node=None,
):
    admin = admin_key or api.app[STORE].cfg.admin
    t = await call(api, "/api/tenants", admin, name=same, model_key="test-only-key")
    n = shared_node or await call(api, "/api/nodes", admin, name="node-" + same, capacity=2)
    ch = await call(
        api, "/api/channels", t["token"], name="学校", bot_name="助手", robot_id="mock-" + same
    )
    r = await call(
        api,
        "/api/rooms",
        admin,
        tenant_id=t["id"],
        channel_id=ch["id"],
        node_id=n["id"],
        profile_id=t["profile_id"],
        group_name=EVENT["groupName"],
        remark=EVENT["groupRemark"],
        mode=mode,
    )
    path = "/api/rooms/" + r["id"]
    await call(api, path, admin, "PATCH", enabled=True, live=live)
    return SimpleNamespace(
        admin=admin,
        tenant=t,
        channel=ch,
        tenant_key=t["token"],
        node=n["token"],
        node_info=n,
        id=r["id"],
        path=path,
        hook=ch["callback"].removeprefix(public_url),
    )


async def begin(api, f, mid="1"):
    await call(api, f.hook, **dict(EVENT, messageId=mid))
    plan = await call(api, "/node/sync", f.node)
    key = plan["desired"][0]["token"]
    job = await call(api, "/runtime/claim", key)
    await call(api, "/runtime/heartbeat", key, run_id=job["run_id"], thread_id="test-thread")
    return key, job["run_id"]


async def test_tenant_isolation_and_channel_secrets(client):
    a, b = await setup(client), await setup(client, same="新星")
    for path in [a.path + "/history", "/api/state?tenant_id=" + a.tenant["id"]]:
        await call(client, path, b.tenant_key, "GET", expected=403 if "state" in path else 404)
    await call(
        client,
        "/api/rooms",
        b.tenant_key,
        channel_id=a.channel["id"],
        profile_id=b.tenant["profile_id"],
        group_name="其他",
        expected=400,
    )
    await call(client, "/api/state", a.node, "GET", expected=401)
    await call(client, "/node/sync", a.tenant_key, expected=401)
    await call(client, a.path, a.tenant_key, "PATCH", live=True, expected=403)
    state = await call(client, "/api/state", b.tenant_key, "GET")
    assert len(state["rooms"]) == 1 and state["rooms"][0]["id"] == b.id
    assert not state["nodes"] and not state["admin"]
    for value in ("test-only-key", "mock-新星", a.tenant_key, b.tenant_key, b.hook):
        assert value not in str(state)
    new = await call(client, "/api/rotate/channels/" + a.channel["id"], a.tenant_key)
    assert "callback" in new
    await call(client, a.hook, **EVENT, expected=404)


async def test_concurrent_callbacks_and_exact_route(client):
    f = await setup(client)
    assert not (await call(client, "/node/sync", f.node))["desired"]
    for bad in (
        dict(groupName="同名"),
        dict(groupRemark=None),
        dict(roomType=3),
        dict(groupRemark="错"),
        dict(receivedName="助手"),
        dict(roomType=2),
    ):
        await call(client, f.hook, **(EVENT | bad))
    await asyncio.gather(
        *(call(client, f.hook, **dict(EVENT, messageId=i)) for i in [1, 1, 1, 2, 3, 3])
    )
    await asyncio.gather(*(call(client, f.hook, **EVENT) for _ in range(4)))
    plan = await call(client, "/node/sync", f.node)
    key = plan["desired"][0]["token"]
    jobs = await asyncio.gather(*(call(client, "/runtime/claim", key) for _ in range(3)))
    active = [j for j in jobs if "run_id" in j]
    assert len(active) == 1 and len(active[0]["messages"]) == 4
    assert all(m["mentioned"] is False for m in active[0]["messages"])


async def test_silence_thread_reuse_and_revocation(client):
    f = await setup(client)
    key, run = await begin(client, f)
    await call(client, "/runtime/heartbeat", key, run_id=run, thread_id="other", expected=409)
    await call(client, "/runtime/finish", key, run_id=run, outcome="completed", tokens=42)
    assert "wait" in await call(client, "/runtime/claim", key)
    assert not (await call(client, f.path + "/history", f.tenant_key, "GET"))["replies"]
    await call(client, f.hook, **dict(EVENT, messageId=2, atMe=True))
    j = await call(client, "/runtime/claim", key)
    assert j["thread_id"] == "test-thread" and j["messages"][0]["mentioned"]
    await call(client, f.path, f.tenant_key, "PATCH", enabled=False)
    await call(client, "/runtime/claim", key, expected=403)
    await call(client, f.path, f.tenant_key, "PATCH", enabled=True)
    await call(client, "/runtime/claim", key, expected=403)


@pytest.mark.parametrize("live", [False, True])
async def test_skill_sends_at_most_once(client, live):
    f = await setup(client, live)
    key, run = await begin(client, f)
    url = "/runtime/tools/room_send"
    await call(
        client, url, key, run_id=run, arguments={"text": "hi", "target": "其他"}, expected=400
    )
    results = await asyncio.gather(
        *(call(client, url, key, run_id=run, arguments={"text": "上午九点"}) for _ in range(3))
    )
    assert len({x["id"] for x in results}) == 1
    assert results[0]["state"] == ("queued" if live else "preview")
    with patch("roomcenter.inbox.WorkTool.send", new=AsyncMock(return_value="cmd")) as send:
        await asyncio.gather(*(dispatch(client.app[STORE]) for _ in range(3)))
        if live:
            send.assert_awaited_once_with(EVENT["groupRemark"], "上午九点")
            async with client.app[STORE].db.connection() as c:
                await c.execute("UPDATE replies SET changed=0")
            with patch("roomcenter.inbox.WorkTool.status", new=AsyncMock(return_value="succeeded")):
                await dispatch(client.app[STORE])
        else:
            send.assert_not_called()
    log = await call(client, f.path + "/history", f.admin, "GET")
    assert log["replies"][0]["state"] == ("succeeded" if live else "preview")


async def test_ambiguous_timeout_and_lease_expiry(client):
    f = await setup(client, True)
    key, run = await begin(client, f)
    await call(client, "/runtime/tools/room_send", key, run_id=run, arguments={"text": "你好"})
    store = client.app[STORE]
    with patch(
        "roomcenter.inbox.WorkTool.send", new=AsyncMock(side_effect=WorkToolError())
    ) as send:
        await dispatch(store)
        await dispatch(store)
        send.assert_awaited_once()
    async with store.db.connection() as c:
        assert (await one(c, "SELECT state FROM replies"))["state"] == "unknown"
        await c.execute("UPDATE rooms SET lease_until=0")
    assert not (await call(client, "/node/sync", f.node))["desired"]
    await call(client, "/runtime/claim", key, expected=403)
    await call(client, f.path, f.admin, "PATCH", enabled=True)
    new_key = (await call(client, "/node/sync", f.node))["desired"][0]["token"]
    job = await call(client, "/runtime/claim", new_key)
    result = await call(
        client,
        "/runtime/tools/room_send",
        new_key,
        run_id=job["run_id"],
        arguments={"text": "重试"},
    )
    assert result["duplicate"] and result["state"] == "unknown"


async def test_reminder_and_global_interlock(client):
    f = await setup(client)
    key, run = await begin(client, f)
    args = {"seconds": 90, "note": "回访"}
    await call(client, "/runtime/tools/room_remind", key, run_id=run, arguments=args)
    await call(client, "/runtime/finish", key, run_id=run, outcome="completed")
    s = client.app[STORE]
    s.cfg = replace(s.cfg, live=False)
    await call(client, f.path, f.admin, "PATCH", live=True, expected=409)
    async with s.db.connection() as c:
        await c.execute("UPDATE rooms SET last_event=0,wake_at=%s", (now() - 1,))
    assert (await call(client, "/node/sync", f.node))["desired"]
    job = await call(client, "/runtime/claim", key)
    assert job["messages"][0]["kind"] == "reminder"
    assert "error" in await call(
        client, "/runtime/tools/room_remind", key, run_id=job["run_id"], arguments=args
    )
    await call(client, "/runtime/claim", issue(), expected=403)


async def test_live_cutover_cannot_promote_the_preview_backlog(client):
    f = await setup(client, False)
    await call(client, f.hook, **dict(EVENT, messageId="preview"))
    await call(client, f.path, f.admin, "PATCH", live=True)
    await call(client, f.hook, **dict(EVENT, messageId="fresh", spoken="新消息"))
    key = (await call(client, "/node/sync", f.node))["desired"][0]["token"]
    for expected in (False, True):
        job = await call(client, "/runtime/claim", key)
        assert job["live"] is expected and len(job["messages"]) == 1
        run = job["run_id"]
        await call(client, "/runtime/heartbeat", key, run_id=run, thread_id="stable")
        result = await call(
            client, "/runtime/tools/room_send", key, run_id=run, arguments={"text": "收到"}
        )
        assert result["state"] == ("queued" if expected else "preview")
        await call(client, "/runtime/finish", key, run_id=run, outcome="completed")
    await call(client, f.path, f.tenant_key, "PATCH", enabled=False)
    log = await call(client, f.path + "/history", f.tenant_key, "GET")
    assert [r["state"] for r in log["replies"]] == ["preview", "cancelled"]


async def test_tenant_template_change_revokes_real_send(client):
    f = await setup(client, True)
    p = await call(
        client, "/api/profiles", f.tenant_key, name="new", model="gpt-5.4", instructions="test"
    )
    await call(client, f.path, f.tenant_key, "PATCH", profile_id=p["id"])
    s = await call(client, "/api/state", f.tenant_key, "GET")
    assert not s["rooms"][0]["live"]


async def test_atomic_model_request_budget(client):
    from aiohttp import web
    from aiohttp.test_utils import TestServer

    f = await setup(client)
    key, run = await begin(client, f)
    hits = []

    async def mock(req):
        hits.append(True)
        return web.Response(text="data: {}\n\n", content_type="text/event-stream")

    server = web.Application()
    server.router.add_post("/v1/responses", mock)
    url = "/api/tenants/" + f.tenant["id"] + "/limit"
    await call(client, url, f.tenant_key, expected=403, request_limit=0)
    await call(client, url, f.admin, request_limit=1)
    async with TestServer(server) as mock_api:
        store = client.app[STORE]
        store.cfg = replace(store.cfg, responses=str(mock_api.make_url("/v1/responses")))

        async def request():
            response = await client.post(
                "/runtime/v1/responses",
                headers={"Authorization": "Bearer " + key},
                json={"model": "gpt-5.4", "stream": True},
            )
            await response.read()
            return response.status

        assert sorted(await asyncio.gather(request(), request())) == [200, 429]
        assert len(hits) == 1
    snapshot = await call(client, "/api/state", f.tenant_key, "GET")
    assert snapshot["tenants"][0]["requests"] == 1
    assert snapshot["rooms"][0]["fault"] == "quota_exceeded"


async def test_preview_restart_revokes_old_grants_and_cancels_unsent_work(client):
    from aiohttp.test_utils import TestClient, TestServer

    from roomcenter.server import app

    f = await setup(client, live=True)
    key, run = await begin(client, f, "before")
    await call(client, "/runtime/tools/room_send", key, run_id=run, arguments={"text": "未交付"})
    await call(
        client,
        "/runtime/tools/room_remind",
        key,
        run_id=run,
        arguments={"seconds": 90, "note": "跟进"},
    )
    cfg = client.app[STORE].cfg
    async with TestClient(TestServer(app(replace(cfg, live=False)))) as preview:
        await call(preview, "/runtime/claim", key, expected=403)
        await call(preview, f.hook, **dict(EVENT, messageId="during", spoken="预览时的新问题"))
        await call(preview, f.path, f.admin, "PATCH", live=True, enabled=False, expected=409)
        history = await call(preview, f.path + "/history", f.admin, "GET")
        assert history["runs"][0]["state"] == history["replies"][0]["state"] == "cancelled"
    async with TestClient(TestServer(app(cfg))) as live:
        state = await call(live, "/api/state", f.admin, "GET")
        room = state["rooms"][0]
        assert not room["live"] and room["wake_at"] is None and room["pending"] == 2
        await call(live, f.path, f.admin, "PATCH", live=True)
        token = (await call(live, "/node/sync", f.node))["desired"][0]["token"]
        with patch("roomcenter.inbox.WorkTool.send", new=AsyncMock()) as send:
            for body, expected in [(EVENT["spoken"], "cancelled"), ("预览时的新问题", "preview")]:
                job = await call(live, "/runtime/claim", token)
                assert not job["live"] and [m["body"] for m in job["messages"]] == [body]
                reply = await call(
                    live,
                    "/runtime/tools/room_send",
                    token,
                    run_id=job["run_id"],
                    arguments={"text": "预览回复"},
                )
                assert reply["state"] == expected
                await call(
                    live, "/runtime/finish", token, run_id=job["run_id"], outcome="completed"
                )
                await dispatch(live.app[STORE])
            assert "wait" in await call(live, "/runtime/claim", token)
            send.assert_not_awaited()


async def test_burst_of_unmentioned_messages_preserves_inbox_order_across_turns(client):
    f = await setup(client)
    gate = asyncio.Semaphore(12)

    async def post(index):
        async with gate:
            await call(client, f.hook, **dict(EVENT, messageId=index, spoken=f"第{index}条"))

    # Repeat every callback. A later retry can arrive after the cursor has moved on.
    await asyncio.gather(*(post(i) for i in range(120)), *(post(i) for i in range(120)))
    key = (await call(client, "/node/sync", f.node))["desired"][0]["token"]
    received = []
    for batch in range(5):
        task = await call(client, "/runtime/claim", key)
        assert task["thread_id"] == ("busy" if batch else None)
        events = task["messages"]
        assert len(events) == (21 if batch == 4 else 25)
        assert not any(m["mentioned"] for m in events)
        received.extend(events)
        await call(client, "/runtime/heartbeat", key, run_id=task["run_id"], thread_id="busy")
        if batch == 0:
            await post(120)
        if batch == 1:
            await post(0)
        assert "wait" in await call(client, "/runtime/claim", key)
        await call(client, "/runtime/finish", key, run_id=task["run_id"], outcome="completed")
    assert [m["seq"] for m in received] == sorted({m["seq"] for m in received})
    assert {m["body"] for m in received} == {f"第{i}条" for i in range(121)}
    assert "wait" in await call(client, "/runtime/claim", key)
    state = await call(client, "/api/state", f.tenant_key, "GET")
    assert state["rooms"][0]["pending"] == 0 and state["rooms"][0]["received"] == 121
    assert state["rooms"][0]["replied"] == 0


async def test_same_node_respects_capacity_and_does_not_displace_active_thread(client):
    f = await setup(client, mode="always")
    async with client.app[STORE].db.connection() as c:
        await c.execute("UPDATE nodes SET capacity=1")
    first_key, run = await begin(client, f)
    other = await setup(client, same="另一间书房", shared_node=f.node_info)
    await call(client, other.hook, **dict(EVENT, messageId="1"))
    plan = (await call(client, "/node/sync", f.node))["desired"]
    assert [room["id"] for room in plan] == [f.id]
    await call(client, "/runtime/finish", first_key, run_id=run, outcome="completed")
    plan = (await call(client, "/node/sync", f.node))["desired"]
    assert [room["id"] for room in plan] == [other.id]
    task = await call(client, "/runtime/claim", plan[0]["token"])
    assert len(task["messages"]) == 1 and not task["thread_id"]
