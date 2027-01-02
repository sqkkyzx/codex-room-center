"""Real Center, PostgreSQL, Codex CLI and MCP. Both upstreams are loopback test servers."""

import asyncio
import json
import time
from dataclasses import replace

import aiohttp
from aiohttp import web
from aiohttp.test_utils import TestServer

from roomcenter import ilink
from roomcenter.core import STORE
from roomcenter.ilink_api import BASE_URL
from roomcenter.inbox import dispatch
from runtime.worker import Worker
from tests.test_center import call
from tests.test_codex import answer, sse
from tests.test_ilink_api import BOT, INBOUND, QR, QR_URL, TOKEN, USER


class LocalWeixin:
    """Serve the protocol at HTTP level. No upstream URL is ever used as a network target."""

    def __init__(self, http):
        self.http = http
        self.batches = []
        self.sent = []
        self.lifecycle = []
        self.cursor = ""

    def request(self, method, url, **kwargs):
        assert url.startswith(BASE_URL + "/ilink/bot/")
        return self.http.request(method, self.server.make_url(url.removeprefix(BASE_URL)), **kwargs)

    async def handle(self, req):
        endpoint = req.match_info["endpoint"]
        if endpoint == "get_bot_qrcode":
            assert await req.json() == {"local_token_list": []}
            return web.json_response({"qrcode": QR, "qrcode_img_content": QR_URL})
        if endpoint == "get_qrcode_status":
            assert req.query["qrcode"] == QR
            if "verify_code" not in req.query:
                return web.json_response({"status": "confirmed_but_need_verifycode"})
            assert req.query["verify_code"] == "020346"
            return web.json_response(
                {
                    "status": "confirmed",
                    "ilink_bot_id": BOT,
                    "ilink_user_id": USER,
                    "bot_token": TOKEN,
                    "baseurl": BASE_URL,
                }
            )
        assert req.headers["Authorization"] == "Bearer " + TOKEN
        data = await req.json()
        if endpoint in ("msg/notifystart", "msg/notifystop"):
            assert set(data) == {"base_info"}
            self.lifecycle.append(endpoint)
            return web.json_response({"ret": -1})  # Advisory. Never block normal messaging.
        if endpoint == "getupdates":
            assert data["get_updates_buf"] == self.cursor
            messages = self.batches.pop(0) if self.batches else []
            if messages:
                self.cursor = "fake-cursor-" + str(messages[-1]["message_id"])
            return web.json_response({"ret": 0, "get_updates_buf": self.cursor, "msgs": messages})
        assert endpoint == "sendmessage"
        self.sent.append(data["msg"])
        return web.json_response({"ret": 0})


async def bind(client, admin, tenant, node):
    start = await call(
        client,
        "/api/ilink/logins",
        admin,
        tenant_id=tenant["id"],
        name="图书馆私信",
        bot_name="阿禾",
        profile_id=tenant["profile_id"],
        node_id=node["id"],
    )
    assert start["qr_url"] == QR_URL
    path = "/api/ilink/logins/" + start["id"]

    async def wait_for(status):
        async with asyncio.timeout(5):
            while True:
                state = await call(client, path, admin, "GET")
                if state["status"] == status:
                    return state
                assert state["status"] in {"wait", "scanned"}, state
                await asyncio.sleep(0.02)

    await wait_for("need_verifycode")
    await call(client, path + "/verify", admin, code="020346")
    return await wait_for("confirmed")


def message(index, text, **extra):
    return {
        **INBOUND,
        "message_id": index,
        "context_token": f"fake-context-{index}",
        "create_time_ms": time.time_ns() // 1_000_000,
        "item_list": [{"type": 1, "text_item": {"text": text}}],
        **extra,
    }


