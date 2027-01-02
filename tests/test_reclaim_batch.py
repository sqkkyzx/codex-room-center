"""A committed reply fixes its input range, even if the run never finished."""

from unittest.mock import AsyncMock

import pytest

from roomcenter import inbox
from roomcenter.core import STORE
from roomcenter.ilink_api import ILinkError
from tests.test_center import begin as group_begin
from tests.test_center import call, setup
from tests.test_ilink import begin, bind, finish, ingest, message, reply
from tests.test_ilink import binding as binding
from tests.test_messages import EVENT


@pytest.mark.parametrize("state", ["accepted", "cancelled", "unknown"])
async def test_reclaimed_private_reply_keeps_new_context_separate(binding, state):
    b = binding
    await bind(b)
    await ingest(b, message("a"), message("b", "第一件事", "prior-context"))
    key, old = await begin(b)
    first = await reply(b, key, old)
    if state == "unknown":
        b.send.side_effect = ILinkError("timeout")
    if state != "cancelled":
        await inbox.dispatch(b.store)
        b.send.side_effect = None

    # Changing the runtime mode interrupts this turn before /runtime/finish.
    await call(b.api, b.room, b.admin, "PATCH", mode="always")
    await ingest(b, message("c", "第二件事", "fresh-context"))
    key, retry = await begin(b)
    assert retry["messages"] == old["messages"]
    assert await reply(b, key, retry) == {"id": first["id"], "duplicate": True, "state": state}
    await finish(b, key, retry)
    await inbox.dispatch(b.store)
    assert b.send.await_count == (0 if state == "cancelled" else 1)

    key, fresh = await begin(b)
    assert fresh["live"] and [m["body"] for m in fresh["messages"]] == ["第二件事"]
    second = await reply(b, key, fresh)
    assert second["state"] == "queued" and second["id"] != first["id"]
    await finish(b, key, fresh)
    await inbox.dispatch(b.store)
    assert b.send.await_count == (1 if state == "cancelled" else 2)
    assert b.send.await_args.args[2:] == ("fresh-context", "这里是回复", second["id"])
    assert "wait" in await call(b.api, "/runtime/claim", key)


async def test_reclaimed_worktool_reply_does_not_swallow_later_messages(client, monkeypatch):
    f = await setup(client, live=True)
    send = AsyncMock(return_value=None)
    monkeypatch.setattr(inbox.WorkTool, "send", send)
    key, run = await group_begin(client, f)
    url = "/runtime/tools/room_send"
    await call(client, url, key, run_id=run, arguments={"text": "第一条回复"})
    await inbox.dispatch(client.app[STORE])
    await call(client, f.path, f.admin, "PATCH", mode="always")
    await call(client, f.hook, **dict(EVENT, messageId="2", spoken="新问题"))
    key = (await call(client, "/node/sync", f.node))["desired"][0]["token"]
    retry = await call(client, "/runtime/claim", key)
    assert [m["body"] for m in retry["messages"]] == [EVENT["spoken"]]
    await call(client, "/runtime/finish", key, run_id=retry["run_id"], outcome="completed")
    fresh = await call(client, "/runtime/claim", key)
    assert [m["body"] for m in fresh["messages"]] == ["新问题"]
    await call(client, url, key, run_id=fresh["run_id"], arguments={"text": "第二条回复"})
    await inbox.dispatch(client.app[STORE])
    assert [args.args[1] for args in send.await_args_list] == ["第一条回复", "第二条回复"]
