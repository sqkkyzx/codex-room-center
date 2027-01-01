"""Linux-only comparison on a disposable daemon. See docs/testing.md before using it."""

import asyncio
import json
import os
from pathlib import Path
from statistics import median

from aiohttp import web

from node.manager import ROOM, Manager
from tests.test_center import call, setup
from tests.test_codex import answer, sse
from tests.test_messages import EVENT

N = 10


def process_tree(pid):
    """Read only the descendants of a specific test container's init process."""
    pids = set()
    pending = [pid]
    while pending:
        current = pending.pop()
        if current in pids:
            continue
        pids.add(current)
        for children in Path(f"/proc/{current}/task").glob("*/children"):
            try:
                pending.extend(map(int, children.read_text().split()))
            except (FileNotFoundError, ProcessLookupError):
                continue
    return pids


def group(pid):
    entry = Path(f"/proc/{pid}/cgroup").read_text()
    path = next(line[3:] for line in entry.splitlines() if line.startswith("0::"))
    if path in ("", "/") or ".." in path.split("/"):
        raise ValueError("Use an isolated service cgroup on cgroup v2")
    return Path("/sys/fs/cgroup") / path.lstrip("/")


def pss(pids):
    total = 0
    for pid in pids:
        try:
            lines = Path(f"/proc/{pid}/smaps_rollup").read_text().splitlines()
        except (FileNotFoundError, ProcessLookupError):
            continue
        total += sum(int(line.split()[1]) for line in lines if line.startswith("Pss:"))
    return total / 1024


def working_set(cg):
    stats = dict(line.split() for line in (cg / "memory.stat").read_text().splitlines())
    return (int((cg / "memory.current").read_text()) - int(stats["inactive_file"])) / 2**20


def snapshot(roots):
    # The operator must provide the PID of this dedicated daemon, in its own systemd unit.
    daemon = int(os.environ["ROOM_TEST_ENGINE_PID"])
    unit = group(daemon)
    if unit.name in ("supervisor", "kiri-host"):
        unit = unit.parent
    if not unit.name.endswith(".service") or unit.name in ("docker.service", "kiri.service"):
        raise ValueError("Use a dedicated test service")
    populations = {name: process_tree(pid) for name, pid in roots.items()}
    apps = set().union(*populations.values())
    engine = {
        int(pid) for path in unit.rglob("cgroup.procs") for pid in path.read_text().split()
    } - apps
    assert daemon in engine
    rooms = [name for name in roots if name.startswith("room-") and name != "room-center"]
    room_pids = set().union(*(populations[name] for name in rooms))
    single = [pss(populations[name]) for name in rooms]
    values = {
        "daemon": pss(engine),
        "center": pss(populations.get("room-center", set())),
        "postgres": pss(populations.get("rc-check-pg", set())),
        "rooms": sum(single),
        "smallest_room": min(single, default=0),
        "largest_room": max(single, default=0),
        "room_processes": len(room_pids),
        "engine_processes": len(engine),
    }
    values["total"] = sum(values[k] for k in ("daemon", "rooms", "center", "postgres"))
    # Only compare per-room cgroups where each init process has a distinct memory limit.
    groups = {group(roots[name]) for name in rooms}
    if len(groups) == len(rooms) and all(
        (g / "memory.max").read_text().strip() == str(640 * 2**20) for g in groups
    ):
        values["rooms_cgroup_working"] = sum(working_set(g) for g in groups)
    return values


async def measure(engine, stage, count):
    roots = {}
    for ctr in await engine.list():
        name = ctr["Names"][0].lstrip("/")
        assert name in ("rc-check-pg", "room-center") or (ctr.get("Labels") or {}).get(ROOM)
        info = await engine.request("GET", "/containers/" + ctr["Id"] + "/json")
        assert info["State"]["Running"] and info["State"]["Pid"] > 1
        roots[name] = info["State"]["Pid"]
    assert len(roots) == count + (0 if stage == "empty" else 2)
    series = []
    for _ in range(5):
        await asyncio.sleep(0.5)
        series.append(await asyncio.to_thread(snapshot, roots))
    record = {key: round(median(s[key] for s in series), 2) for key in series[0]}
    record.update(engine=engine.kind, version=engine.version, stage=stage, containers=count)
    print("MEMORY_MIB " + json.dumps(record, sort_keys=True), flush=True)
    return record


