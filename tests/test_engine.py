"""Client-side checks never require access to a machine's container socket."""

import asyncio
import os
import signal
import sys
import tempfile

import pytest
from aiohttp import web

from node.engine import Engine, EngineError, identify, socket_path
from tests.engine_smoke import container_ip

VERSION = {
    "Version": "29.10.2",
    "ApiVersion": "1.57",
    "MinAPIVersion": "1.40",
    "Os": "linux",
    "Components": [{"Name": "Engine"}],
}


def test_explicit_local_engine_selection(monkeypatch):
    monkeypatch.delenv("KIRI_SOCKET", raising=False)
    monkeypatch.delenv("DOCKER_SOCKET", raising=False)
    monkeypatch.setenv("DOCKER_HOST", "tcp://unused.invalid:2376")
    assert socket_path("kiri") == "/run/kiri/docker.sock"
    assert socket_path("docker") == "/var/run/docker.sock"
    monkeypatch.setenv("KIRI_SOCKET", "/tmp/kiri.sock")
    monkeypatch.setenv("DOCKER_SOCKET", "/tmp/docker.sock")
    assert socket_path("kiri") == "/tmp/kiri.sock"
    assert socket_path("docker") == "/tmp/docker.sock"
    assert socket_path("docker", "/test.sock") == "/test.sock"
    for kind, path in (("auto", None), ("docker", "tcp://example.org"), ("kiri", "example.sock")):
        with pytest.raises(EngineError):
            Engine(kind, path)


@pytest.mark.parametrize(
    "version,expected", [("1.41", "1.41"), ("1.47", "1.47"), ("1.57", "1.57"), ("1.61", "1.57")]
)
def test_api_negotiation(version, expected):
    assert identify("docker", {**VERSION, "ApiVersion": version}) == ("29.10.2", expected)
    assert identify("kiri", {"KiriVersion": "0.3.4", "ApiVersion": "1.48"}) == ("0.3.4", "1.48")
    with pytest.raises(EngineError):
        identify("kiri", VERSION)


@pytest.mark.parametrize(
    "change",
    [
        {"KiriVersion": "0.3.4"},
        {"Components": []},
        {"Components": [{"Name": "Podman Engine"}]},
        {"Os": "windows"},
        {"ApiVersion": "1.39"},
        {"MinAPIVersion": "1.58"},
        {"MinAPIVersion": "1.48", "ApiVersion": "1.47"},
        {"ApiVersion": "1.57x"},
        {"ApiVersion": None},
    ],
)
def test_reject_incompatible_daemon(change):
    with pytest.raises(EngineError):
        identify("docker", {**VERSION, **change})


async def test_docker_socket_contract(monkeypatch, tmp_path):
    app = web.Application()
    archive = tmp_path / "image.tar"
    archive.write_bytes(b"synthetic-archive")
    requests = []
    labels = {"node": "test", "room": "one"}

    async def api(req):
        requests.append((req.method, req.path))
        if req.path == "/version":
            return web.json_response(VERSION)
        if not req.path.startswith("/v1.57/"):
            raise web.HTTPBadRequest()
        if req.path.endswith("/images/load"):
            assert await req.read() == archive.read_bytes()
            return web.json_response({"stream": "Loaded image"})
        if req.path.endswith("/containers/json"):
            assert req.query["all"] == "true"
            return web.json_response([])
        if req.path.endswith("/networks/lab"):
            raise web.HTTPNotFound()
        if req.path.endswith("/networks/foreign"):
            return web.json_response({"Labels": None})
        if req.path.endswith("/networks/create"):
            assert await req.json() == dict(Name="lab", Driver="bridge", Labels=labels)
            return web.json_response({"Id": "net1"}, status=201)
        if req.path.endswith("/containers/create"):
            assert req.query["name"] == "agent" and (await req.json())["Image"] == "test:dev"
            return web.json_response({"Id": "ctr1"}, status=201)
        return web.Response(status=204)

    app.router.add_route("*", "/{rest:.*}", api)
    runner = web.AppRunner(app)
    with tempfile.TemporaryDirectory(dir="/tmp") as d:
        await runner.setup()
        try:
            sock = d + "/test.sock"
            await web.UnixSite(runner, sock).start()
            monkeypatch.setenv("DOCKER_SOCKET", sock)
            async with Engine("docker") as e:
                assert e.version == "29.10.2" and e.api_version == "1.57"
                await e.load(archive)
                assert await e.list() == []
                with pytest.raises(EngineError):
                    await e.network("foreign", labels)
                await e.remove_network("foreign", labels)
                await e.network("lab", labels)
                cid = await e.create("agent", dict(Image="test:dev"))
                await e.remove(cid)
                assert requests[-3:] == [
                    ("POST", "/v1.57/containers/ctr1/start"),
                    ("POST", "/v1.57/containers/ctr1/stop"),
                    ("DELETE", "/v1.57/containers/ctr1"),
                ]
                assert not any(m == "DELETE" and "foreign" in p for m, p in requests)
        finally:
            await runner.cleanup()
    assert (
        container_ip({"NetworkSettings": {"Networks": {"bridge": {"IPAddress": "172.17.0.3"}}}})
        == "172.17.0.3"
    )


@pytest.mark.skipif(os.name != "posix", reason="Linux container signal contract")
async def test_runtime_sigterm_exits_cleanly():
    script = """
import asyncio
from runtime.worker import serve_until_stopped
class W:
    async def serve(self):
        try:
            print("ready",flush=True)
            await asyncio.Future()
        finally:
            print("closed",flush=True)
asyncio.run(serve_until_stopped(W()))
"""
    proc = await asyncio.create_subprocess_exec(
        sys.executable, "-c", script, stdout=asyncio.subprocess.PIPE
    )
    try:
        async with asyncio.timeout(8):
            assert await proc.stdout.readline() == b"ready\n"
            proc.send_signal(signal.SIGTERM)
            assert await proc.stdout.readline() == b"closed\n"
            assert await proc.wait() == 0
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
