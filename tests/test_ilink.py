"""Exercise the binding API, tenant boundaries and live-message admission without real Weixin."""

import asyncio
import json
import time
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from roomcenter import ilink, ilink_login, inbox
from roomcenter.core import STORE, now, one
from roomcenter.ilink_api import BASE_URL, ILink, ILinkError, Inbound, Login, QRCode, Updates
from roomcenter.ilink_login import LOGINS
from tests.test_center import call

PATH = "/api/ilink/logins"
QR = QRCode("scan-handle", "https://liteapp.weixin.qq.com/q/synthetic")
ACCOUNT = Login("confirmed", BASE_URL, "a-bot@im.bot", "owner@im.wechat", "private-login-token")


@pytest.fixture
async def binding(client, monkeypatch):
    store = client.app[STORE]
    admin = store.cfg.admin
    tenant = await call(client, "/api/tenants", admin, name="测试租户", model_key="local-test")
    node = await call(client, "/api/nodes", admin, name="测试节点")
    fields = dict(
        tenant_id=tenant["id"], profile_id=tenant["profile_id"], name="私人助手", bot_name="阿禾"
    )
    qr = AsyncMock(return_value=QR)
    status = AsyncMock(return_value=ACCOUNT)
    send = AsyncMock(return_value=None)
    monkeypatch.setattr(ILink, "qr", qr)
    monkeypatch.setattr(ILink, "status", status)
    monkeypatch.setattr(ILink, "send", send)
    monkeypatch.setattr(ILink, "notify", AsyncMock())
    monkeypatch.setattr(ilink_login, "POLL_DELAY", 0.005)
    return SimpleNamespace(
        api=client,
        store=store,
        admin=admin,
        tenant=tenant,
        key=tenant["token"],
        node=node,
        fields=fields,
        qr=qr,
        status=status,
        send=send,
    )


async def wait_status(b, path, expected, key=None):
    async with asyncio.timeout(4):
        while True:
            data = await call(b.api, path, key or b.key, "GET")
            if data["status"] == expected:
                return data
            assert data["status"] in ilink_login.ACTIVE, data
            await asyncio.sleep(0.01)


async def bind(b, *, live=True, enable=True):
    start = await call(b.api, PATH, b.key, **b.fields)
    assert start["qr_url"] == QR.url and start["status"] == "wait"
    data = await wait_status(b, PATH + "/" + start["id"], "confirmed")
    b.cid, b.rid = data["channel_id"], data["room_id"]
    b.room = "/api/rooms/" + b.rid
    b.disconnect = f"/api/ilink/channels/{b.cid}/disconnect"
    if enable:
        await call(b.api, b.room, b.admin, "PATCH", node_id=b.node["id"], enabled=True, live=live)


async def snapshot(b):
    return await call(b.api, "/api/state", b.key, "GET")


async def account(b):
    async with b.store.db.connection() as c:
        return await one(c, "SELECT * FROM ilink_accounts WHERE channel_id=%s", (b.cid,))


def message(mid="only", text="在吗", context="reply-secret", **kwargs):
    return replace(
        Inbound(
            mid, ACCOUNT.user_id, ACCOUNT.bot_id, text, 1, context, time.time_ns() // 1_000_000
        ),
        **kwargs,
    )


async def ingest(b, *msgs, cursor="private-cursor", revision=1):
    return await ilink.ingest(
        b.store,
        b.cid,
        revision,
        Updates(cursor, list(msgs), 35000),
        dict(user_id=ACCOUNT.user_id, bot_id=ACCOUNT.bot_id),
    )


async def begin(b):
    plan = await call(b.api, "/node/sync", b.node["token"])
    key = next(r["token"] for r in plan["desired"] if r["id"] == b.rid)
    job = await call(b.api, "/runtime/claim", key)
    await call(
        b.api,
        "/runtime/heartbeat",
        key,
        run_id=job["run_id"],
        thread_id=job["thread_id"] or "my-private-thread",
    )
    return key, job


