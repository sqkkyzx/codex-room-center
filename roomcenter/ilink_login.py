"""Owner-only Weixin QR binding. Temporary codes live only in the initiating Center process."""

import asyncio
import json
import logging
import re
from dataclasses import dataclass, field

import aiohttp
import psycopg
from aiohttp import web

from . import ilink, skills
from .core import STORE, audit, body, digest, issue, now, one, string, token, uid
from .endpoints import public_socket
from .ilink_api import BASE_URL, ILink, ILinkError
from .settings import admin_only, lock_tenant, name, tenant_exists, tenant_id

routes = web.RouteTableDef()
TTL = 300
POLL_DELAY = 1
ACTIVE = {"wait", "scanned", "need_verifycode"}


@dataclass(repr=False)
class Binding:
    tenant: str
    owner: str
    actor: str
    channel: str
    label: str
    bot_name: str
    profile: str
    node: str | None
    revision: int = 0
    id: str = field(default_factory=uid)
    expires: int = field(default_factory=lambda: now() + TTL)
    status: str = "wait"
    error: str = ""
    room: str = ""
    task: asyncio.Task | None = None
    pin: asyncio.Future | None = None
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    def result(self):
        return dict(
            id=self.id,
            status=self.status,
            error=self.error,
            expires_at=self.expires,
            channel_id=self.channel or None,
            room_id=self.room or None,
        )

    def fail(self, error, status="failed"):
        self.status, self.error = status, error


class Logins:
    def __init__(self):
        self.sessions: dict[str, Binding] = {}

    def reclaim(self):
        for key, login in list(self.sessions.items()):
            if login.status not in ACTIVE and login.expires + 60 < now():
                self.sessions.pop(key, None)

    def reserve(self, login):
        self.reclaim()
        pending = [s for s in self.sessions.values() if s.status in ACTIVE]
        if len(pending) >= 32 or sum(s.tenant == login.tenant for s in pending) >= 3:
            raise web.HTTPTooManyRequests(text="已有扫码任务在进行，请稍后再试")
        if any(s.tenant == login.tenant and s.label == login.label for s in pending):
            raise web.HTTPConflict(text="该通道正在扫码，请先完成或取消")
        self.sessions[login.id] = login


LOGINS = web.AppKey("ilink_logins", Logins)


async def lifecycle(app):
    store = app[STORE]
    logins = Logins()
    app[LOGINS] = logins
    # Long polls must not occupy the connector used by the model gateway or outbound queue.
    async with aiohttp.ClientSession(
        connector=aiohttp.TCPConnector(socket_factory=public_socket),
        cookie_jar=aiohttp.DummyCookieJar(),
        trust_env=False,
    ) as client:
        monitor = None
        if store.cfg.dispatcher and store.cfg.allow_ilink:
            monitor = asyncio.create_task(ilink.monitor(store, client))
        try:
            yield
        finally:
            tasks = [v.task for v in logins.sessions.values() if v.task]
            if monitor:
                tasks.append(monitor)
            for t in tasks:
                t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            logins.sessions.clear()


async def prepare(store, req, data):
    async with store.db.connection() as c:
        principal = await store.principal(req, c)
        if not store.cfg.allow_ilink:
            raise web.HTTPForbidden(text="本机演示环境不连接微信")
        tid = tenant_id(principal, data)
        await tenant_exists(c, tid)
        cid = string(data, "channel_id", optional=True)
        owner = digest(token(req))
        actor = "tenant" if principal else "admin"
        if cid:
            current = await one(
                c,
                """SELECT h.name,h.bot_name,a.status,a.revision FROM channels h
                JOIN ilink_accounts a ON a.channel_id=h.id WHERE h.tenant_id=%s AND h.id=%s""",
                (tid, cid),
            )
            if not current:
                raise web.HTTPNotFound(text="找不到微信通道")
            if current["status"] not in {"expired", "disconnected"}:
                raise web.HTTPConflict(text="请先断开当前连接，再重新扫码")
            return Binding(
                tid,
                owner,
                actor,
                cid,
                current["name"],
                current["bot_name"],
                "",
                None,
                current["revision"],
            )
        label = name(data, "name")
        bot_name = name(data, "bot_name")
        profile = string(data, "profile_id")
        node = string(data, "node_id", optional=True) or None
        if node:
            admin_only(principal)
            if not await one(c, "SELECT 1 FROM nodes WHERE id=%s", (node,)):
                raise web.HTTPBadRequest(text="找不到计算节点")
        if not await one(c, "SELECT 1 FROM profiles WHERE tenant_id=%s AND id=%s", (tid, profile)):
            raise web.HTTPBadRequest(text="请选择本租户的 Agent 模板")
        await skills.check_direct_profile(c, profile)
        if await one(c, "SELECT 1 FROM channels WHERE tenant_id=%s AND name=%s", (tid, label)):
            raise web.HTTPConflict(text="通道名称已被使用")
        return Binding(tid, owner, actor, "", label, bot_name, profile, node)


