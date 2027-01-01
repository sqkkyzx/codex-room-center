"""One leased batch per room, one outbound intent per batch. All identity is server-derived."""

import json
import re

import aiohttp
from aiohttp import web

from .core import STORE, body, now, number, one, rows, string, uid

routes = web.RouteTableDef()


def active(r, data):
    if not r["active_run"] or data.get("run_id") != r["active_run"] or r["lease_until"] < now():
        raise web.HTTPConflict(text="处理权已过期")


async def chat_log(c, room_id, limit):
    return await rows(
        c,
        """SELECT * FROM (
        SELECT sender,body,kind,received AS stamp,mentioned,media_type FROM messages WHERE room_id=%s
        UNION ALL SELECT '我',body,'outbound',created,false,1 FROM replies
        WHERE room_id=%s AND state IN ('accepted','succeeded')
        ) t ORDER BY stamp DESC LIMIT %s""",
        (room_id, room_id, limit),
    )


@routes.post("/runtime/claim")
async def claim(req):
    s = req.app[STORE]
    async with s.db.connection() as c:
        r = await s.room(req, c)
        stamp = now()
        if r["active_run"]:
            return web.json_response({"wait": 5})
        if r["agent_seen"] < stamp - 10:
            await c.execute("UPDATE rooms SET agent_seen=%s WHERE id=%s", (stamp, r["id"]))
        if r["wake_at"] and r["wake_at"] <= stamp:
            await c.execute(
                """INSERT INTO messages(room_id,kind,sender,body,mentioned,received)
                      VALUES(%s,'reminder','定时提醒',%s,false,%s)""",
                (r["id"], r["wake_note"], stamp),
            )
            await c.execute(
                "UPDATE rooms SET wake_at=NULL,wake_note=NULL,last_event=%s WHERE id=%s",
                (stamp, r["id"]),
            )
        events = await rows(
            c,
            """SELECT seq,kind,body,sender,mentioned,media_type,received FROM messages
                    WHERE room_id=%s AND seq>%s ORDER BY seq LIMIT 25""",
            (r["id"], r["cursor_seq"]),
        )
        if not events:
            return web.json_response({"wait": 2})
        # Never split one message across turns. Keep giant callback batches bounded.
        batch = []
        total = 0
        live_enabled = s.cfg.live and r["live"]
        can_send = live_enabled and events[0]["seq"] > r["live_after_seq"]
        for event in events:
            if live_enabled and (event["seq"] > r["live_after_seq"]) != can_send:
                break
            size = len(event["body"].encode())
            if batch and size + total > 48000:
                break
            batch.append(event)
            total += size
        run = uid()
        await c.execute(
            """INSERT INTO runs(id,room_id,first_seq,last_seq,state,started,live)
                  VALUES(%s,%s,%s,%s,'running',%s,%s)""",
            (run, r["id"], batch[0]["seq"], batch[-1]["seq"], stamp, can_send),
        )
        await c.execute(
            "UPDATE rooms SET active_run=%s,lease_until=%s,agent_seen=%s WHERE id=%s",
            (run, stamp + s.cfg.lease_seconds, stamp, r["id"]),
        )
        profile = await one(
            c, "SELECT model,instructions,skill FROM profiles WHERE id=%s", (r["profile_id"],)
        )
        return web.json_response(
            dict(
                run_id=run,
                thread_id=r["thread_id"],
                messages=batch,
                profile=profile,
                live=can_send,
                group=r["group_name"],
            )
        )


@routes.post("/runtime/heartbeat")
async def heartbeat(req):
    s = req.app[STORE]
    data = await body(req)
    async with s.db.connection() as c:
        r = await s.room(req, c)
        active(r, data)
        thread = string(data, "thread_id", 100, True) or None
        if thread and (
            not re.fullmatch(r"[a-zA-Z0-9_-]+", thread) or r["thread_id"] not in (None, thread)
        ):
            raise web.HTTPConflict(text="会话 ID 不匹配")
        await c.execute(
            """UPDATE rooms SET agent_seen=%s,lease_until=%s,
                thread_id=coalesce(thread_id,%s) WHERE id=%s""",
            (now(), now() + s.cfg.lease_seconds, thread, r["id"]),
        )
    return web.json_response({"ok": True})


@routes.post("/runtime/finish")
async def finish(req):
    s = req.app[STORE]
    data = await body(req)
    async with s.db.connection() as c:
        r = await s.room(req, c)
        active(r, data)
        outcome = data.get("outcome")
        if outcome not in (
            "completed",
            "codex_failed",
            "timed_out",
            "resume_failed",
            "transport_failed",
        ):
            raise web.HTTPBadRequest()
        ok = outcome == "completed"
        if ok and not r["thread_id"]:
            raise web.HTTPConflict(text="尚未绑定会话")
        result = await one(
            c,
            """UPDATE runs SET state=%s,finished=%s,tokens=%s WHERE id=%s
               RETURNING last_seq""",
            (outcome, now(), number(data, "tokens", 0, 1000000000), r["active_run"]),
        )
        await c.execute(
            """UPDATE rooms SET cursor_seq=%s,active_run=NULL,lease_until=0,
             agent_seen=%s,fault=%s WHERE id=%s""",
            (result["last_seq"] if ok else r["cursor_seq"], now(), "" if ok else outcome, r["id"]),
        )
    return web.json_response({"ok": True})


