"""Tenant-scoped console API. One-time credentials never appear in listings."""

import time

from aiohttp import web

from . import providers, skills
from .core import STORE, audit, body, digest, flag, issue, now, number, one, rows, string, uid
from .settings import admin_only, lock_tenant, name, owner, refresh_rooms, tenant_exists, tenant_id

routes = web.RouteTableDef()


@routes.get("/api/state")
async def state(req):
    s = req.app[STORE]
    async with s.db.connection() as c:
        principal = await s.principal(req, c)
        tid = tenant_id(principal, req.query)
        param = (tid, tid)
        tenants = await rows(
            c,
            """SELECT t.id,t.name,t.created,EXISTS(SELECT 1 FROM providers a
                WHERE a.tenant_id=t.id AND a.is_default AND a.secret IS NOT NULL) AS model_ready,
              t.request_limit,coalesce(u.requests,0) AS requests FROM tenants t LEFT JOIN model_usage u
              ON u.tenant_id=t.id AND u.utc_day=%s
            WHERE %s::text IS NULL OR t.id=%s ORDER BY created,id""",
            (now() // 86400, *param),
        )
        channels = await rows(
            c,
            """SELECT h.id,h.name,h.tenant_id,h.bot_name,h.last_event,h.kind,
               coalesce(a.status,'ready') AS status, coalesce(a.last_sync,0) AS last_sync,
               coalesce(nullif(a.error,''),a.send_error,'') AS error, r.id AS room_id
               FROM channels h LEFT JOIN ilink_accounts a ON a.channel_id=h.id
               LEFT JOIN rooms r ON r.channel_id=h.id AND r.room_type=2
               WHERE %s::text IS NULL OR h.tenant_id=%s ORDER BY h.id""",
            param,
        )
        profiles = await rows(
            c,
            """SELECT p.id,p.name,p.tenant_id,p.model,p.instructions,p.skill,p.identity_text,p.provider_id,
               p.speed,p.effort,ARRAY(SELECT ps.skill_id FROM profile_skills ps
               WHERE ps.profile_id=p.id ORDER BY ps.position) AS skill_ids FROM profiles p
            WHERE %s::text IS NULL OR p.tenant_id=%s ORDER BY p.id""",
            param,
        )
        sources = await rows(
            c,
            """SELECT id,tenant_id,name,base_url,model,speed,effort,is_default,
               secret IS NOT NULL AS ready FROM providers
            WHERE %s::text IS NULL OR tenant_id=%s ORDER BY tenant_id,is_default DESC,id""",
            param,
        )
        library = await rows(
            c,
            """SELECT id,tenant_id,name,description,
               ARRAY(SELECT jsonb_object_keys(docs)) AS documents FROM skills
            WHERE %s::text IS NULL OR tenant_id=%s ORDER BY tenant_id,name""",
            param,
        )
        rooms = await rows(
            c,
            """SELECT r.*,
           (SELECT count(*) FROM messages m WHERE m.room_id=r.id AND m.seq>r.cursor_seq) AS pending,
           (SELECT count(*) FROM messages m WHERE m.room_id=r.id AND m.received>=%s
               AND m.kind IN ('group','direct')) AS received,
           (SELECT count(*) FROM replies b WHERE b.room_id=r.id AND b.created>=%s
              AND b.state IN ('succeeded','accepted','preview')) AS replied,
           (SELECT coalesce(sum(tokens),0)::bigint FROM runs j WHERE j.room_id=r.id AND j.started>=%s) AS tokens
           FROM rooms r WHERE %s::text IS NULL OR r.tenant_id=%s ORDER BY last_event DESC,r.id""",
            (now() - 86400,) * 3 + param,
        )
        stamp = now()
        start = stamp - 86400
        activity = await rows(
            c,
            """WITH events AS (
             SELECT m.received AS ts,1 AS inbound,0 AS outbound FROM messages m
                 JOIN rooms r ON r.id=m.room_id WHERE m.received>=%s AND m.kind IN ('group','direct')
                 AND (%s::text IS NULL OR r.tenant_id=%s)
             UNION ALL
             SELECT b.created,0,1 FROM replies b JOIN rooms r ON r.id=b.room_id
                 WHERE b.created>=%s AND b.state IN ('preview','accepted','succeeded')
                 AND (%s::text IS NULL OR r.tenant_id=%s)
             ) SELECT least(23,greatest(0,(ts-%s)/3600)) AS bucket,
               sum(inbound) AS inbound,sum(outbound) AS outbound FROM events GROUP BY 1
             ORDER BY 1""",
            (start, *param, start, *param, start),
        )
        nodes = (
            await rows(c, "SELECT id,name,seen,capacity,online_count,error FROM nodes ORDER BY id")
            if not principal
            else []
        )
        system = await one(
            c,
            """SELECT name,base_url,model,speed,effort,enabled,tenant_access,request_limit,
            CASE WHEN utc_day=%s THEN requests ELSE 0 END AS requests FROM system_model WHERE id=1""",
            (now() // 86400,),
        )
        allow_draft = bool(
            system and system["enabled"] and (not principal or system["tenant_access"])
        )
        log = await rows(
            c,
            """SELECT tenant_id,actor,action,subject,created FROM audit
             WHERE %s::text IS NULL OR tenant_id=%s ORDER BY seq DESC LIMIT 50""",
            param,
        )
    return web.json_response(
        dict(
            admin=not principal,
            live_allowed=s.cfg.live,
            ilink_allowed=s.cfg.allow_ilink,
            tenants=tenants,
            channels=channels,
            nodes=nodes,
            rooms=rooms,
            profiles=profiles,
            providers=sources,
            skills=library,
            model_listing=s.cfg.allow_console_models,
            system_model=system if not principal else None,
            draft_enabled=allow_draft and s.cfg.allow_console_models,
            audit=log,
            server_time=stamp,
            activity=activity,
        )
    )


@routes.post("/api/tenants")
async def make_tenant(req):
    s = req.app[STORE]
    data = await body(req)
    async with s.db.connection() as c:
        admin_only(await s.principal(req, c))
        tid, key = uid(), issue()
        await c.execute(
            "INSERT INTO tenants(id,name,key_hash,created) VALUES(%s,%s,%s,%s)",
            (tid, name(data, "name"), digest(key), now()),
        )
        if providers.api_key(data):
            await providers.save(
                c,
                s,
                tid,
                {
                    **data,
                    "name": data.get("provider_name", "OpenAI"),
                    "model": data.get("model", "gpt-5.4"),
                },
                None,
            )
        pid = uid()
        await c.execute(
            """INSERT INTO profiles(id,tenant_id,name,model,instructions,skill,identity_text)
                      VALUES(%s,%s,%s,'',%s,'',%s)""",
            (
                pid,
                tid,
                "群聊助手",
                "先听懂谁在跟谁聊，再挑自己想接的那一句。可以插话、接梗，也可以一直潜水。用自然简短的中文。",
                "你是这个群的长期 AI 群友。随和，有好奇心，偶尔幽默。别抢话，也不用每件事都给建议。",
            ),
        )
        await audit(c, tid, "admin", "tenant.created", tid)
    return web.json_response(dict(id=tid, token=key, profile_id=pid), status=201)


@routes.post("/api/nodes")
async def make_node(req):
    s = req.app[STORE]
    data = await body(req)
    async with s.db.connection() as c:
        admin_only(await s.principal(req, c))
        nid, key = uid(), issue()
        await c.execute(
            "INSERT INTO nodes(id,name,key_hash,capacity) VALUES(%s,%s,%s,%s)",
            (nid, name(data, "name"), digest(key), number(data, "capacity", 1, 500, 16)),
        )
        await audit(c, None, "admin", "node.created", nid)
    return web.json_response(dict(id=nid, token=key), status=201)


@routes.post("/api/channels")
async def make_channel(req):
    s = req.app[STORE]
    data = await body(req)
    if data.get("kind", "worktool") != "worktool":
        raise web.HTTPBadRequest(text="微信 iLink 需由本人扫码接入")
    async with s.db.connection() as c:
        principal = await s.principal(req, c)
        tid = tenant_id(principal, data)
        await tenant_exists(c, tid)
        cid, key = uid(), issue()
        robot = string(data, "robot_id", 512)
        await c.execute(
            """INSERT INTO channels(id,tenant_id,name,bot_name,robot_secret,robot_hash,hook_hash)
                    VALUES(%s,%s,%s,%s,%s,%s,%s)""",
            (
                cid,
                tid,
                name(data, "name"),
                name(data, "bot_name"),
                s.seal(robot),
                digest(robot),
                digest(key),
            ),
        )
        await audit(c, tid, "tenant" if principal else "admin", "channel.created", cid)
    return web.json_response(
        dict(id=cid, callback=f"{s.cfg.public_url}/hooks/worktool/{key}"), status=201
    )


@routes.post("/api/rotate/{resource}/{id}")
async def rotate(req):
    """Reissue lost credentials without showing the original."""
    s = req.app[STORE]
    resource = req.match_info["resource"]
    rid = req.match_info["id"]
    key = issue()
    async with s.db.connection() as c:
        principal = await s.principal(req, c)
        if resource == "channels":
            row = await one(
                c,
                """UPDATE channels SET hook_hash=%s WHERE id=%s AND kind='worktool' AND
                (%s::text IS NULL OR tenant_id=%s) RETURNING tenant_id""",
                (digest(key), rid, principal, principal),
            )
            result = dict(callback=f"{s.cfg.public_url}/hooks/worktool/{key}")
        elif resource in ("tenants", "nodes"):
            admin_only(principal)
            sql = (
                "UPDATE tenants SET key_hash=%s WHERE id=%s RETURNING id AS tenant_id"
                if resource == "tenants"
                else "UPDATE nodes SET key_hash=%s WHERE id=%s RETURNING NULL AS tenant_id"
            )
            row = await one(c, sql, (digest(key), rid))
            result = dict(token=key)
        else:
            raise web.HTTPNotFound()
        if not row:
            raise web.HTTPNotFound()
        await audit(
            c, row["tenant_id"], "tenant" if principal else "admin", resource + ".rotated", rid
        )
    return web.json_response(result)


@routes.post("/api/profiles")
@routes.patch("/api/profiles/{id}")
async def make_profile(req):
    s = req.app[STORE]
    data = await body(req)
    pid = req.match_info.get("id")
    async with s.db.connection() as c:
        principal = await s.principal(req, c)
        actor = "tenant" if principal else "admin"
        if pid:
            tid = await owner(c, "profiles", pid, principal)
            old = await one(c, "SELECT * FROM profiles WHERE id=%s AND tenant_id=%s", (pid, tid))
            if not old:
                raise web.HTTPNotFound(text="找不到模板")
            data = {**old, "provider_id": old["provider_id"] or "", **data}
        else:
            tid = tenant_id(principal, data)
            await lock_tenant(c, tid)
        model, speed, effort = providers.options(data, override=True)
        provider = string(data, "provider_id", 100, True) or None
        fields = (
            name(data, "name"),
            model,
            string(data, "instructions", 8000),
            string(data, "skill", 16000, True),
            string(data, "identity_text", 4000, True),
            provider,
            speed,
            effort,
        )
        if pid:
            await c.execute(
                """UPDATE profiles SET name=%s,model=%s,instructions=%s,skill=%s,
                 identity_text=%s,provider_id=%s,speed=%s,effort=%s WHERE id=%s AND tenant_id=%s""",
                (*fields, pid, tid),
            )
            await refresh_rooms(c, tid, [pid], actor)
            action = "profile.updated"
        else:
            pid = uid()
            await c.execute(
                """INSERT INTO profiles(name,model,instructions,skill,identity_text,
                     provider_id,speed,effort,id,tenant_id) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (*fields, pid, tid),
            )
            action = "profile.created"
        if "skill_ids" in data:
            await skills.attach(c, tid, pid, data["skill_ids"])
        await audit(c, tid, actor, action, pid)
    return web.json_response({"id": pid}, status=201 if req.method == "POST" else 200)


def mode(data, default="adaptive"):
    value = data.get("mode", default)
    if value not in ("always", "adaptive"):
        raise web.HTTPBadRequest(text="请选择常驻或按需运行")
    return value


@routes.post("/api/rooms")
async def make_room(req):
    s = req.app[STORE]
    data = await body(req)
    async with s.db.connection() as c:
        principal = await s.principal(req, c)
        tid = tenant_id(principal, data)
        await tenant_exists(c, tid)
        rid = uid()
        rt = number(data, "room_type", 1, 3, 1)
        if rt not in (1, 3):
            raise web.HTTPBadRequest(text="仅支持群聊")
        if not await one(
            c,
            """SELECT id FROM channels WHERE id=%s AND tenant_id=%s
                                      AND kind='worktool'""",
            (string(data, "channel_id"), tid),
        ):
            raise web.HTTPBadRequest(text="请使用本租户的 WorkTool 通道绑定群聊")
        group = name(data, "group_name")
        remark = name(data, "remark", True)
        node = string(data, "node_id", optional=True) or None
        if node:
            admin_only(principal)
        await c.execute(
            """INSERT INTO rooms(id,tenant_id,channel_id,profile_id,node_id,room_type,group_name,
               remark,mode,created,identity_text,remember) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (
                rid,
                tid,
                string(data, "channel_id"),
                string(data, "profile_id"),
                node,
                rt,
                group,
                remark,
                mode(data),
                now(),
                string(data, "identity_text", 4000, True),
                flag(data, "remember"),
            ),
        )
        await audit(c, tid, "tenant" if principal else "admin", "room.bound", rid)
    return web.json_response(dict(id=rid), status=201)


async def get_room(c, rid, principal, lock=False):
    room = await one(
        c,
        "SELECT * FROM rooms WHERE id=%s AND (%s::text IS NULL OR tenant_id=%s)"
        + (" FOR UPDATE" if lock else ""),
        (rid, principal, principal),
    )
    if not room:
        raise web.HTTPNotFound(text="找不到会话")
    return room


@routes.patch("/api/rooms/{id}")
async def update_room(req):
    s = req.app[STORE]
    data = await body(req)
    async with s.db.connection() as c:
        principal = await s.principal(req, c)
        room = await get_room(c, req.match_info["id"], principal, True)
        rid = room["id"]
        if principal and ("live" in data or "node_id" in data):
            raise web.HTTPForbidden(text="仅平台管理员可更改节点和发信授权")
        desired = flag(data, "enabled", room["enabled"])
        live = flag(data, "live", room["live"])
        direct = room["room_type"] == 2
        if (
            direct
            and (desired or live)
            and (
                not s.cfg.allow_ilink
                or not await one(
                    c,
                    "SELECT 1 FROM ilink_accounts WHERE channel_id=%s AND credentials IS NOT NULL",
                    (room["channel_id"],),
                )
            )
        ):
            raise web.HTTPConflict(text="微信连接已断开，请重新扫码")
        if live and not s.cfg.live:
            raise web.HTTPConflict(text="服务端未启用真实发送")
        node = string(data, "node_id") if "node_id" in data else room["node_id"]
        if room["thread_id"] and node != room["node_id"]:
            raise web.HTTPConflict(text="已有会话需先迁移工作卷，无法直接更换节点")
        if desired and not node:
            raise web.HTTPConflict(text="请先分配节点")
        pid = string(data, "profile_id") if "profile_id" in data else room["profile_id"]
        if not await one(
            c, "SELECT id FROM profiles WHERE id=%s AND tenant_id=%s", (pid, room["tenant_id"])
        ):
            raise web.HTTPBadRequest(text="请检查会话的 Agent 模板")
        if direct and pid != room["profile_id"]:
            await skills.check_direct_profile(c, pid)
        if desired:
            cfg = await providers.effective(c, pid)
            if not cfg or not cfg["secret"]:
                raise web.HTTPConflict(text="请先配置模板对应的模型服务和密钥")
            providers.validate_base(s.cfg, cfg["base_url"])
        identity = (
            string(data, "identity_text", 4000, True)
            if "identity_text" in data
            else room["identity_text"]
        )
        remember = flag(data, "remember", room["remember"])
        changed = (
            pid != room["profile_id"]
            or identity != room["identity_text"]
            or remember != room["remember"]
        )
        if changed:
            live = False
            await c.execute("UPDATE rooms SET wake_at=NULL,wake_note=NULL WHERE id=%s", (rid,))
            if not remember:
                await c.execute("DELETE FROM preferences WHERE room_id=%s", (rid,))
        if live != room["live"] or (desired and (not room["enabled"] or room["fault"])):
            # The row lock serializes this cutover with both incoming messages and notes.
            await c.execute(
                """UPDATE rooms SET live_after_seq=coalesce(
                (SELECT max(seq) FROM messages WHERE room_id=%s),0),wake_at=NULL,wake_note=NULL
                WHERE id=%s""",
                (rid, rid),
            )
            if direct:
                await c.execute(
                    "UPDATE ilink_accounts SET live_from_ms=%s WHERE channel_id=%s",
                    (time.time_ns() // 1_000_000 if desired and live else 0, room["channel_id"]),
                )
        if room["active_run"]:
            await c.execute(
                "UPDATE runs SET state='cancelled',finished=%s WHERE id=%s",
                (now(), room["active_run"]),
            )
        await c.execute(
            """UPDATE replies SET state='cancelled',changed=%s
              WHERE room_id=%s AND state='queued'""",
            (now(), rid),
        )
        await c.execute(
            """UPDATE rooms SET enabled=%s,live=%s,node_id=%s,mode=%s,profile_id=%s,identity_text=%s,remember=%s,
               active_run=NULL,lease_until=0,fault='',generation=generation+1,agent_seen=0 WHERE id=%s""",
            (desired, live, node, mode(data, room["mode"]), pid, identity, remember, rid),
        )
        await audit(
            c,
            room["tenant_id"],
            "tenant" if principal else "admin",
            "room.paused" if not desired else ("room.live" if live else "room.preview"),
            rid,
        )
    return web.json_response({"id": rid})


@routes.get("/api/rooms/{id}/history")
async def history(req):
    s = req.app[STORE]
    async with s.db.connection() as c:
        principal = await s.principal(req, c)
        r = await get_room(c, req.match_info["id"], principal)
        args = (r["id"],)
        messages = await rows(
            c,
            """SELECT seq,kind,sender,body,mentioned,media_type,received
                  FROM messages WHERE room_id=%s ORDER BY seq DESC LIMIT 100""",
            args,
        )
        replies = await rows(
            c,
            """SELECT id,body,anchor,state,created,changed,run_id,reply_to,mention FROM replies
                  WHERE room_id=%s ORDER BY created DESC,id DESC LIMIT 100""",
            args,
        )
        runs = await rows(
            c, "SELECT * FROM runs WHERE room_id=%s ORDER BY started DESC,id DESC LIMIT 50", args
        )
        preferences = await rows(
            c,
            """SELECT sender,note,source_seq,changed FROM preferences
                WHERE room_id=%s AND changed>%s ORDER BY changed DESC""",
            (r["id"], now() - 30 * 86400),
        )
    return web.json_response(
        dict(messages=messages[::-1], replies=replies[::-1], runs=runs, preferences=preferences)
    )


@routes.post("/api/rooms/{id}/forget")
async def forget(req):
    s = req.app[STORE]
    data = await body(req)
    async with s.db.connection() as c:
        principal = await s.principal(req, c)
        r = await get_room(c, req.match_info["id"], principal, True)
        await c.execute(
            "DELETE FROM preferences WHERE room_id=%s AND sender=%s",
            (r["id"], name(data, "sender")),
        )
        await audit(c, r["tenant_id"], "tenant" if principal else "admin", "room.forgot", r["id"])
    return web.json_response({"id": r["id"]})


@routes.post("/api/rooms/{id}/note")
async def send_note(req):
    """Private operator instruction, never an automatic message to the group."""
    s = req.app[STORE]
    data = await body(req)
    async with s.db.connection() as c:
        principal = await s.principal(req, c)
        r = await get_room(c, req.match_info["id"], principal, True)
        await c.execute(
            """INSERT INTO messages(room_id,kind,sender,body,mentioned,received)
                     VALUES(%s,'note','管理员',%s,false,%s)""",
            (r["id"], string(data, "text", 4000), now()),
        )
        await c.execute("UPDATE rooms SET last_event=%s WHERE id=%s", (now(), r["id"]))
        await audit(c, r["tenant_id"], "tenant" if principal else "admin", "room.note", r["id"])
    return web.json_response({"ok": True})


@routes.post("/api/tenants/{id}/limit")
async def set_limit(req):
    s = req.app[STORE]
    data = await body(req)
    tid = req.match_info["id"]
    async with s.db.connection() as c:
        admin_only(await s.principal(req, c))
        await tenant_exists(c, tid)
        cap = number(data, "request_limit", 0, 10000000, -1)
        await c.execute("UPDATE tenants SET request_limit=%s WHERE id=%s", (cap, tid))
        await audit(c, tid, "admin", "tenant.limit", tid)
    return web.json_response({"id": tid})