async def reply(b, key, job, **kwargs):
    return await call(
        b.api,
        "/runtime/tools/room_send",
        key,
        run_id=job["run_id"],
        arguments={"text": "这里是回复", **kwargs},
    )


async def finish(b, key, job):
    await call(b.api, "/runtime/finish", key, run_id=job["run_id"], tokens=1, outcome="completed")


async def test_owner_pin_redirect_binding_does_not_reveal_credentials(binding):
    b = binding
    redirected = "https://ilinkai2.weixin.qq.com"
    b.status.side_effect = [
        ILinkError("timeout"),
        Login("scaned_but_redirect", redirected),
        Login("need_verifycode", redirected),
        Login("need_verifycode", redirected),
        Login("scaned", redirected),
        replace(ACCOUNT, base_url=redirected),
    ]
    start = await call(b.api, PATH, b.key, **b.fields)
    path = PATH + "/" + start["id"]
    current = await wait_status(b, path, "need_verifycode")
    assert "qr_url" not in current
    await call(b.api, path + "/verify", b.key, expected=400, code="x")
    await call(b.api, path + "/verify", b.key, code="0012")
    mismatch = await wait_status(b, path, "need_verifycode")
    assert "不匹配" in mismatch["error"]
    await call(b.api, path + "/verify", b.key, code="0304")
    end = await wait_status(b, path, "confirmed")
    assert [args.args[1] for args in b.status.call_args_list] == [
        None,
        None,
        None,
        "0012",
        "0304",
        None,
    ]
    b.cid = end["channel_id"]
    state = await snapshot(b)
    channel, room = state["channels"][0], state["rooms"][0]
    assert state["ilink_allowed"] and channel["kind"] == "ilink"
    assert channel["room_id"] == room["id"] == end["room_id"]
    assert room["room_type"] == 2 and not room["enabled"] and not room["live"]
    assert not room["node_id"] and room["group_name"] == room["target"] == b.fields["name"]
    a = await account(b)
    assert json.loads(b.store.unseal(a["credentials"]))["base_url"] == redirected
    for secret in (ACCOUNT.user_id, ACCOUNT.bot_id, ACCOUNT.token, "0304", QR.url, QR.qrcode):
        assert secret not in str((a, end, state))
    await call(b.api, path, b.key, "DELETE", 409)
    await call(b.api, path + "/verify", b.key, expected=409, code="02")


@pytest.mark.parametrize(
    ("state", "expected"),
    [("expired", "expired"), ("verify_code_blocked", "blocked"), ("binded_redirect", "failed")],
)
async def test_terminal_login_states_do_not_bind(binding, state, expected):
    b = binding
    b.status.return_value = Login(state, BASE_URL)
    start = await call(b.api, PATH, b.key, **b.fields)
    end = await wait_status(b, PATH + "/" + start["id"], expected)
    assert end["error"] and not (await snapshot(b))["channels"]


async def test_cancel_and_other_principals_never_observe_or_complete_pending_login(binding):
    b = binding
    other = await call(b.api, "/api/tenants", b.admin, name="其他租户")
    b.status.return_value = Login("need_verifycode", BASE_URL)
    start = await call(b.api, PATH, b.key, **b.fields)
    path = PATH + "/" + start["id"]
    await wait_status(b, path, "need_verifycode")
    for key in (other["token"], b.admin):
        await call(b.api, path, key, "GET", 404)
        await call(b.api, path + "/verify", key, expected=404, code="1122")
        await call(b.api, path, key, "DELETE", 404)
    await call(b.api, PATH, b.key, expected=409, **b.fields)
    await call(b.api, path, b.key, "DELETE")
    assert not b.api.app[LOGINS].sessions
    await call(b.api, path, b.key, "GET", 404)
    await call(b.api, PATH, other["token"], expected=403, **b.fields)
    await call(b.api, PATH, b.key, expected=403, **b.fields, node_id=b.node["id"])
    await call(b.api, PATH, b.key, expected=400, **dict(b.fields, profile_id=other["profile_id"]))
    b.qr.assert_awaited_once()
    assert not (await snapshot(b))["rooms"]