async def confirm(store, login, auth):
    """The provider supplies both identities. Never use a name or a browser-supplied peer ID."""
    tid = login.tenant
    peer = digest("ilink/user\0" + auth.user_id)
    robot = digest("ilink/bot\0" + auth.bot_id)
    sealed = store.seal(
        json.dumps(
            {
                "user_id": auth.user_id,
                "bot_id": auth.bot_id,
                "token": auth.token,
                "base_url": auth.base_url,
            }
        )
    )
    async with store.db.connection() as c:
        await lock_tenant(c, tid)
        if login.actor == "tenant" and not await one(
            c, "SELECT 1 FROM tenants WHERE id=%s AND key_hash=%s", (tid, login.owner)
        ):
            return login.fail("操作密钥已更新，请重新登录")
        if now() >= login.expires:
            return login.fail("二维码已过期", "expired")
        if login.channel:
            cid = login.channel
            room = await one(
                c,
                """SELECT id FROM rooms WHERE tenant_id=%s AND channel_id=%s
                AND room_type=2 FOR UPDATE""",
                (tid, cid),
            )
            if not room:
                return login.fail("原私聊会话不可用")
            rid = room["id"]
            found = await one(
                c,
                """UPDATE ilink_accounts SET credentials=%s,revision=revision+1,
                cursor_secret=NULL,status='connecting',last_sync=0,error='',send_error='',live_from_ms=0
                WHERE channel_id=%s AND owner_hash=%s AND credentials IS NULL AND revision=%s
                RETURNING channel_id""",
                (sealed, cid, peer, login.revision),
            )
            if not found:
                return login.fail("微信账号与原绑定不符，或连接状态已变更")
            await c.execute("UPDATE channels SET robot_hash=%s WHERE id=%s", (robot, cid))
            action = "ilink.reconnected"
        else:
            await skills.check_direct_profile(c, login.profile)
            cid, rid = uid(), uid()
            # WorkTool-only columns have no usable credentials on this channel.
            await c.execute(
                """INSERT INTO channels
                (id,tenant_id,name,bot_name,kind,robot_secret,robot_hash,hook_hash)
                VALUES(%s,%s,%s,%s,'ilink','',%s,%s)""",
                (cid, tid, login.label, login.bot_name, robot, digest(issue())),
            )
            await c.execute(
                """INSERT INTO ilink_accounts(channel_id,owner_hash,credentials)
                VALUES(%s,%s,%s)""",
                (cid, peer, sealed),
            )
            await c.execute(
                """INSERT INTO rooms
                (id,tenant_id,channel_id,profile_id,node_id,room_type,group_name,mode,created)
                VALUES(%s,%s,%s,%s,%s,2,%s,'adaptive',%s)""",
                (rid, tid, cid, login.profile, login.node, login.label, now()),
            )
            action = "ilink.bound"
        await audit(c, tid, login.actor, action, cid)
    login.channel, login.room, login.status, login.error = cid, rid, "confirmed", ""


