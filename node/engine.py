"""Local Linux engines. The operator selects exactly one daemon via its Unix socket."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from urllib.parse import quote

import aiohttp


class EngineError(Exception):
    pass


SOCKETS = {"kiri": "/run/kiri/docker.sock", "docker": "/var/run/docker.sock"}


def socket_path(kind, explicit=None):
    if kind not in SOCKETS:
        raise EngineError("Choose kiri or docker with ROOM_ENGINE or --engine")
    path = explicit if explicit is not None else os.getenv(kind.upper() + "_SOCKET", SOCKETS[kind])
    if not path or not os.path.isabs(path) or "\x00" in path:
        raise EngineError("Use an absolute path to a local Unix socket")
    return path


def api_minor(version):
    if not isinstance(version, str) or not re.fullmatch(r"1\.[0-9]{1,3}", version):
        raise EngineError("Invalid Docker API version")
    return int(version.split(".")[1])


def identify(kind, result):
    if not isinstance(result, dict):
        raise EngineError("Invalid engine version response")
    if kind == "kiri":
        version = result.get("KiriVersion")
        if not isinstance(version, str) or not version:
            raise EngineError("Expected Kiri. Select --engine docker to use Docker Engine")
        return version, "1.48"
    components = result.get("Components")
    if (
        kind != "docker"
        or result.get("KiriVersion")
        or result.get("Os") != "linux"
        or not isinstance(result.get("Version"), str)
        or not result["Version"]
        or not isinstance(components, list)
        or not any(isinstance(c, dict) and c.get("Name") == "Engine" for c in components)
    ):
        raise EngineError("Expected a Linux Docker Engine socket")
    version = min(57, api_minor(result.get("ApiVersion")))
    if version < max(41, api_minor(result.get("MinAPIVersion", "1.41"))):
        raise EngineError("Docker daemon must support an API version between 1.41 and 1.57")
    return result["Version"], f"1.{version}"


class Engine:
    def __init__(self, kind, socket=None):
        self.kind = kind
        self.name = {"kiri": "Kiri", "docker": "Docker"}.get(kind)
        self.socket = socket_path(kind, socket)

    async def __aenter__(self):
        self.http = aiohttp.ClientSession(
            connector=aiohttp.UnixConnector(path=self.socket),
            cookie_jar=aiohttp.DummyCookieJar(),
            timeout=aiohttp.ClientTimeout(total=90),
        )
        try:
            result = await self.request("GET", "/version")
            self.version, self.api_version = identify(self.kind, result)
        except BaseException:
            await self.http.close()
            raise
        return self

    async def __aexit__(self, *args):
        await self.http.close()

    async def request(self, method, path, *, ok=(200,), **kwargs):
        api = "" if path == "/version" else "/v" + self.api_version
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
                    raise EngineError(f"{self.name} rejected image archive")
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
            config = {"Name": name, "Driver": "bridge", "Labels": labels}
            if self.kind == "kiri" or api_minor(self.api_version) < 44:
                config["CheckDuplicate"] = True
            await self.request(
                "POST",
                "/networks/create",
                ok=(201,),
                json=config,
            )
        elif any((current.get("Labels") or {}).get(k) != v for k, v in labels.items()):
            raise EngineError("Network ownership mismatch")

    async def remove_network(self, name, labels):
        current = await self.request("GET", "/networks/" + name, ok=(200, 404))
        if current and all((current.get("Labels") or {}).get(k) == v for k, v in labels.items()):
            await self.request("DELETE", "/networks/" + name, ok=(204, 404))


def limits(memory_mib=640, cpu_millis=1000):
    return {
        "ReadonlyRootfs": True,
        "Memory": memory_mib * 1024 * 1024,
        "NanoCpus": cpu_millis * 1_000_000,
        "PidsLimit": 192,
        "CapDrop": ["ALL"],
        "SecurityOpt": ["no-new-privileges=true"],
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