async def test_ilink_direct_native_codex_preview_resume_and_reply(client, tmp_path, monkeypatch):
    requests = []

    async def model(req):
        assert req.headers["Authorization"] == "Bearer isolated-model-key"
        requests.append(await req.json())
        n = len(requests)
        # Responses are scripted. Only the real Codex client may run MCP tools.
        tool = {
            1: ("room_send", {"text": "仅作预览"}),
            3: ("room_history", {"limit": 4}),
            4: ("room_send", {"text": "可以，四点见。"}),
        }.get(n)
        item = answer(n)
        if tool:
            item = {
                "type": "function_call",
                "id": f"fc_{n}",
                "call_id": f"call_{n}",
                "name": tool[0],
                "namespace": "mcp__room",
                "arguments": json.dumps(tool[1], ensure_ascii=False),
                "status": "completed",
            }
        return web.Response(text=sse(n, item), content_type="text/event-stream")

    store = client.app[STORE]
    assert not store.cfg.dispatcher
    admin = store.cfg.admin
    tenant = await call(
        client, "/api/tenants", admin, name="单人演示", model_key="isolated-model-key"
    )
    node = await call(client, "/api/nodes", admin, name="单机")
    async with aiohttp.ClientSession() as http:
        weixin = LocalWeixin(http)
        remote = web.Application()
        remote.router.add_route("*", "/ilink/bot/{endpoint:.+}", weixin.handle)
        remote.router.add_post("/responses", model)
        async with TestServer(remote) as server, asyncio.timeout(75):
            weixin.server = server
            store.cfg = replace(
                store.cfg,
                responses=str(server.make_url("/responses")),
                worktool=str(server.make_url("/unused-worktool")),
            )
            monkeypatch.setattr(store, "public_client", weixin)
            login = await bind(client, admin, tenant, node)
            rid = login["room_id"]
            room = f"/api/rooms/{rid}"
            api = str(client.make_url("/")).rstrip("/")

            async def receive(*batch):
                weixin.batches.append(batch)
                async with asyncio.timeout(6):
                    while True:
                        state = await call(client, "/api/state", admin, "GET")
                        if state["rooms"][0]["pending"]:
                            return
                        await asyncio.sleep(0.05)

            async def new_worker():
                plan = await call(client, "/node/sync", node["token"])
                (job,) = plan["desired"]
                assert job["id"] == rid
                return Worker(http, api, job["token"], tmp_path)

            await call(client, room, admin, "PATCH", enabled=True)
            polling = asyncio.create_task(ilink.monitor(store, weixin))
            try:
                first = message(101, "周末能到图书馆吗？")
                await receive(first)
                worker = await new_worker()
                try:
                    assert await worker.step() == 0
                    thread = worker.codex.thread
                    assert thread and (tmp_path / "codex" / "config.toml").is_file()
                finally:
                    await worker.codex.close()
                await dispatch(store)
                assert not weixin.sent
                history = await call(client, room + "/history", admin, "GET")
                assert [r["state"] for r in history["replies"]] == ["preview"]

                await call(client, room, admin, "PATCH", live=True)
                await receive(
                    first,
                    message(102, "非本人消息", from_user_id="other@im.wechat"),
                    message(103, "我准备去借些书。"),
                    message(104, "下午四点可以吗？"),
                    message(105, "非私信", group_id="group"),
                )
                worker = await new_worker()
                try:
                    assert await worker.step() == 0
                    assert worker.codex.thread == thread
                    pid = worker.codex.proc.pid
                    assert not weixin.sent
                    await dispatch(store)
                    (sent,) = weixin.sent
                    assert (
                        sent["to_user_id"] == USER and sent["context_token"] == "fake-context-104"
                    )
                    assert sent["item_list"] == [
                        {"type": 1, "text_item": {"text": "可以，四点见。"}}
                    ]
                    await receive(message(106, "收到", to_user_id=""))
                    assert await worker.step() == 0
                    assert worker.codex.thread == thread and worker.codex.proc.pid == pid
                finally:
                    await worker.codex.close()
                await dispatch(store)
                assert len(weixin.sent) == 1
                state = await call(client, "/api/state", admin, "GET")
                history = await call(client, room + "/history", admin, "GET")
            finally:
                polling.cancel()
                await asyncio.gather(polling, return_exceptions=True)
            assert weixin.lifecycle == ["msg/notifystart", "msg/notifystop"]

    assert len(requests) == 6 and len(history["runs"]) == 3
    assert [m["kind"] for m in history["messages"]] == ["direct"] * 4
    assert [m["body"] for m in history["messages"]] == [
        "周末能到图书馆吗？",
        "我准备去借些书。",
        "下午四点可以吗？",
        "收到",
    ]
    assert [r["state"] for r in history["replies"]] == ["preview", "accepted"]
    assert history["replies"][1]["id"] == sent["client_id"]
    assert state["rooms"][0]["pending"] == 0
    assert state["rooms"][0]["thread_id"] == thread
    first_input = json.dumps(requests[0]["input"], ensure_ascii=False)
    assert "weixin-direct" in first_input and "当前只有一位微信用户" in first_input
    assert "room-chat" not in first_input
    assert "周末能到图书馆吗" in json.dumps(requests[2]["input"], ensure_ascii=False)
    for index, expected in [(1, "preview"), (3, "下午四点可以吗"), (4, "queued")]:
        tools = [i for i in requests[index]["input"] if i["type"] == "function_call_output"]
        assert expected in json.dumps(tools, ensure_ascii=False)
    # The resumed conversation is persisted under the test worker's own CODEX_HOME.
    files = list((tmp_path / "codex" / "sessions").rglob("*.jsonl"))
    assert files
    exposed = json.dumps([login, state, history, requests], ensure_ascii=False)
    exposed += "".join(f.read_text() for f in files)
    for private in (
        admin,
        tenant["token"],
        node["token"],
        BOT,
        USER,
        TOKEN,
        QR,
        QR_URL,
        "fake-context-",
        "fake-cursor-",
        "verify_code=020346",
        "isolated-model-key",
        "非本人消息",
        "非私信",
    ):
        assert private not in exposed
