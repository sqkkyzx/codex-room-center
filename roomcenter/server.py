import asyncio
import contextlib
import logging
import os
from pathlib import Path

import psycopg
from aiohttp import web
from psycopg_pool import PoolTimeout

from . import admin, agent, assistant, fleet, ilink_login, inbox, providers, skills
from .core import STORE, Config, Store


@web.middleware
async def handle(req, handler):
    try:
        response = await handler(req)
    except web.HTTPException:
        raise
    except (psycopg.errors.ForeignKeyViolation, psycopg.errors.CheckViolation) as exc:
        raise web.HTTPBadRequest(text="请检查租户、渠道、配置或节点的绑定") from exc
    except psycopg.errors.UniqueViolation as exc:
        raise web.HTTPConflict(text="名称、机器人或绑定已存在") from exc
    except PoolTimeout as exc:
        raise web.HTTPServiceUnavailable(text="数据库忙") from exc
    except Exception as exc:
        # aiohttp tracebacks may contain URLs, webhook secrets or SQL parameters.
        logging.error("Request failed (%s)", type(exc).__name__)
        raise web.HTTPInternalServerError(text="处理失败") from exc
    return response


async def headers(req, response):
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; frame-ancestors 'none'; object-src 'none'; base-uri 'none'; "
        "form-action 'self'; style-src 'self' "
        # Static Lobe UI focus ring and Base UI scrollbar styles only.
        "'sha256-CWlkjyiA5I8OJztoys//mZhtUyRD17cyB1LZIlDcmxU=' "
        "'sha256-kLmvWqfziFavKtqHqRsb90f006UAK2Dmd0It5Iz2KFA='"
    )


async def lifecycle(app):
    s = app[STORE]
    await s.open()
    task = asyncio.create_task(inbox.worker(s)) if s.cfg.dispatcher else None
    try:
        yield
    finally:
        if task:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        await s.close()


async def health(req):
    async with req.app[STORE].db.connection() as c:
        await c.execute("SELECT 1")
    return web.json_response({"status": "ok"})


async def static(req):
    filename = req.match_info.get("asset", "index.html")
    return web.FileResponse(Path(__file__).with_name("static") / filename)


def app(cfg):
    a = web.Application(middlewares=[handle], client_max_size=10 * 1024 * 1024)
    a[STORE] = Store(cfg)
    a.cleanup_ctx.append(lifecycle)
    a.cleanup_ctx.append(ilink_login.lifecycle)
    a.on_response_prepare.append(headers)
    a.router.add_get("/healthz", health)
    a.router.add_get("/", static)
    a.router.add_get(r"/{asset:app\.js|style\.css|mark\.svg|notices\.txt}", static)
    for routes in (
        admin.routes,
        assistant.routes,
        agent.routes,
        fleet.routes,
        ilink_login.routes,
        inbox.routes,
        providers.routes,
        skills.routes,
    ):
        a.add_routes(routes)
    return a


def main():
    web.run_app(
        app(Config.env()),
        host=os.getenv("LISTEN", "127.0.0.1"),
        port=int(os.getenv("PORT", "8080")),
        access_log=None,
    )
