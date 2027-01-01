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
    api, live=False, mode="adaptive", same="北辰", admin_key=None, public_url="http://localhost"
):
    admin = admin_key or api.app[STORE].cfg.admin
    t = await call(api, "/api/tenants", admin, name=same, model_key="test-only-key")
    n = await call(api, "/api/nodes", admin, name="node-" + same, capacity=2)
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