@routes.post("/runtime/tools/{tool}")
async def tools(req):
    s = req.app[STORE]
    data = await body(req)
    async with s.db.connection() as c:
        r = await s.room(req, c)
        active(r, data)
        tool = req.match_info["tool"]
        args = data.get("arguments", {})
        keys = {
            "room_send": {"text"},
            "room_history": {"limit"},
            "room_remind": {"seconds", "note"},
        }
        if tool not in keys or not isinstance(args, dict) or set(args) - keys[tool]:
            raise web.HTTPBadRequest(text="未知工具或参数")
        if tool == "room_history":
            log = await chat_log(c, r["id"], number(args, "limit", 1, 40, 15))
            return web.json_response({"messages": log[::-1]})
        if tool == "room_remind":
            # One outstanding wakeup. Don't allow the model to self-schedule forever.
            first = await one(
                c,
                """SELECT kind,j.live FROM messages m JOIN runs j ON j.first_seq=m.seq
                            WHERE j.id=%s""",
                (r["active_run"],),
            )
            if r["live"] and not first["live"]:
                return web.json_response({"error": "历史预览消息不允许安排实发提醒"})
            if first["kind"] == "reminder":
                return web.json_response({"error": "提醒不能递归设置"})
            wake = now() + number(args, "seconds", 60, 86400)
            await c.execute(
                "UPDATE rooms SET wake_at=%s,wake_note=%s WHERE id=%s",
                (wake, string(args, "note", 300), r["id"]),
            )
            return web.json_response({"wake_at": wake})
        text = string(args, "text", 1800)
        if not r["thread_id"] or len(text.encode()) > 3600 or "@所有人" in text:
            raise web.HTTPBadRequest(text="会话未就绪或文本超出范围")
        run = await one(c, "SELECT first_seq,live FROM runs WHERE id=%s", (r["active_run"],))
        prior = await one(
            c,
            "SELECT id,state FROM replies WHERE room_id=%s AND anchor=%s",
            (r["id"], run["first_seq"]),
        )
        if prior:
            return web.json_response({**prior, "duplicate": True})
        state = "queued" if s.cfg.live and r["live"] and run["live"] else "preview"
        rid = uid()
        await c.execute(
            """INSERT INTO replies(id,room_id,run_id,anchor,body,state,created,changed,generation)
             VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (
                rid,
                r["id"],
                r["active_run"],
                run["first_seq"],
                text,
                state,
                now(),
                now(),
                r["generation"],
            ),
        )
    return web.json_response({"id": rid, "state": state})


@routes.post("/runtime/v1/responses")
async def responses(req):
    """Forward a Codex Responses stream without giving the container a tenant's API key."""
    s = req.app[STORE]
    data = await body(req)
    # Never proxy arbitrary URLs, headers, stored responses or tools hosted elsewhere.
    if data.get("stream") is not True or any(
        k in data for k in ("conversation", "previous_response_id", "background")
    ):
        raise web.HTTPBadRequest()
    if not isinstance(data.get("tools", []), list) or any(
        not isinstance(t, dict)
        or t.get("type") in ("mcp", "computer_use_preview", "computer", "code_interpreter")
        for t in data.get("tools", [])
    ):
        raise web.HTTPBadRequest()
    async with s.db.connection() as c:
        r = await s.room(req, c)
        if not r["active_run"] or r["lease_until"] < now():
            raise web.HTTPConflict(text="当前没有活跃任务")
        cfg = await one(
            c,
            """SELECT p.model,t.model_secret,t.request_limit FROM profiles p
                JOIN tenants t ON p.tenant_id=t.id WHERE p.id=%s""",
            (r["profile_id"],),
        )
        if not cfg["model_secret"] or data.get("model") != cfg["model"]:
            raise web.HTTPForbidden()
        key = s.unseal(cfg["model_secret"])
        # Count forwarded requests atomically across all rooms of this tenant.
        cap = cfg["request_limit"]
        counter = await one(
            c,
            """INSERT INTO model_usage(tenant_id,utc_day,requests) VALUES(%s,%s,1)
            ON CONFLICT (tenant_id,utc_day) DO UPDATE SET requests=model_usage.requests+1
            WHERE %s=0 OR model_usage.requests<%s RETURNING requests""",
            (r["tenant_id"], now() // 86400, cap, cap),
        )
        if counter is None:
            await c.execute(
                "UPDATE runs SET state='quota_exceeded',finished=%s WHERE id=%s",
                (now(), r["active_run"]),
            )
            await c.execute(
                """UPDATE rooms SET fault='quota_exceeded',lease_until=0,active_run=NULL,
               generation=generation+1 WHERE id=%s""",
                (r["id"],),
            )
            return web.json_response({"error": "tenant daily request limit reached"}, status=429)
    data["store"] = False
    try:
        async with s.client.post(
            s.cfg.responses,
            headers={
                "Authorization": "Bearer " + key,
                "Content-Type": "application/json",
                "Accept": "text/event-stream",
            },
            data=json.dumps(data, ensure_ascii=False).encode(),
            allow_redirects=False,
            timeout=aiohttp.ClientTimeout(total=240),
        ) as upstream:
            if upstream.status != 200 or upstream.content_type != "text/event-stream":
                raise web.HTTPBadGateway(text="模型服务未正常返回")
            response = web.StreamResponse(
                headers={
                    "Content-Type": "text/event-stream",
                    "Cache-Control": "no-store",
                    "X-Accel-Buffering": "no",
                }
            )
            await response.prepare(req)
            async for block in upstream.content.iter_any():
                await response.write(block)
            await response.write_eof()
            return response
    except (TimeoutError, aiohttp.ClientError) as exc:
        raise web.HTTPBadGateway(text="模型服务连接失败") from exc
