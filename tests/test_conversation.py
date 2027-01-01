from unittest.mock import AsyncMock, patch

import pytest

from roomcenter.core import STORE
from roomcenter.inbox import dispatch
from tests.test_center import EVENT, call, setup


async def batch(client, f, entries):
    for nick, text in entries:
        await call(client, f.hook, **dict(EVENT, receivedName=nick, spoken=text))
    plan = await call(client, "/node/sync", f.node)
    key = next(x for x in plan["desired"] if x["id"] == f.id)["token"]
    job = await call(client, "/runtime/claim", key)
    await call(client, "/runtime/heartbeat", key, run_id=job["run_id"], thread_id="test-thread")
    return key, job


async def test_reply_to_older_topic_with_scoped_mention_and_excerpt(client):
    f = await setup(client, True)
    key, job = await batch(client, f, [("小李", "拍照带什么？"), ("小何", "晚点吃饭")])
    seq = job["messages"][0]["seq"]
    run = job["run_id"]

    async def tool(name, **args):
        return await call(client, "/runtime/tools/" + name, key, run_id=run, arguments=args)

    await call(client, f.hook, **dict(EVENT, spoken="还未读到", messageId=3))
    history = await tool("room_history", limit=10)
    assert [m["sender"] for m in history["messages"]] == ["小李", "小何"]
    assert history["messages"][0]["seq"] == seq
    assert "error" in await tool("room_remember", seq=seq, excerpt="拍照")
    assert "error" in await tool(
        "room_reference", skill="not-in-this-profile", path="references/notes.md"
    )
    await call(
        client,
        "/runtime/tools/room_send",
        key,
        run_id=run,
        arguments={"text": "hi", "reply_to": seq + 2, "mention": True},
        expected=400,
    )
    sent = await tool("room_send", reply_to=seq, mention=True, quote=True, text="带相机吧。")
    assert sent["state"] == "queued"
    assert (await tool("room_send", reply_to=seq + 1, text="第二次"))["duplicate"]
    with patch("roomcenter.inbox.WorkTool.send", new=AsyncMock(return_value="mock")) as post:
        await dispatch(client.app[STORE])
        post.assert_awaited_once_with(
            EVENT["groupRemark"], "「小李：拍照带什么？」\n带相机吧。", mention="小李"
        )
    log = await call(client, f.path + "/history", f.admin, "GET")
    assert (
        log["replies"][0]["anchor"],
        log["replies"][0]["reply_to"],
        log["replies"][0]["mention"],
    ) == (seq, seq, "小李")


async def test_cross_room_and_non_group_reply_rejected(client):
    f = await setup(client)
    g = await setup(client, same="第二租户")
    await call(client, f.path + "/note", f.tenant_key, text="内部")
    _, other = await batch(client, g, [("同名", "另一个群")])
    key, job = await batch(client, f, [("所有人", "嗨"), ("＠所有人", "大家好"), ("同名", "本群")])
    seq = job["messages"][-1]["seq"]
    for args in (
        {"reply_to": other["messages"][0]["seq"]},
        {"reply_to": job["messages"][0]["seq"], "quote": True},
        {"mention": True},
        {"reply_to": seq - 1, "mention": True},
        {"reply_to": seq - 2, "mention": True},
        {"mention": "同名"},
        {"reply_to": seq, "quote": "true"},
    ):
        await call(
            client,
            "/runtime/tools/room_send",
            key,
            run_id=job["run_id"],
            arguments=dict(text="hello", **args),
            expected=400,
        )


@pytest.mark.parametrize("forget", ["manual", "disable", "expire"])
async def test_memories_require_opt_in_and_stay_in_group(client, forget):
    f = await setup(client)
    g = await setup(client, same="异地")
    for room in [f, g]:
        await call(client, room.path, room.tenant_key, "PATCH", remember=True)
    key, job = await batch(client, f, [("小余", "我喜欢拍照片")])
    seq = job["messages"][0]["seq"]

    async def save(text):
        return await call(
            client,
            "/runtime/tools/room_remember",
            key,
            run_id=job["run_id"],
            arguments={"seq": seq, "excerpt": text},
        )

    assert "error" in await save("猜测的兴趣")
    assert (await save("喜欢拍照片"))["saved"]
    await call(client, "/runtime/finish", key, run_id=job["run_id"], outcome="completed", tokens=2)
    _, other = await batch(client, g, [("小余", "明天来吗？")])
    assert not other["preferences"]
    key, job = await batch(client, f, [("小余", "有什么活动？")])
    assert job["preferences"] == [{"sender": "小余", "excerpt": "喜欢拍照片"}]
    await call(client, "/runtime/finish", key, run_id=job["run_id"], outcome="completed", tokens=2)
    await call(client, f.path + "/forget", g.tenant_key, expected=404, sender="小余")
    if forget == "manual":
        await call(client, f.path + "/forget", f.tenant_key, sender="小余")
    elif forget == "disable":
        await call(client, f.path, f.tenant_key, "PATCH", remember=False)
    else:
        async with client.app[STORE].db.connection() as c:
            await c.execute("UPDATE preferences SET changed=0")
    assert not (await call(client, f.path + "/history", f.admin, "GET"))["preferences"]
    _, next_job = await batch(client, f, [("小余", "再来")])
    assert not next_job["preferences"]
