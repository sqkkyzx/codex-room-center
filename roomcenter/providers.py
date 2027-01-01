"""Named Responses connections, one default per tenant and optional template overrides."""

import json
import re

import aiohttp
from aiohttp import web

from .core import STORE, audit, body, one, rows, string, uid
from .endpoints import DEFAULT_BASE, endpoint, validate_base
from .settings import lock_tenant, name, owner, refresh_rooms, tenant_id

routes = web.RouteTableDef()
MODEL = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._:/+-]{0,159}")
EFFORTS = ("auto", "none", "minimal", "low", "medium", "high", "xhigh")
SPEEDS = ("auto", "default", "fast")


def options(data, override=False):
    fallback = "inherit" if override else "auto"
    model = string(data, "model", 160, override)
    if model and not MODEL.fullmatch(model):
        raise web.HTTPBadRequest(text="模型 ID 无效")
    speed = data.get("speed", fallback)
    effort = data.get("effort", fallback)
    if speed not in (*SPEEDS, fallback) or effort not in (*EFFORTS, fallback):
        raise web.HTTPBadRequest(text="请选择有效的速度和推理强度")
    return model, speed, effort


def api_key(data):
    key = string(data, "api_key" if "api_key" in data else "model_key", 2048, True)
    if key and (not key.isascii() or not key.isprintable() or " " in key):
        raise web.HTTPBadRequest(text="API Key 格式无效")
    return key


def connection(s, data, old):
    raw = (
        string(data, "base_url", 512)
        if "base_url" in data
        else (old["base_url"] if old else DEFAULT_BASE)
    )
    url = validate_base(s.cfg, raw)
    key = api_key(data)
    if key:
        return url, s.seal(key)
    if old and old["base_url"] != url:
        raise web.HTTPBadRequest(text="更换 Base URL 时请重新输入 API Key")
    if not old or not old["secret"]:
        raise web.HTTPBadRequest(text="请输入 API Key")
    return url, old["secret"]


async def refresh_provider(c, tid, pid, actor, default=False):
    ids = await rows(
        c,
        """SELECT id FROM profiles WHERE tenant_id=%s AND
            (provider_id=%s OR (provider_id IS NULL AND %s))""",
        (tid, pid, default),
    )
    await refresh_rooms(c, tid, [p["id"] for p in ids], actor)


async def save(c, s, tid, data, principal, old=None):
    actor = "tenant" if principal else "admin"
    base, secret = connection(s, data, old)
    model, speed, effort = options(data)
    label = name(data, "name")
    if old:
        pid = old["id"]
        await c.execute(
            """UPDATE providers SET name=%s,base_url=%s,secret=%s,model=%s,speed=%s,
                 effort=%s WHERE tenant_id=%s AND id=%s""",
            (label, base, secret, model, speed, effort, tid, pid),
        )
        if (base, model, speed, effort) != (
            old["base_url"],
            old["model"],
            old["speed"],
            old["effort"],
        ):
            await refresh_provider(c, tid, pid, actor, old["is_default"])
    else:
        pid = uid()
        await c.execute(
            """INSERT INTO providers(id,tenant_id,name,base_url,secret,model,speed,effort,is_default)
            VALUES(%s,%s,%s,%s,%s,%s,%s,%s,NOT EXISTS
            (SELECT 1 FROM providers WHERE tenant_id=%s AND is_default))""",
            (pid, tid, label, base, secret, model, speed, effort, tid),
        )
    await audit(c, tid, actor, "provider.updated" if old else "provider.created", pid)
    return pid


async def effective(c, pid):
    # Resolve within the same transaction and room lock as /claim or /responses.
    return await one(
        c,
        """SELECT a.id,a.name,a.base_url,a.secret,
        coalesce(nullif(p.model,''),a.model) AS model,
        CASE WHEN p.speed='inherit' THEN a.speed ELSE p.speed END AS speed,
        CASE WHEN p.effort='inherit' THEN a.effort ELSE p.effort END AS effort,
        t.request_limit FROM profiles p JOIN tenants t ON p.tenant_id=t.id
        JOIN providers a ON a.tenant_id=p.tenant_id AND
        (p.provider_id=a.id OR (p.provider_id IS NULL AND a.is_default)) WHERE p.id=%s""",
        (pid,),
    )


async def get(c, tid, pid):
    item = await one(c, "SELECT * FROM providers WHERE id=%s AND tenant_id=%s", (pid, tid))
    if not item:
        raise web.HTTPNotFound(text="模型服务不存在")
    return item


@routes.post("/api/providers")
async def create(req):
    s = req.app[STORE]
    data = await body(req)
    async with s.db.connection() as c:
        principal = await s.principal(req, c)
        tid = tenant_id(principal, data)
        await lock_tenant(c, tid)
        pid = await save(c, s, tid, data, principal)
    return web.json_response({"id": pid}, status=201)


@routes.patch("/api/providers/{id}")
async def update(req):
    s = req.app[STORE]
    data = await body(req)
    pid = req.match_info["id"]
    async with s.db.connection() as c:
        principal = await s.principal(req, c)
        tid = await owner(c, "providers", pid, principal)
        old = await get(c, tid, pid)
        defaults = {k: old[k] for k in ("name", "model", "speed", "effort")}
        await save(c, s, tid, {**defaults, **data}, principal, old)
    return web.json_response({"id": pid})


