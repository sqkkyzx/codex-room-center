"""Poll the trusted Center and reconcile only this node's managed containers."""

import asyncio
import fcntl
import hashlib
import logging
import os
import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

import aiohttp

from .engine import EngineError, data_folder, limits

OWNER = "io.roomcenter.node"
ROOM = "io.roomcenter.room"
SPEC = "io.roomcenter.spec"
IDENTITY = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$")


def check_url(url):
    parts = urlsplit(url)
    if (
        not parts.hostname
        or parts.query
        or parts.fragment
        or parts.username
        or (
            parts.scheme != "https"
            and not (
                parts.scheme == "http"
                and (
                    parts.hostname in ("127.0.0.1", "localhost", "::1")
                    or os.getenv("ALLOW_PRIVATE_HTTP") == "1"
                )
            )
        )
    ):
        raise ValueError(
            "Use HTTPS for Center, or explicitly allow HTTP for an isolated private test"
        )
    return url.rstrip("/")


@dataclass(frozen=True)
class Policy:
    root: Path
    image: str
    runtime_url: str
    memory_mib: int = 640
    cpu_millis: int = 1000

    def revision(self, job):
        content = f"{self}|{job['generation']}|{job['token']}"
        return hashlib.sha256(content.encode()).hexdigest()[:24]

    def spec(self, node, job, network, folder):
        return {
            "Image": self.image,
            "User": "10001:10001",
            "Labels": {OWNER: node, ROOM: job["id"], SPEC: self.revision(job)},
            "Env": [
                "ROOM_API=" + self.runtime_url,
                "ROOM_TOKEN=" + job["token"],
                "HOME=/data/home",
            ],
            "HostConfig": {
                **limits(self.memory_mib, self.cpu_millis),
                "NetworkMode": network,
                "Binds": [f"{folder}:/data:rw"],
            },
        }


class Manager:
    def __init__(self, engine, policy, api, key, http):
        self.engine = engine
        self.policy = policy
        self.api = api
        self.key = key
        self.http = http
        self.states = {}
        self.nid = None
        self.problem = False

    async def sync(self):
        async with self.http.post(
            self.api + "/node/sync",
            json={"rooms": self.states, "error": self.problem},
            headers={"Authorization": "Bearer " + self.key},
            allow_redirects=False,
        ) as r:
            if r.status != 200:
                raise EngineError("Center sync failed")
            plan = await r.json()
        nid = plan["node"]
        if not IDENTITY.fullmatch(nid) or self.nid not in (None, nid):
            raise EngineError("Unexpected node id")
        self.nid = nid
        if any(
            not IDENTITY.fullmatch(job["id"])
            or not isinstance(job.get("generation"), int)
            or not re.fullmatch(r"[a-zA-Z0-9_.-]{50,140}", job["token"])
            for job in plan["desired"]
        ):
            raise EngineError("Invalid assignment")
        wanted = {job["id"]: job for job in plan["desired"]}
        try:
            inventory = await self.engine.list()
        except Exception:
            self.problem = True
            raise
        actual = {}
        for container in inventory:
            labels = container.get("Labels") or {}
            rid = labels.get(ROOM, "")
            if labels.get(OWNER) == nid and IDENTITY.fullmatch(rid):
                actual[rid] = container
        self.problem = False
        self.states = {}
        # Remove retired instances before starting new ones to respect capacity.
        for rid in sorted(set(actual) | set(wanted), key=lambda k: k in wanted):
            job = wanted.get(rid)
            old = actual.get(rid)
            labels = {OWNER: nid, ROOM: rid}
            network = "roomnet-" + rid
            try:
                if old:
                    if (
                        job
                        and old.get("State") == "running"
                        and old["Labels"].get(SPEC) == self.policy.revision(job)
                    ):
                        self.states[rid] = "running"
                        continue
                    await self.engine.remove(old["Id"])
                if not job:
                    await self.engine.remove_network(network, labels)
                    self.states[rid] = "stopped"
                    continue
                folder = await asyncio.to_thread(data_folder, self.policy.root, rid)
                await self.engine.network(network, labels)
                await self.engine.create("room-" + rid, self.policy.spec(nid, job, network, folder))
                self.states[rid] = "starting"
            except (EngineError, OSError, aiohttp.ClientError, ValueError) as exc:
                self.states[rid] = "failed"
                logging.error(
                    "Room %s reconcile failed: %s",
                    rid,
                    str(exc) if isinstance(exc, EngineError) else type(exc).__name__,
                )
        return self.states


def enter_root():
    root = Path(os.getenv("ROOM_DATA", "/var/lib/room-node")).resolve()
    if ":" in str(root) or root == Path("/"):
        raise ValueError("Unsafe ROOM_DATA")
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    if root.stat().st_mode & 0o022:
        raise ValueError("ROOM_DATA must not be writable by other users")
    lock = (root / ".lock").open("a")
    fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    return root, lock


async def serve(engine):
    if not os.getenv("NODE_TOKEN"):
        raise ValueError("Register a node in Center and configure its NODE_TOKEN")
    root, lock = enter_root()
    api = check_url(os.environ["CENTER_URL"])
    cfg = Policy(
        root,
        os.environ["RUNTIME_IMAGE"],
        check_url(os.getenv("RUNTIME_URL", api)),
        int(os.getenv("MEMORY_MIB", "640")),
        int(os.getenv("CPU_MILLIS", "1000")),
    )
    if cfg.memory_mib < 256 or cfg.cpu_millis < 100:
        raise ValueError("Invalid limits")
    with lock:
        async with (
            engine,
            aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=12)) as http,
        ):
            manager = Manager(engine, cfg, api, os.environ["NODE_TOKEN"], http)
            while True:
                try:
                    await manager.sync()
                except (OSError, EngineError, aiohttp.ClientError, ValueError) as exc:
                    logging.error("Node sync failed (%s)", type(exc).__name__)
                await asyncio.sleep(4)
