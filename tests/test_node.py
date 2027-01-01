from unittest.mock import AsyncMock

import aiohttp
import pytest
from aiohttp import web

from node.kiri import EngineError, Kiri
from node.manager import OWNER, ROOM, Manager, Policy, check_url
from roomcenter.core import uid
from tests.test_center import call, setup


def test_url_policy(monkeypatch):
    monkeypatch.delenv("ALLOW_PRIVATE_HTTP", raising=False)
    assert check_url("https://center.example/") == "https://center.example"
    with pytest.raises(ValueError):
        check_url("http://center.example")
    with pytest.raises(ValueError):
        check_url("https://name@example.invalid/")


async def test_reconcile_scoped_to_node(client, tmp_path, monkeypatch):
    f = await setup(client, mode="always")
    engine = AsyncMock()
    unrelated = uid()
    other = {"Id": "foreign", "Labels": {OWNER: unrelated, ROOM: f.id}, "State": "running"}
    engine.list.return_value = [other]
    policy = Policy(tmp_path, "localhost/room-runtime:demo", "https://center.example")
    monkeypatch.setattr("node.manager.data_folder", lambda root, rid: root / rid)
    async with aiohttp.ClientSession() as session:
        mgr = Manager(engine, policy, str(client.make_url("/")).rstrip("/"), f.node, session)
        assert (await mgr.sync())[f.id] == "starting"
        spec = engine.create.await_args.args[1]
        assert spec["User"] == "10001:10001"
        assert spec["HostConfig"]["Binds"] == [str(tmp_path / f.id) + ":/data:rw"]
        assert ".sock" not in str(spec) and "mock-" not in str(spec)
        assert f.node not in str(spec)
        engine.list.return_value = [
            other,
            {"Id": "ours", "Labels": spec["Labels"], "State": "running"},
        ]
        assert (await mgr.sync())[f.id] == "running"
        engine.create.assert_awaited_once()
        await call(client, f.path, f.admin, "PATCH", enabled=False)
        assert (await mgr.sync())[f.id] == "stopped"
        engine.remove.assert_awaited_once_with("ours")
        engine.remove_network.assert_awaited_once()


async def test_refuse_foreign_engine(tmp_path):
    app = web.Application()

    async def version(req):
        return web.json_response({"Version": "28.0.0"})

    app.router.add_get("/version", version)
    runner = web.AppRunner(app)
    await runner.setup()
    import tempfile

    try:
        with tempfile.TemporaryDirectory(dir="/tmp") as d:
            socket = d + "/mock.sock"
            await web.UnixSite(runner, socket).start()
            with pytest.raises(EngineError):
                async with Kiri(socket):
                    pytest.fail("Unexpected engine")
    finally:
        await runner.cleanup()