async def test_disabled_or_failed_qr_is_recoverable(binding):
    b = binding
    saved = b.store.cfg
    b.store.cfg = replace(saved, allow_ilink=False)
    assert not (await snapshot(b))["ilink_allowed"]
    await call(b.api, PATH, b.admin, expected=403, **b.fields)
    b.qr.assert_not_awaited()
    b.store.cfg = saved
    b.qr.side_effect = ILinkError("network")
    await call(b.api, PATH, b.key, expected=502, **b.fields)
    assert not b.api.app[LOGINS].sessions
    b.qr.side_effect = None
    session = await call(b.api, PATH, b.admin, **b.fields, node_id=b.node["id"])
    await wait_status(b, PATH + "/" + session["id"], "confirmed", b.admin)
    assert (await snapshot(b))["rooms"][0]["node_id"] == b.node["id"]


async def test_reused_account_does_not_move_between_tenants_or_become_worktool(binding):
    b = binding
    await bind(b)
    other = await call(b.api, "/api/tenants", b.admin, name="另一方")
    fields = dict(
        tenant_id=other["id"], profile_id=other["profile_id"], name="另一个微信", bot_name="微信"
    )
    for confirmation in (replace(ACCOUNT, bot_id="bot-2"), replace(ACCOUNT, user_id="peer-2")):
        b.status.return_value = confirmation
        start = await call(b.api, PATH, other["token"], **fields)
        assert (await wait_status(b, PATH + "/" + start["id"], "failed", other["token"]))["error"]
    state = await call(b.api, "/api/state", other["token"], "GET")
    assert not state["channels"] and not state["rooms"]
    await call(b.api, b.disconnect, other["token"], expected=404)
    await call(b.api, PATH, other["token"], expected=404, channel_id=b.cid)
    await call(b.api, PATH, b.key, expected=409, channel_id=b.cid)
    await call(b.api, "/api/rotate/channels/" + b.cid, b.key, expected=404)
    await call(b.api, "/api/channels", b.key, expected=400, kind="ilink")
    await call(
        b.api,
        "/api/rooms",
        b.key,
        expected=400,
        channel_id=b.cid,
        profile_id=b.fields["profile_id"],
        group_name="一群",
    )
    assert len((await snapshot(b))["channels"]) == 1


async def test_private_ingestion_and_send_never_use_worktool_or_expose_identity(
    binding, monkeypatch
):
    b = binding
    await bind(b)
    await ingest(
        b,
        message("foreign", user_id="wrong-id"),
        message("wrong", to_user_id="wrong-target"),
        message(),
        message(),
        message("next", "谢谢", "latest-context", to_user_id=""),
    )
    await ingest(b, message(), cursor="")
    a = await account(b)
    assert b.store.unseal(a["cursor_secret"]) == "private-cursor" and a["status"] == "online"
    key, job = await begin(b)
    assert job["profile"]["channel"] == "ilink" and job["live"]
    assert [m["body"] for m in job["messages"]] == ["在吗", "谢谢"]
    assert all(m["kind"] == "direct" for m in job["messages"])
    note = job["messages"][0]["seq"]
    await call(
        b.api,
        "/runtime/tools/room_send",
        key,
        expected=400,
        run_id=job["run_id"],
        arguments={"text": "hi", "reply_to": note, "mention": True},
    )
    first = await reply(b, key, job)
    assert first["state"] == "queued" and (await reply(b, key, job))["duplicate"]
    await finish(b, key, job)
    wt = AsyncMock()
    monkeypatch.setattr(inbox.WorkTool, "send", wt)
    await asyncio.gather(inbox.dispatch(b.store), inbox.dispatch(b.store))
    b.send.assert_awaited_once_with(
        ACCOUNT.token, ACCOUNT.user_id, "latest-context", "这里是回复", first["id"]
    )
    async with b.store.db.connection() as c:
        await c.execute("UPDATE replies SET created=0,changed=0")
    await inbox.dispatch(b.store)
    wt.assert_not_awaited()
    history = await call(b.api, b.room + "/history", b.key, "GET")
    state = await snapshot(b)
    assert history["replies"][0]["state"] == "accepted"
    assert state["rooms"][0]["received"] == 2
    for secret in (
        ACCOUNT.token,
        ACCOUNT.bot_id,
        ACCOUNT.user_id,
        "reply-secret",
        "latest-context",
        "private-cursor",
    ):
        assert secret not in str((history, job, state))