@routes.post("/api/providers/{id}/default")
async def activate(req):
    s = req.app[STORE]
    pid = req.match_info["id"]
    async with s.db.connection() as c:
        principal = await s.principal(req, c)
        tid = await owner(c, "providers", pid, principal)
        actor = "tenant" if principal else "admin"
        provider = await get(c, tid, pid)
        if not provider["secret"]:
            raise web.HTTPConflict(text="请先配置密钥")
        validate_base(s.cfg, provider["base_url"])
        if not provider["is_default"]:
            await c.execute(
                "UPDATE providers SET is_default=false WHERE tenant_id=%s AND is_default", (tid,)
            )
            await c.execute("UPDATE providers SET is_default=true WHERE id=%s", (pid,))
            await refresh_provider(c, tid, None, actor, True)
            await audit(c, tid, actor, "provider.default", pid)
    return web.json_response({"id": pid})


@routes.delete("/api/providers/{id}")
async def remove(req):
    s = req.app[STORE]
    pid = req.match_info["id"]
    async with s.db.connection() as c:
        principal = await s.principal(req, c)
        tid = await owner(c, "providers", pid, principal)
        provider = await get(c, tid, pid)
        if provider["is_default"] or await one(
            c, "SELECT id FROM profiles WHERE provider_id=%s", (pid,)
        ):
            raise web.HTTPConflict(text="请先切换默认服务并解除模板绑定")
        await c.execute("DELETE FROM providers WHERE id=%s", (pid,))
        await audit(c, tid, "tenant" if principal else "admin", "provider.deleted", pid)
    return web.json_response({"id": pid})


@routes.post("/api/providers/models")
async def models(req):
    """Only list model IDs on explicit request. No model invocation or client-supplied paths."""
    s = req.app[STORE]
    data = await body(req)
    async with s.db.connection() as c:
        principal = await s.principal(req, c)
        if not s.cfg.allow_console_models:
            raise web.HTTPConflict(text="临时预览不访问外部服务，请手填模型 ID")
        tid = tenant_id(principal, data)
        await lock_tenant(c, tid)
        pid = string(data, "id", 100, True)
        old = await get(c, tid, pid) if pid else None
        base, secret = connection(s, data, old)
    return await list_models(s, base, secret)


async def list_models(s, base, secret):
    session, url = endpoint(s, base, "models")
    key = s.unseal(secret)
    error = web.HTTPBadGateway(text="无法读取模型列表，请检查地址和密钥，或手动填写模型 ID")
    try:
        async with session.get(
            url,
            headers={"Authorization": "Bearer " + key},
            allow_redirects=False,
            timeout=aiohttp.ClientTimeout(total=10),
        ) as res:
            if res.status != 200:
                raise error
            payload = bytearray()
            async for block in res.content.iter_chunked(65536):
                payload.extend(block)
                if len(payload) > 2 * 1024 * 1024:
                    raise error
            obj = json.loads(payload)
            if not isinstance(obj, dict) or not isinstance(obj.get("data"), list):
                raise error
            ids = sorted(
                {
                    i["id"]
                    for i in obj["data"]
                    if isinstance(i, dict)
                    and isinstance(i.get("id"), str)
                    and MODEL.fullmatch(i["id"])
                    and key not in i["id"]
                }
            )
            if not ids:
                raise error
    except (TimeoutError, aiohttp.ClientError, ValueError, RecursionError) as exc:
        raise error from exc
    return web.json_response({"models": ids[:2000]})


@routes.post("/api/tenants/{id}/model")
async def set_model(req):
    """Backwards-compatible API for rotating the default provider's key."""
    s = req.app[STORE]
    data = await body(req)
    tid = req.match_info["id"]
    async with s.db.connection() as c:
        principal = await s.principal(req, c)
        if principal and tid != principal:
            raise web.HTTPForbidden()
        await lock_tenant(c, tid)
        old = await one(c, "SELECT * FROM providers WHERE tenant_id=%s AND is_default", (tid,))
        if "model_key" in data and not api_key(data) and "base_url" not in data:
            if old:
                await c.execute("UPDATE providers SET secret=NULL WHERE id=%s", (old["id"],))
                await refresh_provider(c, tid, old["id"], "tenant" if principal else "admin", True)
                await audit(c, tid, "tenant" if principal else "admin", "model.changed", tid)
        else:
            defaults = (
                {k: old[k] for k in ("name", "model", "speed", "effort")}
                if old
                else {"name": "OpenAI", "model": "gpt-5.4"}
            )
            await save(c, s, tid, {**defaults, **data}, principal, old)
    return web.json_response({"id": tid})


def tune(data, cfg):
    # Enforce the configured tier even for custom model names absent from Codex's catalog.
    data.pop("service_tier", None)
    if cfg["speed"] != "auto":
        data["service_tier"] = cfg["speed"]
    if cfg["effort"] != "auto":
        reasoning = data.get("reasoning")
        data["reasoning"] = {
            **(reasoning if isinstance(reasoning, dict) else {}),
            "effort": cfg["effort"],
        }