class Trial:
    """Run the same batch through all ten real app servers; pause the local response for sampling."""

    def __init__(self):
        self.requests = 0
        self.step = 0
        self.release = asyncio.Event()
        self.entered = asyncio.Event()
        self.tools_ready = asyncio.Event()

    async def respond(self, req):
        assert req.headers["Authorization"] == "Bearer test-only-key"
        data = await req.json()
        self.requests += 1
        i = self.requests
        assert data["stream"] and data["model"] == "gpt-5.4"
        if self.step == 1 and i <= N * 2:
            if i == N * 2:
                self.tools_ready.set()
            await asyncio.wait_for(self.tools_ready.wait(), 60)
            item = {
                "type": "function_call",
                "id": f"fc_{i}",
                "call_id": f"call_{i}",
                "name": "room_history",
                "namespace": "mcp__room",
                "arguments": json.dumps({"limit": 5}),
                "status": "completed",
            }
        else:
            # A tool call yields a second request. Wait for that call in each thread.
            if self.step == 1:
                assert "function_call_output" in json.dumps(data["input"])
            if i == N * (1 if self.step == 0 else self.step + 2):
                self.entered.set()
            await asyncio.wait_for(self.release.wait(), 80)
            item = answer(i)
        return web.Response(text=sse(i, item), content_type="text/event-stream")

    async def exercise(self, engine, http, admin, api, policy, wait_for):
        node = await call(http, "/api/nodes", admin, name="memory-test", capacity=N)
        f = await setup(http, mode="always", admin_key=admin, public_url=api, shared_node=node)
        rooms = [(f.path, EVENT)]
        for i in range(1, N):
            label = f"阅读小组{i}"
            room = await call(
                http,
                "/api/rooms",
                admin,
                tenant_id=f.tenant["id"],
                channel_id=f.channel["id"],
                profile_id=f.tenant["profile_id"],
                node_id=node["id"],
                group_name=label,
                remark=label,
                mode="always",
            )
            path = "/api/rooms/" + room["id"]
            await call(http, path, admin, "PATCH", enabled=True)
            rooms.append((path, dict(EVENT, groupName=label, groupRemark=label)))
        manager = Manager(engine, policy, api, node["token"], http)

        async def state():
            rows = (await call(http, "/api/state", admin, "GET"))["rooms"]
            assert len(rows) == N and not any(r["fault"] for r in rows)
            return rows

        async def ready():
            assert "failed" not in (await manager.sync()).values()
            return all(r["agent_seen"] and not r["thread_id"] for r in await state())

        async def settled():
            rows = await state()
            return all(r["thread_id"] and not r["pending"] and not r["active_run"] for r in rows)

        async def send(index, event, text):
            await call(http, f.hook, **dict(event, spoken=text, messageId=f"m{self.step}-{index}"))

        try:
            await measure(engine, "base", 0)
            await wait_for(ready, 80)
            await measure(engine, "cold", N)
            messages = ["今天开门吗？", "看看之前的发言。", "图书、摄影和周末活动安排。" * 320]
            if os.getenv("ROOM_TEST_LONG") == "1":
                messages.extend(
                    f"第{i}条补充，" + "周末借书，下午在图书馆见。如果天气好就去公园拍照。" * 4
                    for i in range(4, 51)
                )
            checkpoints = {
                1: "active",
                2: "after_mcp",
                3: "long_input",
                10: "turn_10",
                25: "turn_25",
                50: "turn_50",
            }
            for step, text in enumerate(messages):
                self.step = step
                self.entered.clear()
                self.release.clear()
                await asyncio.gather(*(send(i, e, text) for i, (_, e) in enumerate(rooms)))
                await asyncio.wait_for(self.entered.wait(), 60)
                rows = await state()
                assert (
                    all(r["active_run"] for r in rows) and len({r["thread_id"] for r in rows}) == N
                )
                if step == 0:
                    threads = {r["id"]: r["thread_id"] for r in rows}
                else:
                    assert threads == {r["id"]: r["thread_id"] for r in rows}
                turn = step + 1
                if turn in checkpoints:
                    await measure(engine, checkpoints[turn], N)
                self.release.set()
                await wait_for(settled, 30)
                assert self.requests == N * (turn + (turn >= 2))
                if turn in (3, 50):
                    await asyncio.sleep(22)
                    await measure(engine, "warm" if turn == 3 else "warm_50", N)
            for path, _ in rooms:
                await call(http, path, admin, "PATCH", mode="adaptive")

            async def idle():
                await manager.sync()
                return not any((c.get("Labels") or {}).get(ROOM) for c in await engine.list())

            start = asyncio.get_running_loop().time()
            await wait_for(idle, 180)
            print(
                "TEN_RETIRED_SECONDS",
                round(asyncio.get_running_loop().time() - start, 2),
                flush=True,
            )
            assert threads == {r["id"]: r["thread_id"] for r in await state()}
            await measure(engine, "reclaimed", 0)
        finally:
            self.release.set()
            for path, _ in rooms:
                await call(http, path, admin, "PATCH", enabled=False)
            await manager.sync()
