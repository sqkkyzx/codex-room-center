"""Nodes pull desired state. Never accept image, command, volume or socket paths remotely."""

import re

from aiohttp import web

from .core import STORE, body, digest, now, one, rows, token

routes = web.RouteTableDef()


@routes.post("/node/sync")
async def sync(req):
    s = req.app[STORE]
    data = await body(req)
    key = digest(token(req))
    current = data.get("rooms", {})
    states = {"pending", "starting", "running", "stopped", "failed"}
    if (
        not isinstance(current, dict)
        or len(current) > 10000
        or any(
            not re.fullmatch(r"[0-9a-f-]{36}", k) or not isinstance(v, str) or v not in states
            for k, v in current.items()
        )
    ):
        raise web.HTTPBadRequest()
    stamp = now()
    async with s.db.connection() as c:
        node = await one(
            c,
            """UPDATE nodes SET seen=%s,online_count=%s,error=%s
              WHERE key_hash=%s RETURNING id,capacity""",
            (
                stamp,
                sum(x == "running" for x in current.values()),
                "engine_unavailable" if data.get("error") else "",
                key,
            ),
        )
        if not node:
            raise web.HTTPUnauthorized()
        nid = node["id"]
        if current:
            await c.execute(
                """UPDATE rooms SET node_state=u.status FROM
               unnest(%s::text[],%s::text[]) AS u(room,status) WHERE rooms.node_id=%s AND rooms.id=u.room
               AND rooms.node_state IS DISTINCT FROM u.status""",
                (list(current), list(current.values()), nid),
            )
        expired = await rows(
            c,
            """SELECT id,active_run FROM rooms WHERE node_id=%s
             AND active_run IS NOT NULL AND lease_until<%s FOR UPDATE""",
            (nid, stamp),
        )
        for job in expired:
            await c.execute(
                "UPDATE runs SET state='expired',finished=%s WHERE id=%s",
                (stamp, job["active_run"]),
            )
            await c.execute(
                """UPDATE rooms SET fault='lease_expired',active_run=NULL,
                generation=generation+1 WHERE id=%s""",
                (job["id"],),
            )
        desired = await rows(
            c,
            """WITH work AS (SELECT id,thread_id,generation,node_id,mode,
             last_event,active_run,agent_seen,wake_at,
             EXISTS(SELECT 1 FROM messages m WHERE m.room_id=r.id AND m.seq>r.cursor_seq) AS waiting
             FROM rooms r WHERE node_id=%s AND enabled AND fault='')
             SELECT * FROM work WHERE active_run IS NOT NULL OR mode='always' OR waiting OR wake_at<=%s
              OR last_event>=%s
             ORDER BY (active_run IS NOT NULL) DESC, (waiting OR coalesce(wake_at<=%s,false)) DESC,
                last_event ASC,id LIMIT %s""",
            (nid, stamp, stamp - s.cfg.idle_seconds, stamp, node["capacity"]),
        )
        result = [
            {"id": room["id"], "generation": room["generation"], "token": s.room_token(room)}
            for room in desired
        ]
    return web.json_response({"node": nid, "desired": result})
