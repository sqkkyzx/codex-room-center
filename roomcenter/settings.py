"""Tenant scope and safe cutovers for shared settings."""

from aiohttp import web

from .core import audit, now, one, rows, string
from .messages import valid_name


def tenant_id(principal, data):
    requested = string(data, "tenant_id", optional=True)
    if principal and requested and requested != principal:
        raise web.HTTPForbidden(text="无此租户的权限")
    return principal or requested or None


def admin_only(principal):
    if principal:
        raise web.HTTPForbidden(text="需要平台管理员权限")


def name(data, key, optional=False):
    v = string(data, key, 256, optional)
    if v and not valid_name(v):
        raise web.HTTPBadRequest(text=f"请检查 {key}")
    return v


async def tenant_exists(conn, tid):
    if not tid or not await one(conn, "SELECT id FROM tenants WHERE id=%s", (tid,)):
        raise web.HTTPNotFound(text="租户不存在")


async def lock_tenant(c, tid):
    if not tid or not await one(c, "SELECT id FROM tenants WHERE id=%s FOR UPDATE", (tid,)):
        raise web.HTTPNotFound(text="租户不存在")


async def owner(c, resource, rid, principal):
    """Serialize edits to the same tenant's catalog, including switching defaults."""
    if resource not in {"providers", "profiles", "skills"}:
        raise ValueError(resource)
    row = await one(
        c,
        f"""SELECT t.id FROM tenants t JOIN {resource} r ON t.id=r.tenant_id
                  WHERE r.id=%s AND (%s::text IS NULL OR r.tenant_id=%s) FOR UPDATE OF t""",
        (rid, principal, principal),
    )
    if not row:
        raise web.HTTPNotFound(text="未找到此配置")
    return row["id"]


async def refresh_rooms(c, tid, profile_ids, actor):
    """Keep native threads and inbox positions. Revoke old workers and live grants together."""
    if not profile_ids:
        return
    affected = await rows(
        c,
        """SELECT id,live FROM rooms WHERE tenant_id=%s
          AND profile_id = ANY(%s) ORDER BY id FOR UPDATE""",
        (tid, profile_ids),
    )
    ids = [r["id"] for r in affected]
    if not ids:
        return
    await c.execute(
        """UPDATE runs SET state='cancelled', finished=%s
              WHERE room_id=ANY(%s) AND state='running'""",
        (now(), ids),
    )
    await c.execute(
        """UPDATE replies SET state='cancelled',changed=%s
              WHERE room_id=ANY(%s) AND state='queued'""",
        (now(), ids),
    )
    await c.execute(
        """UPDATE rooms SET live=false,active_run=NULL,lease_until=0,
           generation=generation+1,agent_seen=0,wake_at=NULL,wake_note=NULL WHERE id=ANY(%s)""",
        (ids,),
    )
    for room in affected:
        if room["live"]:
            await audit(c, tid, actor, "room.preview", room["id"])
