"""Upgrade WorkTool in place and restart a bound iLink account without external calls."""

import asyncio
from dataclasses import replace
from unittest.mock import AsyncMock
from unittest.mock import call as mock_call

from aiohttp.test_utils import TestClient, TestServer

from roomcenter import ilink, inbox
from roomcenter.core import STORE, one
from roomcenter.ilink_api import ILink, Updates
from roomcenter.server import app
from tests.test_center import begin, call, setup
from tests.test_ilink import ACCOUNT, account, bind, finish, ingest, message
from tests.test_ilink import begin as direct_begin
from tests.test_ilink import binding as binding
from tests.test_messages import EVENT


async def test_pre_ilink_worktool_upgrade_keeps_running_thread_and_callback(client, monkeypatch):
    old = await setup(client, live=True)
    key, run = await begin(client, old)
    await call(client, "/runtime/tools/room_send", key, run_id=run, arguments={"text": "原回复"})
    store = client.app[STORE]
    # Recreate the pre-iLink layout in the disposable test database. The runner
    # checks out just one revision, so this must not read a historical commit.
    async with store.db.connection() as c:
        await c.execute("""
            DROP TABLE ilink_contexts, ilink_accounts;
            DROP INDEX one_private_room, activity_direct;
            ALTER TABLE channels DROP COLUMN kind;
            ALTER TABLE rooms DROP CONSTRAINT rooms_supported_types;
            ALTER TABLE rooms ADD CONSTRAINT rooms_room_type_check CHECK (room_type IN (1,3));
        """)

    send = AsyncMock(return_value="test-command")
    monkeypatch.setattr(inbox.WorkTool, "send", send)
    async with TestClient(TestServer(app(store.cfg))) as api:
        state = await call(api, "/api/state", old.tenant_key, "GET")
        assert state["channels"][0]["kind"] == "worktool"
        room = state["rooms"][0]
        assert room["active_run"] == run and room["thread_id"] == "test-thread"
        await inbox.dispatch(api.app[STORE])
        send.assert_awaited_once_with(EVENT["groupRemark"], "原回复")
        await call(api, "/runtime/finish", key, run_id=run, outcome="completed")

    async with TestClient(TestServer(app(store.cfg))) as api:
        await call(api, old.hook, **dict(EVENT, messageId="1"))
        await call(api, old.hook, **dict(EVENT, messageId="2", spoken="新消息"))
        job = await call(api, "/runtime/claim", key)
        assert job["thread_id"] == "test-thread"
        assert [m["body"] for m in job["messages"]] == ["新消息"]
        history = await call(api, old.path + "/history", old.tenant_key, "GET")
        assert len(history["messages"]) == 2 and history["replies"][0]["state"] == "accepted"


async def test_restart_auto_resumes_encrypted_binding_cursor_and_native_thread(
    binding, monkeypatch
):
    b = binding
    await bind(b)
    await ingest(b, message("one"), cursor="first-page")
    key, job = await direct_begin(b)
    await finish(b, key, job)
    previous = await account(b)
    assert (
        ACCOUNT.token not in previous["credentials"]
        and "first-page" not in previous["cursor_secret"]
    )
    resumed = asyncio.Event()
    stopped = asyncio.Event()
    calls = []

    async def poll(self, token, cursor, timeout_ms):
        calls.append((token, cursor))
        if len(calls) == 1:
            return Updates("second-page", [message("one"), message("two", "新私信")], 35000)
        resumed.set()
        await asyncio.Future()

    async def lifecycle(token, *, started):
        if not started:
            stopped.set()

    ILink.notify.side_effect = lifecycle
    monkeypatch.setattr(ILink, "updates", poll)
    monkeypatch.setattr(ilink, "POLL_INTERVAL", 0.01)
    cfg = replace(b.store.cfg, dispatcher=True)
    async with TestClient(TestServer(app(cfg))) as restarted:
        await asyncio.wait_for(resumed.wait(), timeout=5)
        assert calls == [(ACCOUNT.token, "first-page"), (ACCOUNT.token, "second-page")]
        assert b.qr.await_count == 1 and b.status.await_count == 1
        job = await call(restarted, "/runtime/claim", key)
        assert job["thread_id"] == "my-private-thread" and job["live"]
        assert [m["body"] for m in job["messages"]] == ["新私信"]
        store = restarted.app[STORE]
        async with store.db.connection() as c:
            row = await one(c, "SELECT credentials,cursor_secret FROM ilink_accounts")
        assert row["credentials"] == previous["credentials"]
        assert store.unseal(row["cursor_secret"]) == "second-page"
        await call(restarted, b.disconnect, b.key)
        await asyncio.wait_for(stopped.wait(), timeout=5)
    async with TestClient(TestServer(app(cfg))) as disconnected:
        state = await call(disconnected, "/api/state", b.key, "GET")
        assert state["channels"][0]["status"] == "disconnected"
        assert not state["rooms"][0]["enabled"] and not state["rooms"][0]["live"]
        await call(disconnected, "/runtime/claim", key, expected=403)
    assert len(calls) == 2
    assert ILink.notify.await_args_list == [
        mock_call(ACCOUNT.token, started=True),
        mock_call(ACCOUNT.token, started=False),
    ]


async def test_shutdown_during_disconnect_drains_the_inflight_stop(binding, monkeypatch):
    b = binding
    await bind(b)
    polling = asyncio.Event()
    stopping = asyncio.Event()
    release = asyncio.Event()
    stopped = asyncio.Event()

    async def poll(*args):
        polling.set()
        await asyncio.Future()

    async def lifecycle(token, *, started):
        if not started:
            stopping.set()
            await release.wait()
            stopped.set()

    ILink.notify.side_effect = lifecycle
    monkeypatch.setattr(ILink, "updates", poll)
    monkeypatch.setattr(ilink, "POLL_INTERVAL", 0.01)
    monitor = asyncio.create_task(ilink.monitor(b.store, b.store.public_client))
    try:
        await asyncio.wait_for(polling.wait(), timeout=5)
        await call(b.api, b.disconnect, b.key)
        await asyncio.wait_for(stopping.wait(), timeout=5)
    finally:
        # Deliver shutdown while the disconnected account is still waiting for
        # its stop acknowledgement. A second cancel would interrupt it.
        monitor.cancel()
        asyncio.get_running_loop().call_soon(release.set)
        await asyncio.wait_for(asyncio.gather(monitor, return_exceptions=True), timeout=5)
    assert monitor.cancelled() and stopped.is_set()
