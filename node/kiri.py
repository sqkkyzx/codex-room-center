"""A small, local Kiri client. Never submit arbitrary caller-provided container specs."""

from __future__ import annotations

import json
import os
from pathlib import Path
from urllib.parse import quote

import aiohttp


class EngineError(Exception):
    pass


class Kiri:
    def __init__(self, socket="/run/kiri/docker.sock"):
        self.socket = socket

    async def __aenter__(self):
        self.http = aiohttp.ClientSession(
            connector=aiohttp.UnixConnector(path=self.socket),
            cookie_jar=aiohttp.DummyCookieJar(),
            timeout=aiohttp.ClientTimeout(total=90),
        )
        try:
            result = await self.request("GET", "/version")
            if not isinstance(result, dict) or not result.get("KiriVersion"):
                raise EngineError("A Kiri Engine socket is required")
            self.version = result["KiriVersion"]
        except BaseException:
            await self.http.close()
            raise
        return self

    async def __aexit__(self, *args):
        await self.http.close()

    async def request(self, method, path, *, ok=(200,), **kwargs):
        api = "" if path == "/version" else "/v1.48"
        async with self.http.request(
            method, "http://localhost" + api + path, allow_redirects=False, **kwargs
        ) as r:
            if r.status not in ok:
                raise EngineError(f"{method} {path} returned {r.status}")
            data = await r.read()
            if not data or r.status == 404:
                return None
            if path == "/images/load":
                events = [json.loads(line) for line in data.splitlines() if line]
                if any("error" in e or "errorDetail" in e for e in events):
                    raise EngineError("Kiri rejected image archive")
                return events
            return json.loads(data)

    async def load(self, path: Path):
        # Upload locally built, trusted archives only.
        with path.open("rb") as f:
            return await self.request(
                "POST",
                "/images/load",
                params={"quiet": "1"},
                data=f,
                headers={"Content-Type": "application/x-tar"},
            )

    async def list(self):
        return await self.request("GET", "/containers/json", params={"all": "true"})

    async def create(self, name, spec):
        data = await self.request(
            "POST", "/containers/create", ok=(201,), params={"name": name}, json=spec
        )
        cid = data["Id"]
        await self.request("POST", "/containers/" + quote(cid, safe="") + "/start", ok=(204, 304))
        return cid

    async def remove(self, cid):
        prefix = "/containers/" + quote(cid, safe="")
        await self.request("POST", prefix + "/stop", params={"t": "8"}, ok=(204, 304, 404))
        await self.request("DELETE", prefix, ok=(204, 404))

    async def network(self, name, labels):
        current = await self.request("GET", "/networks/" + name, ok=(200, 404))
        if current is None:
            await self.request(
                "POST",
                "/networks/create",
                ok=(201,),
                json={"Name": name, "Driver": "bridge", "CheckDuplicate": True, "Labels": labels},
            )
        elif any(current.get("Labels", {}).get(k) != v for k, v in labels.items()):
            raise EngineError("Network ownership mismatch")

    async def remove_network(self, name, labels):
        current = await self.request("GET", "/networks/" + name, ok=(200, 404))
        if current and all(current.get("Labels", {}).get(k) == v for k, v in labels.items()):
            await self.request("DELETE", "/networks/" + name, ok=(204, 404))


def limits(memory_mib=640, cpu_millis=1000):
    return {
        "ReadonlyRootfs": True,
        "Memory": memory_mib * 1024 * 1024,
        "NanoCpus": cpu_millis * 1_000_000,
        "PidsLimit": 192,
        "CapDrop": ["ALL"],
        "SecurityOpt": ["no-new-privileges:true"],
        "Tmpfs": {"/tmp": "rw,nosuid,nodev,size=96m,mode=1777"},
    }


def data_folder(root, rid):
    path = root / rid
    if path.is_symlink():
        raise EngineError("Invalid room folder")
    path.mkdir(mode=0o700, exist_ok=True)
    if not path.is_dir() or path.resolve().parent != root:
        raise EngineError("Invalid room folder")
    if os.geteuid() == 0:
        os.chown(path, 10001, 10001)
    if path.stat().st_uid != 10001:
        raise EngineError("Room data must belong to uid 10001")
    path.chmod(0o700)
    return path
