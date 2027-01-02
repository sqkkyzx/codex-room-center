"""iLink direct messages. Only Center can turn a private, live inbound into a reply."""

import asyncio
import json
import logging
import time

from .core import audit, digest, now, one, rows
from .ilink_api import ILink, ILinkError

# Local freshness policy, not a promise from the Weixin backend.
CONTEXT_SECONDS = 1800
POLL_INTERVAL = 2


async def deactivate(store, cid, *, revision, actor="center"):
    """Revoke a single login and outstanding work, without deleting the native thread."""
    expired = actor == "center"
    state = "expired" if expired else "disconnected"
    async with store.db.connection() as c:
        r = await one(
            c,
            """SELECT id,tenant_id FROM rooms WHERE channel_id=%s
            AND room_type=2 FOR UPDATE""",
            (cid,),
        )
        if not r:
            return False
        row = await one(
            c,
            """UPDATE ilink_accounts SET credentials=NULL,cursor_secret=NULL,
            status=%s,error=%s,send_error='',revision=revision+1,live_from_ms=0
            WHERE channel_id=%s AND revision=%s
            AND credentials IS NOT NULL RETURNING channel_id""",
            (state, "微信授权已失效，请重新扫码" if expired else "", cid, revision),
        )
        if not row:
            return False
        await c.execute(
            """UPDATE rooms SET enabled=false,live=false,active_run=NULL,
            lease_until=0,generation=generation+1,agent_seen=0,fault='',wake_at=NULL,wake_note=NULL
            WHERE id=%s""",
            (r["id"],),
        )
        await c.execute(
            """UPDATE runs SET state='cancelled',finished=%s
            WHERE room_id=%s AND state='running'""",
            (now(), r["id"]),
        )
        await c.execute(
            """UPDATE replies SET state='cancelled',changed=%s
            WHERE room_id=%s AND state='queued'""",
            (now(), r["id"]),
        )
        await c.execute(
            """DELETE FROM ilink_contexts a USING messages m
            WHERE a.seq=m.seq AND m.room_id=%s""",
            (r["id"],),
        )
        await audit(c, r["tenant_id"], actor, "ilink." + state, cid)
        return True


async def ingest(store, cid, revision, batch, account):
    """Persist messages and the cursor atomically. An old poll cannot cross a rebind."""
    stamp = now()
    async with store.db.connection() as c:
        room = await one(
            c,
            """SELECT id,live,enabled FROM rooms
            WHERE channel_id=%s AND room_type=2 FOR UPDATE""",
            (cid,),
        )
        current = await one(
            c,
            """SELECT live_from_ms FROM ilink_accounts
            WHERE channel_id=%s AND revision=%s AND credentials IS NOT NULL FOR UPDATE""",
            (cid, revision),
        )
        if not current or not room:
            return False
        inserted = False
        for m in batch.messages:
            if m.user_id != account["user_id"] or (
                m.to_user_id and m.to_user_id != account["bot_id"]
            ):
                continue
            record = await one(
                c,
                """INSERT INTO messages(room_id,kind,sender,body,mentioned,
                media_type,received,upstream_id) VALUES(%s,'direct','微信用户',%s,false,%s,%s,%s)
                ON CONFLICT(room_id,upstream_id) DO NOTHING RETURNING seq""",
                (
                    room["id"],
                    m.text,
                    m.kind,
                    stamp,
                    digest(account["bot_id"] + "\0" + m.message_id),
                ),
            )
            if not record:
                continue
            inserted = True
            # Delayed history predating a grant, reminders and notes have no live context.
            sent = m.created_ms // 1000
            if (
                m.context_token
                and store.cfg.live
                and room["enabled"]
                and room["live"]
                and 0 < current["live_from_ms"] <= m.created_ms
                and stamp - CONTEXT_SECONDS < sent <= stamp + 60
            ):
                await c.execute(
                    "INSERT INTO ilink_contexts(seq,secret,expires) VALUES(%s,%s,%s)",
                    (
                        record["seq"],
                        store.seal(m.context_token),
                        min(stamp, sent) + CONTEXT_SECONDS,
                    ),
                )
        if inserted:
            await c.execute("UPDATE rooms SET last_event=%s WHERE id=%s", (stamp, room["id"]))
            await c.execute("UPDATE channels SET last_event=%s WHERE id=%s", (stamp, cid))
        await c.execute(
            """UPDATE ilink_accounts SET status='online',last_sync=%s,error='',
             cursor_secret=coalesce(%s,cursor_secret) WHERE channel_id=%s""",
            (stamp, store.seal(batch.cursor) if batch.cursor else None, cid),
        )
        return True


async def poll(store, client, cid, revision):
    """One long poll at a time per binding. No open SQL transaction while waiting."""
    async with store.db.connection() as c:
        row = await one(
            c,
            """SELECT credentials,cursor_secret FROM ilink_accounts
            WHERE channel_id=%s AND revision=%s AND credentials IS NOT NULL""",
            (cid, revision),
        )
    if not row:
        return
    account = json.loads(store.unseal(row["credentials"]))
    api = ILink(client, account["base_url"])
    cursor = store.unseal(row["cursor_secret"]) if row["cursor_secret"] else ""
    try:
        await api.notify(account["token"], started=True)
        await receive(store, api, cid, revision, account, cursor)
    finally:
        # Never stop a later login. During shutdown the DB and the client are still open.
        async with store.db.connection() as c:
            current = await one(
                c, "SELECT revision,status FROM ilink_accounts WHERE channel_id=%s", (cid,)
            )
        if current and (
            current["revision"] == revision
            or (current["status"] == "disconnected" and current["revision"] == revision + 1)
        ):
            await api.notify(account["token"], started=False)