async def test_protect_preview_backlog_and_internal_wakes(binding):
    b = binding
    await bind(b, live=False)
    await ingest(b, message("early"))
    await call(b.api, b.room, b.admin, "PATCH", live=True)
    await ingest(b, message("new"))
    key, job = await begin(b)
    assert not job["live"] and len(job["messages"]) == 1
    assert (await reply(b, key, job))["state"] == "preview"
    await finish(b, key, job)
    key, job = await begin(b)
    assert job["live"] and len(job["messages"]) == 1
    await finish(b, key, job)
    await call(b.api, b.room + "/note", b.key, text="内部提醒")
    async with b.store.db.connection() as c:
        await c.execute("UPDATE rooms SET wake_at=1,wake_note='到时间了'")
    key, job = await begin(b)
    assert {m["kind"] for m in job["messages"]} == {"note", "reminder"}
    assert not job["live"] and (await reply(b, key, job))["state"] == "preview"
    await inbox.dispatch(b.store)
    b.send.assert_not_awaited()


@pytest.mark.parametrize(
    "field", ["missing", "stale", "future", "expired-on-queue", "expired-on-run"]
)
async def test_unusable_context_cannot_send(binding, field):
    b = binding
    await bind(b)
    m = message("late")
    if field == "missing":
        m = replace(m, context_token="")
    elif field == "stale":
        m = replace(m, created_ms=(now() - 90) * 1000)
    elif field == "future":
        m = replace(m, created_ms=(now() + 3600) * 1000)
    await ingest(b, m)
    if field == "expired-on-run":
        async with b.store.db.connection() as c:
            await c.execute("UPDATE ilink_contexts SET expires=1")
    key, job = await begin(b)
    assert job["live"] == (field == "expired-on-queue")
    await reply(b, key, job)
    async with b.store.db.connection() as c:
        await c.execute("UPDATE ilink_contexts SET expires=1")
    await inbox.dispatch(b.store)
    b.send.assert_not_awaited()


@pytest.mark.parametrize(
    ("reason", "expected"),
    [
        ("rejected", "failed"),
        ("timeout", "unknown"),
        ("protocol", "unknown"),
        ("expired", "failed"),
    ],
)
async def test_no_blind_retries_and_invalid_login_is_revoked(binding, reason, expected):
    b = binding
    await bind(b)
    await ingest(b, message())
    key, job = await begin(b)
    await reply(b, key, job)
    b.send.side_effect = ILinkError(reason)
    await inbox.dispatch(b.store)
    await inbox.dispatch(b.store)
    b.send.assert_awaited_once()
    h = await call(b.api, b.room + "/history", b.key, "GET")
    assert h["replies"][0]["state"] == expected
    state = await snapshot(b)
    assert state["channels"][0]["error"]
    if reason == "expired":
        assert (await account(b))["credentials"] is None
        assert not state["rooms"][0]["enabled"] and not state["rooms"][0]["live"]
        await call(b.api, "/runtime/claim", key, expected=403)


