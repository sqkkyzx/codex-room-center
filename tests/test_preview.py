from dataclasses import replace

import pytest
from aiohttp.test_utils import TestClient, TestServer

from roomcenter.core import STORE
from roomcenter.server import app
from scripts.demo import start_demo
from tests.test_center import call


async def test_demo_preview_is_opt_in_and_uses_only_synthetic_records(client):
    cfg = client.app[STORE].cfg
    with pytest.raises(RuntimeError):
        await start_demo(client.app)
    preview = app(replace(cfg, live=False))
    preview.on_startup.append(start_demo)
    async with TestClient(TestServer(preview)) as api:
        snapshot = await call(api, "/api/state", cfg.admin, "GET")
        assert snapshot["admin"] and not snapshot["live_allowed"]
        assert len(snapshot["rooms"]) == 7
        assert len(snapshot["nodes"]) == 2
        assert len({r["node_id"] for r in snapshot["rooms"]}) == 2
        assert all(not r["live"] for r in snapshot["rooms"])
        assert all(not r["pending"] for r in snapshot["rooms"])
        assert snapshot["activity"] and snapshot["audit"]
        assert "demo-only" not in str(snapshot)
        with pytest.raises(RuntimeError):
            await start_demo(preview)