async def receive(store, api, cid, revision, account, cursor):
    timeout = 35000
    failures = 0
    while True:
        start = time.monotonic()
        try:
            batch = await api.updates(account["token"], cursor, timeout)
            if not await ingest(store, cid, revision, batch, account):
                return
            cursor, timeout = batch.cursor or cursor, batch.timeout_ms
            failures = 0
        except ILinkError as exc:
            if exc.code == "expired":
                await deactivate(store, cid, revision=revision)
                return
            if exc.code != "timeout":
                failures = min(6, failures + 1)
                async with store.db.connection() as c:
                    await c.execute(
                        """UPDATE ilink_accounts SET status='retrying',error=%s
                        WHERE channel_id=%s AND revision=%s""",
                        ("同步暂时失败，正在重试", cid, revision),
                    )
                await asyncio.sleep(min(60, 2**failures))
        # Avoid tight loops on an empty or prematurely terminated long poll.
        await asyncio.sleep(max(0, 0.5 - (time.monotonic() - start)))


async def monitor(store, client):
    tasks = {}
    cleanup = 0
    try:
        while True:
            try:
                async with store.db.connection() as c:
                    if now() >= cleanup:
                        await c.execute("DELETE FROM ilink_contexts WHERE expires<=%s", (now(),))
                        cleanup = now() + 60
                    active = await rows(
                        c,
                        """SELECT channel_id,revision FROM ilink_accounts
                        WHERE credentials IS NOT NULL""",
                    )
                wanted = {(row["channel_id"], row["revision"]) for row in active}
                for key, task in list(tasks.items()):
                    if key not in wanted and not task.done() and not task.cancelling():
                        task.cancel()
                    if task.done():
                        del tasks[key]
                        if not task.cancelled() and (error := task.exception()):
                            logging.error("iLink sync failed (%s)", type(error).__name__)
                            async with store.db.connection() as c:
                                await c.execute(
                                    """UPDATE ilink_accounts SET status='retrying',
                                    error='同步失败，请检查服务状态' WHERE channel_id=%s AND revision=%s""",
                                    key,
                                )
                # Drain the old binding's stop notification before starting the next one.
                # Other accounts must not have to wait for that HTTP request.
                running = {cid for cid, _ in tasks}
                for key in wanted - tasks.keys():
                    if key[0] not in running:
                        tasks[key] = asyncio.create_task(poll(store, client, *key))
            except Exception as exc:
                logging.error("iLink monitor failed (%s)", type(exc).__name__)
            await asyncio.sleep(POLL_INTERVAL)
    finally:
        for task in tasks.values():
            if not task.cancelling():
                task.cancel()
        await asyncio.gather(*tasks.values(), return_exceptions=True)


async def reply_context(c, rid, first, last):
    """At most one context, from the newest direct message of this exact batch."""
    return await one(
        c,
        """SELECT secret FROM ilink_contexts WHERE expires>%s AND seq=(
        SELECT max(seq) FROM messages WHERE room_id=%s AND kind='direct' AND seq BETWEEN %s AND %s)""",
        (now(), rid, first, last),
    )


async def submit(store, item):
    """Check the binding again immediately before sending. Never retry uncertain submissions."""
    if not store.cfg.allow_ilink:
        return "cancelled"
    async with store.db.connection() as c:
        row = await one(
            c,
            """SELECT a.credentials,a.revision,a.channel_id,j.first_seq,j.last_seq
             FROM rooms r JOIN ilink_accounts a ON a.channel_id=r.channel_id
             JOIN runs j ON j.room_id=r.id WHERE j.id=%s AND j.live AND j.room_id=%s
             AND r.generation=%s AND r.enabled AND r.live AND r.room_type=2
             AND j.first_seq>r.live_after_seq AND a.credentials IS NOT NULL""",
            (item["run_id"], item["room_id"], item["generation"]),
        )
        if not row:
            return "cancelled"
        ctx = await reply_context(c, item["room_id"], row["first_seq"], row["last_seq"])
        if not ctx:
            return "cancelled"
    account = json.loads(store.unseal(row["credentials"]))
    api = ILink(store.public_client, account["base_url"])
    cid, revision = row["channel_id"], row["revision"]
    try:
        await api.send(
            account["token"],
            account["user_id"],
            store.unseal(ctx["secret"]),
            item["body"],
            item["id"],
        )
        state, error = "accepted", ""
    except ILinkError as exc:
        if exc.code == "expired":
            await deactivate(store, cid, revision=revision)
            return "failed"
        if exc.code == "rejected":
            state, error = "failed", "微信拒绝本次回复，请在微信中重新发消息"
        else:
            state, error = "unknown", "微信发送结果未知，未自动重发"
    async with store.db.connection() as c:
        await c.execute(
            "UPDATE ilink_accounts SET send_error=%s WHERE channel_id=%s AND revision=%s",
            (error, cid, revision),
        )
    return state