async def test_disconnect_stops_late_polls_and_rebind_requires_same_owner(binding):
    b = binding
    await bind(b)
    await ingest(b, message())
    key, job = await begin(b)
    await reply(b, key, job)
    await call(b.api, b.disconnect, b.key)
    a = await account(b)
    assert a["status"] == "disconnected" and not a["credentials"] and not a["cursor_secret"]
    state = await snapshot(b)
    assert not state["rooms"][0]["enabled"] and not state["rooms"][0]["live"]
    await call(b.api, b.room, b.admin, "PATCH", 409, enabled=True)
    await call(b.api, "/runtime/claim", key, expected=403)
    await inbox.dispatch(b.store)
    b.send.assert_not_awaited()
    assert not await ingest(b, message("late"))
    b.status.return_value = replace(ACCOUNT, user_id="another-owner")
    first = await call(b.api, PATH, b.key, channel_id=b.cid)
    await wait_status(b, PATH + "/" + first["id"], "failed")
    b.status.return_value = replace(ACCOUNT, token="new-credential")
    second = await call(b.api, PATH, b.key, channel_id=b.cid)
    connected = await wait_status(b, PATH + "/" + second["id"], "confirmed")
    assert connected["channel_id"] == b.cid and connected["room_id"] == b.rid
    assert not await ingest(b, message("late"))
    assert not await ilink.deactivate(b.store, b.cid, revision=1)
    room = (await snapshot(b))["rooms"][0]
    assert not room["live"] and not room["enabled"] and room["thread_id"] == "my-private-thread"
    assert (await account(b))["revision"] == 3
    async with b.store.db.connection() as c:
        assert not await one(c, "SELECT 1 FROM ilink_contexts")


async def test_restart_from_cursor_and_stop_on_expiry(binding, monkeypatch):
    b = binding
    await bind(b)
    await ingest(b, message(), cursor="saved")
    updates = AsyncMock(
        side_effect=[
            ILinkError("timeout"),
            Updates("", [message()], 15000),
            Updates("advanced", [message("followup")], 35000),
            ILinkError("expired", -14),
        ]
    )
    monkeypatch.setattr(ILink, "updates", updates)
    await ilink.poll(b.store, b.store.public_client, b.cid, 1)
    assert [c.args[1] for c in updates.call_args_list] == ["saved", "saved", "saved", "advanced"]
    assert updates.call_args_list[2].args[2] == 15000
    assert (await account(b))["status"] == "expired"
    assert (await snapshot(b))["rooms"][0]["received"] == 2


async def test_pin_timeout_does_not_automatically_resubmit_or_lose_rotation(binding):
    b = binding
    b.status.side_effect = [
        Login("need_verifycode", BASE_URL),
        ILinkError("network"),
        Login("need_verifycode", BASE_URL),
        ACCOUNT,
    ]
    start = await call(b.api, PATH, b.key, **b.fields)
    path = PATH + "/" + start["id"]
    await wait_status(b, path, "need_verifycode")
    await call(b.api, path + "/verify", b.key, code="001")
    await wait_status(b, path, "need_verifycode")
    assert [x.args[1] for x in b.status.call_args_list] == [None, "001", None]
    # If the initiating key is rotated, a late confirmation is no longer authorized.
    pending = b.api.app[LOGINS].sessions[start["id"]]
    await call(b.api, "/api/rotate/tenants/" + b.tenant["id"], b.admin)
    assert not pending.pin.done()
    pending.pin.set_result("002")
    await pending.task
    assert pending.status == "failed"
    assert not (await call(b.api, "/api/state", b.admin, "GET"))["channels"]


async def test_direct_skill_name_is_reserved_only_for_private_sessions(binding, tmp_path):
    from runtime.codex import Codex

    b = binding
    content = "---\nname: weixin-direct\ndescription: 之前安装的摄影资料。\n---\n摄影手册"
    sid = (await call(b.api, "/api/skills", b.key, content=content))["id"]
    profile_path = "/api/profiles/" + b.tenant["profile_id"]
    await call(b.api, profile_path, b.key, "PATCH", skill_ids=[sid])
    await call(b.api, PATH, b.key, expected=400, **b.fields)
    b.qr.assert_not_called()
    await call(b.api, profile_path, b.key, "PATCH", skill_ids=[])
    await bind(b, enable=False)
    await call(b.api, profile_path, b.key, "PATCH", 400, skill_ids=[sid])
    runtime = Codex(tmp_path, "http://localhost", "test-only")
    profile = dict(
        model="local-only",
        skill="",
        skills=[dict(name="weixin-direct", content=content, documents=[])],
    )
    runtime.prepare(profile)
    runtime.prepare(profile)
    path = runtime.workspace / ".agents/skills/weixin-direct/SKILL.md"
    assert path.read_text() == content
    runtime.prepare(dict(profile, skills=[]))
    assert not path.exists()


