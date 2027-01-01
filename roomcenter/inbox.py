"""Message ingestion and asynchronous WorkTool result tracking."""

import asyncio

from aiohttp import web

from .core import STORE, body, digest, now, one
from .messages import parse
from .worktool import WorkTool, WorkToolError

routes = web.RouteTableDef()
ACK = {"code": 0, "message": "success"}


@routes.post("/hooks/worktool/{key}")
async def callback(req):
    s = req.app[STORE]
    try:
        async with asyncio.timeout(2.5):
            data = await body(req)
            message = parse(data)
            async with s.db.connection() as c:
                channel = await one(
                    c,
                    "SELECT id,bot_name FROM channels WHERE hook_hash=%s",
                    (digest(req.match_info["key"]),),
                )
                if not channel:
                    raise web.HTTPNotFound()
                if not message or message.sender.strip() == channel["bot_name"]:
                    return web.json_response(ACK)
                # Require the exact group pair. Renames and changed remarks fail closed.
                r = await one(
                    c,
                    """SELECT id FROM rooms WHERE channel_id=%s AND room_type=%s
                         AND group_name=%s AND remark=%s FOR UPDATE""",
                    (channel["id"], message.room_type, message.group_name, message.remark),
                )
                if not r:
                    return web.json_response(ACK)
                stamp = now()
                if (
                    not message.message_id
                    and s.cfg.dedup_seconds
                    and await one(
                        c,
                        """SELECT 1 FROM messages WHERE room_id=%s AND upstream_id IS NULL AND fingerprint=%s
                      AND received>=%s LIMIT 1""",
                        (r["id"], message.fingerprint, stamp - s.cfg.dedup_seconds),
                    )
                ):
                    return web.json_response(ACK)
                result = await one(
                    c,
                    """INSERT INTO messages(room_id,kind,sender,body,mentioned,
                    media_type,received,upstream_id,fingerprint) VALUES(%s,'group',%s,%s,%s,%s,%s,%s,%s)
                    ON CONFLICT(room_id,upstream_id) DO NOTHING RETURNING seq""",
                    (
                        r["id"],
                        message.sender,
                        message.text,
                        message.mentioned,
                        message.kind,
                        stamp,
                        message.message_id,
                        message.fingerprint,
                    ),
                )
                if result:
                    await c.execute("UPDATE rooms SET last_event=%s WHERE id=%s", (stamp, r["id"]))
                    await c.execute(
                        "UPDATE channels SET last_event=%s WHERE id=%s", (stamp, channel["id"])
                    )
    except TimeoutError as exc:
        raise web.HTTPServiceUnavailable(text="busy") from exc
    return web.json_response(ACK)


async def dispatch(store):
    """Claim at most one operation. Never retry a submission with an unclear result."""
    async with store.db.connection() as c:
        stamp = now()
        await c.execute(
            """UPDATE replies SET state='unknown',changed=%s WHERE
                (state='sending' AND changed<%s) OR (state='accepted' AND created<%s)""",
            (stamp, stamp - 90, stamp - 600),
        )
        item = await one(
            c,
            """SELECT b.*,r.enabled,r.live,r.generation AS current_gen,
                r.target,h.robot_secret FROM replies b JOIN rooms r ON b.room_id=r.id
                JOIN channels h ON r.channel_id=h.id
                WHERE b.state='queued' OR (b.state='accepted' AND b.command_id IS NOT NULL
                AND b.changed<=%s AND b.tries<10) ORDER BY b.changed,b.id
                LIMIT 1 FOR UPDATE OF b SKIP LOCKED""",
            (stamp - 5,),
        )
        if not item:
            return
        sending = item["state"] == "queued"
        if sending and (
            not store.cfg.live
            or not item["live"]
            or not item["enabled"]
            or item["generation"] != item["current_gen"]
            or item["created"] < stamp - 120
        ):
            await c.execute(
                "UPDATE replies SET state='cancelled',changed=%s WHERE id=%s", (stamp, item["id"])
            )
            return
        await c.execute(
            "UPDATE replies SET state=%s,changed=%s,tries=tries+1 WHERE id=%s",
            ("sending" if sending else "accepted", stamp, item["id"]),
        )
    wt = WorkTool(store.client, store.cfg.worktool, store.unseal(item["robot_secret"]))
    command = item["command_id"]
    try:
        if sending:
            command = await wt.send(
                item["target"],
                item["body"],
                **({"mention": item["mention"]} if item["mention"] else {}),
            )
            state = "accepted" if command else "unknown"
        else:
            status = await wt.status(command)
            state = status if status != "pending" else "accepted"
    except WorkToolError:
        state = "unknown" if sending else "accepted"
    async with store.db.connection() as c:
        await c.execute(
            """UPDATE replies SET state=%s,command_id=%s,changed=%s
            WHERE id=%s AND state IN ('accepted','sending')""",
            (state, command, now(), item["id"]),
        )


async def worker(store):
    from .conversation import TTL

    next_cleanup = 0
    while True:
        try:
            if now() >= next_cleanup:
                async with store.db.connection() as c:
                    await c.execute("DELETE FROM preferences WHERE changed<=%s", (now() - TTL,))
                next_cleanup = now() + 3600
            await dispatch(store)
        except Exception as exc:
            # Never propagate an upstream URL or a key into logs.
            print("outbox:", type(exc).__name__, flush=True)
        await asyncio.sleep(1.2)
