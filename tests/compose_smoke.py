"""Optional isolated Docker Compose acceptance. Requires an empty, disposable Linux daemon."""

import asyncio
import ipaddress
import os
import secrets
import sys
from pathlib import Path

import aiohttp
import yaml
from aiohttp import web

from node.engine import Engine
from node.manager import ROOM
from tests.engine_memory import process_tree, pss
from tests.engine_smoke import wait_for
from tests.test_center import call, setup
from tests.test_codex import answer, sse
from tests.test_messages import EVENT


async def main():
    socket = await asyncio.to_thread(Path(os.environ["DOCKER_SOCKET"]).resolve)
    host = ipaddress.IPv4Address(os.environ["ROOM_TEST_HOST"])
    if not host.is_private or host.is_unspecified or socket == Path("/run/docker.sock"):
        raise ValueError("Use an isolated test network and a dedicated non-default Docker socket")
    root = await asyncio.to_thread(Path(os.environ["ROOM_TEST_ROOT"]).resolve)
    root.mkdir(mode=0o700, exist_ok=False)
    data = root / "data"
    data.mkdir(mode=0o700)
    envfile = root / "compose.env"
    override = root / "lab.yaml"
    api = "https://room-test.invalid"
    project = "rc-verify-" + secrets.token_hex(6)
    local = f"http://{host}:18877/v1"

    async def cli(*args):
        result = await asyncio.create_subprocess_exec(
            *map(str, args),
            env={
                "PATH": os.environ["PATH"],
                "HOME": str(root),
                "DOCKER_HOST": "unix://" + str(socket),
            },
        )
        if await result.wait():
            raise RuntimeError("Test command failed")

    async def compose(*args):
        await cli(
            "docker",
            "--host",
            "unix://" + str(socket),
            "compose",
            "-p",
            project,
            "--env-file",
            envfile,
            "-f",
            "deploy/compose.yaml",
            "-f",
            override,
            *args,
        )

    await cli(sys.executable, "-m", "scripts.new_config", envfile, "--compose", "--url", api)
    admin = dict(s.split("=", 1) for s in envfile.read_text().splitlines())["ADMIN_TOKEN"]
    with envfile.open("a") as f:
        f.write(
            f"DOCKER_SOCKET={socket}\nROOM_DATA={data}\nROOM_CENTER_PORT=18881\n"
            f"ROOM_POSTGRES_IMAGE={os.environ['ROOM_TEST_PG_IMAGE']}\n"
            f"MODEL_BASE_URLS=https://api.openai.com/v1,{local}\n"
        )
    # The isolated daemon has no public ingress or external DNS. Use a second lab-only port.
    override.write_text(
        yaml.safe_dump(
            {
                "services": {
                    "center": {"ports": [f"{host}:18882:8080"]},
                    "node": {
                        "environment": {
                            "CENTER_URL": "http://center:8080",
                            "RUNTIME_URL": f"http://{host}:18882",
                            "ALLOW_PRIVATE_HTTP": "1",
                        }
                    },
                }
            }
        )
    )
    calls = []

    async def model(req):
        assert req.headers["Authorization"] == "Bearer compose-test-only"
        payload = await req.json()
        calls.append(payload["model"])
        return web.Response(
            text=sse(len(calls), answer(len(calls))), content_type="text/event-stream"
        )

    app = web.Application()
    app.router.add_post("/v1/responses", model)
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    await web.TCPSite(runner, str(host), 18877).start()
    async with Engine("docker", str(socket)) as engine:
        if await engine.list():
            raise ValueError("Test daemon must be empty")
        try:
            await compose("config", "-q")
            await compose("up", "--pull", "never", "--wait", "--wait-timeout", "120", "-d")
            assert len(await engine.list()) == 2
            async with aiohttp.ClientSession(base_url="http://127.0.0.1:18881") as http:
                f = await setup(http, admin_key=admin, public_url=api)
                provider = await call(
                    http,
                    "/api/providers",
                    f.tenant_key,
                    name="test",
                    api_key="compose-test-only",
                    base_url=local,
                    model="gpt-5.4",
                )
                await call(http, "/api/providers/" + provider["id"] + "/default", f.tenant_key)
                envfile.write_text(
                    envfile.read_text().replace("ROOM_NODE_TOKEN=\n", f"ROOM_NODE_TOKEN={f.node}\n")
                )
                await compose("--profile", "node", "up", "--pull", "never", "-d", "--wait")
                await call(http, f.hook, **dict(EVENT, messageId="compose-only"))

                async def finished():
                    room = (await call(http, "/api/state", admin, "GET"))["rooms"][0]
                    assert not room["fault"]
                    return room["thread_id"] and not room["pending"] and not room["active_run"]

                await wait_for(finished, 80)
                containers = await engine.list()
                assert len(containers) == 4 and calls == ["gpt-5.4"]
                for ctr in containers:
                    info = await engine.request("GET", "/containers/" + ctr["Id"] + "/json")
                    service = ctr["Labels"].get("com.docker.compose.service")
                    mounts = {m["Destination"] for m in info["Mounts"]}
                    assert ("/var/run/docker.sock" in mounts) == (service == "node")
                    if service == "node":
                        pid = info["State"]["Pid"]
                        used = await asyncio.to_thread(lambda pid=pid: pss(process_tree(pid)))
                        print(f"Compose node PSS: {used:.2f} MiB", flush=True)
                    if not service:
                        assert ctr["Labels"][ROOM] == f.id and "/data" in mounts
                        assert info["HostConfig"]["Memory"] == 640 * 1024 * 1024
                assert (data / f.id / "codex").is_dir()
                await call(http, f.path, admin, "PATCH", enabled=False)

                async def retired():
                    return len(await engine.list()) == 3

                await wait_for(retired, 40)
                print(
                    "Compose bootstrap, registration, isolated node, real Codex turn and retirement. PASS",
                    flush=True,
                )
        finally:
            await runner.cleanup()
            await compose("--profile", "node", "down", "--volumes")
        assert not await engine.list()


if __name__ == "__main__":
    asyncio.run(main())