async def queue_two_accounts(b, *, separate_tenants=False):
    await bind(b)
    second = replace(
        ACCOUNT, user_id="other@im.wechat", bot_id="bot-b@im.bot", token="second-token"
    )
    b.status.return_value = second
    fields = dict(b.fields, name="另一个连接", node_id=b.node["id"])
    if separate_tenants:
        tenant = await call(b.api, "/api/tenants", b.admin, name="第二租户", model_key="local-two")
        fields.update(tenant_id=tenant["id"], profile_id=tenant["profile_id"])
    start = await call(b.api, PATH, b.admin, **fields)
    other = await wait_status(b, PATH + "/" + start["id"], "confirmed", b.admin)
    await call(b.api, "/api/rooms/" + other["room_id"], b.admin, "PATCH", enabled=True, live=True)
    a = message(mid="same", text="只在第一条连接可见")
    z = replace(
        a,
        user_id=second.user_id,
        to_user_id=second.bot_id,
        context_token="other-context",
        text="只在第二条连接可见",
    )
    await ingest(b, a, z)
    await ilink.ingest(
        b.store,
        other["channel_id"],
        1,
        Updates("two", [a, z], 35000),
        dict(user_id=second.user_id, bot_id=second.bot_id),
    )
    desired = (await call(b.api, "/node/sync", b.node["token"]))["desired"]
    assert {r["id"] for r in desired} == {b.rid, other["room_id"]}
    for r in sorted(desired, key=lambda r: r["id"] != b.rid):
        key = r["token"]
        job = await call(b.api, "/runtime/claim", key)
        m = a if r["id"] == b.rid else z
        assert [x["body"] for x in job["messages"]] == [m.text]
        await call(
            b.api, "/runtime/heartbeat", key, run_id=job["run_id"], thread_id="thread-" + r["id"]
        )
        await reply(b, key, job)
        await finish(b, key, job)
    return a, second, z


async def test_two_private_inboxes_send_only_to_their_own_bound_account(binding):
    b = binding
    a, second, z = await queue_two_accounts(b)
    await asyncio.gather(inbox.dispatch(b.store), inbox.dispatch(b.store))
    assert {tuple(entry.args[:3]) for entry in b.send.await_args_list} == {
        (ACCOUNT.token, a.user_id, a.context_token),
        (second.token, z.user_id, z.context_token),
    }


async def test_slow_login_does_not_block_another_tenant_or_reorder_its_own_replies(
    binding, monkeypatch
):
    b = binding
    a, _, z = await queue_two_accounts(b, separate_tenants=True)
    await ingest(b, message(mid="follow", context="next-context"))
    key, job = await begin(b)
    await reply(b, key, job)
    await finish(b, key, job)
    slow, other, release, last = (asyncio.Event() for _ in range(4))

    async def send(token, peer, context, body, reply_id):
        if context == a.context_token:
            slow.set()
            await release.wait()
            raise ILinkError("timeout")
        if context == z.context_token:
            other.set()
        if context == "next-context":
            last.set()

    b.send.side_effect = send
    monkeypatch.setattr(inbox, "DISPATCH_INTERVAL", 0.01)
    task = asyncio.create_task(inbox.worker(b.store))
    try:
        async with asyncio.timeout(4):
            await slow.wait()
            await other.wait()
            assert not last.is_set()
            release.set()
            await last.wait()
            while True:
                history = await call(b.api, b.room + "/history", b.key, "GET")
                if [r["state"] for r in history["replies"]] == ["unknown", "accepted"]:
                    break
                await asyncio.sleep(0.01)
            assert [entry.args[2] for entry in b.send.await_args_list] == [
                a.context_token,
                z.context_token,
                "next-context",
            ]
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
