from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import os
import secrets
import time
from dataclasses import dataclass
from pathlib import Path

import aiohttp
from aiohttp import web
from cryptography.fernet import Fernet
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool
from uuid6 import uuid7

from .endpoints import normalize_base, public_socket


def now():
    return int(time.time())


def uid():
    return str(uuid7())


def issue():
    return secrets.token_urlsafe(32)


def digest(value: str):
    return hashlib.sha256(value.encode()).hexdigest()


def token(req):
    auth = req.headers.get("Authorization", "")
    if not auth.startswith("Bearer ") or not 32 <= len(auth[7:]) <= 256 or not auth.isascii():
        raise web.HTTPUnauthorized(text="需要有效凭据")
    return auth[7:]


async def body(req):
    if req.content_type != "application/json":
        raise web.HTTPUnsupportedMediaType(text="仅接受 JSON")
    try:
        obj = await req.json()
    except (ValueError, TypeError, RecursionError) as ex:
        raise web.HTTPBadRequest(text="无法解析 JSON") from ex
    if not isinstance(obj, dict):
        raise web.HTTPBadRequest(text="需要 JSON 对象")
    return obj


def string(obj, key, limit=128, optional=False):
    v = obj.get(key, "")
    if not isinstance(v, str) or len(v) > limit or "\0" in v or (not optional and not v.strip()):
        raise web.HTTPBadRequest(text=f"请检查 {key}")
    try:
        v.encode()
    except UnicodeError as exc:
        raise web.HTTPBadRequest(text=f"请检查 {key}") from exc
    return v.strip()


def flag(obj, key, default=False):
    value = obj.get(key, default)
    if type(value) is not bool:
        raise web.HTTPBadRequest(text=f"{key} 必须为布尔值")
    return value


def number(obj, key, minimum, maximum, default=0):
    value = obj.get(key, default)
    if type(value) is not int or not minimum <= value <= maximum:
        raise web.HTTPBadRequest(text=f"请检查 {key}")
    return value


@dataclass(frozen=True, repr=False)
class Config:
    dsn: str
    admin: str
    encryption_key: str
    public_url: str
    live: bool = False
    worktool: str = "https://api.worktool.ymdyes.cn"
    responses: str | None = None  # Explicit override for local integration tests.
    dispatcher: bool = True
    idle_seconds: int = 600
    lease_seconds: int = 90
    dedup_seconds: int = 3
    model_base_urls: tuple[str, ...] = ()
    allow_console_models: bool = True
    allow_room_models: bool = True
    allow_ilink: bool = True

    @classmethod
    def env(cls):
        return cls(
            os.environ["DATABASE_URL"],
            os.environ["ADMIN_TOKEN"],
            os.environ["CENTER_KEY"],
            os.environ["PUBLIC_URL"].rstrip("/"),
            model_base_urls=tuple(
                normalize_base(u.strip())
                for u in os.getenv("MODEL_BASE_URLS", "").split(",")
                if u.strip()
            ),
            live=os.getenv("ENABLE_LIVE_SEND") == "1",
            idle_seconds=int(os.getenv("IDLE_SECONDS", "600")),
            dedup_seconds=int(os.getenv("DEDUP_SECONDS", "3")),
        )


class Store:
    def __init__(self, cfg: Config):
        if len(cfg.admin) < 32 or not cfg.admin.isascii() or cfg.admin == cfg.encryption_key:
            raise ValueError("Use distinct long ADMIN_TOKEN and CENTER_KEY")
        self.cfg = cfg
        self.draft_slots = asyncio.Semaphore(4)
        self.cipher = Fernet(cfg.encryption_key)
        self.db = AsyncConnectionPool(
            cfg.dsn,
            min_size=1,
            max_size=16,
            timeout=2,
            kwargs={"row_factory": dict_row},
            open=False,
        )
        self.client: aiohttp.ClientSession

    async def open(self):
        await self.db.open(wait=True, timeout=15)
        sql = Path(__file__).with_name("schema.sql").read_text()
        async with self.db.connection() as conn:
            await conn.execute("SELECT pg_advisory_xact_lock(42820430)")
            await conn.execute(sql)
            if not self.cfg.live:
                # Turning off the master switch is a persistent revocation. A later
                # restart with the switch on must not release old messages or reminders.
                stamp = now()
                revoked = await rows(
                    conn,
                    """UPDATE rooms SET live=false, generation=generation+1, active_run=NULL,
                       lease_until=0, agent_seen=0, wake_at=NULL, wake_note=NULL
                       WHERE live RETURNING id,tenant_id""",
                )
                for room in revoked:
                    await conn.execute(
                        """UPDATE runs SET state='cancelled',finished=%s
                           WHERE room_id=%s AND state='running'""",
                        (stamp, room["id"]),
                    )
                    await audit(conn, room["tenant_id"], "center", "room.preview", room["id"])
                await conn.execute(
                    "UPDATE replies SET state='cancelled',changed=%s WHERE state='queued'",
                    (stamp,),
                )
        self.client = aiohttp.ClientSession(
            timeout=aiohttp.ClientTimeout(total=12),
            cookie_jar=aiohttp.DummyCookieJar(),
            trust_env=False,
        )

        self.public_client = aiohttp.ClientSession(
            connector=aiohttp.TCPConnector(socket_factory=public_socket),
            timeout=aiohttp.ClientTimeout(total=12),
            cookie_jar=aiohttp.DummyCookieJar(),
            trust_env=False,
        )

    async def close(self):
        await self.public_client.close()
        await self.client.close()
        await self.db.close()

    def seal(self, val):
        return self.cipher.encrypt(val.encode()).decode()

    def unseal(self, val):
        return self.cipher.decrypt(val.encode()).decode()

    def room_token(self, room):
        payload = f"room/{room['id']}/{room['generation']}/{room['node_id']}"
        sig = hmac.digest(self.cfg.encryption_key.encode(), payload.encode(), "sha256")
        return room["id"] + "." + base64.urlsafe_b64encode(sig).decode().rstrip("=")

    async def principal(self, req, conn):
        key = token(req)
        if hmac.compare_digest(key, self.cfg.admin):
            return None
        row = await one(conn, "SELECT id FROM tenants WHERE key_hash=%s", (digest(key),))
        if not row:
            raise web.HTTPUnauthorized(text="访问密钥无效")
        return row["id"]

    async def room(self, req, conn):
        # Authenticate inside the same transaction as the operation. Generation changes
        # on disable/rebuild, revoking even a still-running old container.
        secret = token(req)
        room = await one(
            conn, "SELECT * FROM rooms WHERE id=%s FOR UPDATE", (secret.partition(".")[0],)
        )
        if (
            not room
            or not room["enabled"]
            or room["fault"]
            or not hmac.compare_digest(self.room_token(room), secret)
        ):
            raise web.HTTPForbidden(text="会话已停用或凭据失效")
        return room


STORE = web.AppKey("store", Store)


async def one(conn, sql, params=()):
    return await (await conn.execute(sql, params)).fetchone()


async def rows(conn, sql, params=()):
    return await (await conn.execute(sql, params)).fetchall()


async def audit(conn, tenant, actor, action, subject):
    await conn.execute(
        "INSERT INTO audit(tenant_id,actor,action,subject,created) VALUES(%s,%s,%s,%s,%s)",
        (tenant, actor, action, subject, now()),
    )
