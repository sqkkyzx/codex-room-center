import argparse
import asyncio
import os
from pathlib import Path

from .engine import SOCKETS, Engine, EngineError, limits
from .manager import serve


async def main():
    parser = argparse.ArgumentParser(description="Codex Room Center • Linux container node")
    parser.add_argument(
        "--engine",
        choices=tuple(SOCKETS),
        default=os.getenv("ROOM_ENGINE", "kiri"),
        help="local engine (ROOM_ENGINE, default kiri)",
    )
    parser.add_argument("--socket", help="override the selected engine's local Unix socket")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("serve")
    sub.add_parser("version")
    load = sub.add_parser("load")
    load.add_argument("archives", nargs="+", type=Path)
    center = sub.add_parser("center")
    center.add_argument("--image", required=True)
    center.add_argument(
        "--replace",
        action="store_true",
        help="Recreate the labelled Center without touching PostgreSQL",
    )
    center.add_argument("--port", type=int, default=8080)
    center.add_argument("--network", default="bridge")
    args = parser.parse_args()
    engine = Engine(args.engine, args.socket)
    if args.cmd == "serve":
        await serve(engine)
        return
    async with engine:
        print(engine.name, engine.version, "API", engine.api_version)
        if args.cmd == "load":
            for path in args.archives:
                await engine.load(path)
                print("Loaded", path.name)
        elif args.cmd == "center":
            values = {
                k: os.environ[k]
                for k in ("PUBLIC_URL", "DATABASE_URL", "ADMIN_TOKEN", "CENTER_KEY")
            }
            values.update(
                LISTEN="0.0.0.0",
                PORT="8080",
                MODEL_BASE_URLS=os.getenv("MODEL_BASE_URLS", ""),
                ENABLE_LIVE_SEND=os.getenv("ENABLE_LIVE_SEND", "0"),
                DEDUP_SECONDS=os.getenv("DEDUP_SECONDS", "3"),
                IDLE_SECONDS=os.getenv("IDLE_SECONDS", "600"),
            )
            spec = center_spec(args.image, values, args.port, args.network)
            print("Center", await start_center(engine, spec, args.replace))


async def start_center(engine, spec, replace=False):
    existing = next((c for c in await engine.list() if "/room-center" in c.get("Names", [])), None)
    if existing:
        if not replace or (existing.get("Labels") or {}).get("io.roomcenter.service") != "center":
            raise EngineError(
                "An existing room-center cannot be replaced without the matching label and --replace"
            )
        await engine.remove(existing["Id"])
    return await engine.create("room-center", spec)


def center_spec(image, values, port, network):
    return {
        "Image": image,
        "User": "10001:10001",
        "Env": [f"{k}={v}" for k, v in values.items()],
        "ExposedPorts": {"8080/tcp": {}},
        "Labels": {"io.roomcenter.service": "center"},
        "HostConfig": {
            **limits(768, 1500),
            "NetworkMode": network,
            "RestartPolicy": {"Name": "unless-stopped"},
            "PortBindings": {"8080/tcp": [{"HostIp": "127.0.0.1", "HostPort": str(port)}]},
        },
    }


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except EngineError as exc:
        raise SystemExit(str(exc)) from None