async def wait_for_scan(store, login, qr):
    origin = BASE_URL
    code = None
    try:
        async with asyncio.timeout(max(0, login.expires - now())):
            while True:
                submitted = code is not None
                try:
                    auth = await ILink(store.public_client, origin).status(qr, code)
                except ILinkError as exc:
                    if exc.code not in {"timeout", "network"}:
                        return login.fail("微信暂时无法确认授权，请重新扫码")
                    if submitted:
                        login.error = "确认结果未知，正在查询微信状态，请勿重复提交"
                    elif exc.code == "network":
                        login.error = "网络暂时不可用，正在重新连接"
                    await asyncio.sleep(POLL_DELAY)
                    continue
                finally:
                    # A failed long poll could still have consumed a verification attempt.
                    code = None
                state = auth.status
                login.error = ""
                if state == "confirmed":
                    async with login.lock:
                        if login.status in ACTIVE:
                            await confirm(store, login, auth)
                    return
                if state == "expired":
                    return login.fail("二维码已过期", "expired")
                if state == "verify_code_blocked":
                    return login.fail("数字输入错误次数过多，请重新获取二维码", "blocked")
                if state == "binded_redirect":
                    return login.fail("微信提示已绑定，未签发新凭据。请先在微信检查原连接。")
                if state == "need_verifycode":
                    if submitted:
                        login.error = "数字不匹配，请重新输入"
                    login.status = state
                    login.pin = asyncio.get_running_loop().create_future()
                    code = await login.pin
                    login.pin = None
                    continue
                if state in {"scaned", "scaned_but_redirect"}:
                    origin = auth.base_url
                    login.status = "scanned"
                await asyncio.sleep(POLL_DELAY)
    except TimeoutError:
        login.fail("二维码已过期，请重新获取", "expired")
    except psycopg.errors.UniqueViolation:
        login.fail("此账号或通道已绑定，请回到原通道重新连接")
    except Exception as exc:
        logging.error("iLink binding failed (%s)", type(exc).__name__)
        login.fail("绑定没有完成，请检查通道配置并重新扫码")
    finally:
        login.pin = None


@routes.post("/api/ilink/logins")
async def start(req):
    store = req.app[STORE]
    logins = req.app[LOGINS]
    login = await prepare(store, req, await body(req))
    logins.reserve(login)
    try:
        qr = await ILink(store.public_client).qr()
        login.task = asyncio.create_task(wait_for_scan(store, login, qr.qrcode))
        return web.json_response({**login.result(), "qr_url": qr.url}, status=201)
    except ILinkError as exc:
        raise web.HTTPBadGateway(text="获取微信二维码失败，请检查网络后重试") from exc
    finally:
        if login.task is None:
            logins.sessions.pop(login.id, None)


async def get_login(req):
    store = req.app[STORE]
    async with store.db.connection() as c:
        await store.principal(req, c)
    registry = req.app[LOGINS]
    registry.reclaim()
    login = registry.sessions.get(req.match_info["id"])
    if not login or login.owner != digest(token(req)):
        raise web.HTTPNotFound(text="扫码会话不存在或已过期")
    return login


@routes.get("/api/ilink/logins/{id}")
async def status(req):
    return web.json_response((await get_login(req)).result())


@routes.post("/api/ilink/logins/{id}/verify")
async def verify(req):
    login = await get_login(req)
    code = string(await body(req), "code", 32)
    if not re.fullmatch(r"[0-9]{1,32}", code):
        raise web.HTTPBadRequest(text="请输入手机微信上显示的数字")
    if login.status != "need_verifycode" or not login.pin or login.pin.done():
        raise web.HTTPConflict(text="当前未等待手机确认数字")
    login.status, login.error = "scanned", ""
    login.pin.set_result(code)
    return web.json_response(login.result())


@routes.delete("/api/ilink/logins/{id}")
async def cancel(req):
    login = await get_login(req)
    async with login.lock:
        if login.status == "confirmed":
            raise web.HTTPConflict(text="此通道已完成绑定，请在通道列表断开")
        req.app[LOGINS].sessions.pop(login.id, None)
        login.status = "cancelled"
        if login.task:
            login.task.cancel()
    if login.task:
        await asyncio.gather(login.task, return_exceptions=True)
    return web.json_response({"ok": True})


@routes.post("/api/ilink/channels/{id}/disconnect")
async def disconnect(req):
    store = req.app[STORE]
    cid = req.match_info["id"]
    async with store.db.connection() as c:
        principal = await store.principal(req, c)
        found = await one(
            c,
            """SELECT a.revision FROM ilink_accounts a JOIN channels h
            ON a.channel_id=h.id WHERE h.id=%s AND (%s::text IS NULL OR h.tenant_id=%s)""",
            (cid, principal, principal),
        )
        if not found:
            raise web.HTTPNotFound(text="找不到微信通道")
    await ilink.deactivate(
        store, cid, revision=found["revision"], actor="tenant" if principal else "admin"
    )
    return web.json_response({"ok": True})
