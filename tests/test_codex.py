"""Real Codex CLI, local scripted Responses SSE, real MCP and PostgreSQL. No model account."""

import asyncio
import json
from dataclasses import replace
from pathlib import Path

import aiohttp
from aiohttp import web
from aiohttp.test_utils import TestServer

from roomcenter.core import STORE
from runtime.worker import Worker
from tests.test_center import call, setup
from tests.test_messages import EVENT


def sse(index, item):
    base = {
        "id": f"resp_{index}",
        "object": "response",
        "model": "gpt-5.4",
        "status": "in_progress",
        "output": [],
    }
    events = [
        ("response.created", {"response": base}),
        ("response.output_item.added", {"output_index": 0, "item": item}),
        ("response.output_item.done", {"output_index": 0, "item": item}),
        (
            "response.completed",
            {
                "response": {
                    **base,
                    "status": "completed",
                    "output": [item],
                    "usage": {"input_tokens": 20, "output_tokens": 10, "total_tokens": 30},
                }
            },
        ),
    ]
    return "".join(
        f"event: {name}\ndata: " + json.dumps(dict(type=name, sequence_number=i, **params)) + "\n\n"
        for i, (name, params) in enumerate(events)
    )


def answer(index):
    return {
        "type": "message",
        "id": f"msg_{index}",
        "role": "assistant",
        "phase": "final_answer",
        "status": "completed",
        "content": [{"type": "output_text", "text": "内部结束信息，不转发。", "annotations": []}],
    }


async def test_native_codex_mcp_and_persistent_recovery(client, tmp_path):
    received = []

    async def fake(req):
        assert req.headers.get("Authorization") == "Bearer test-only-key"
        data = await req.json()
        received.append(data)
        index = len(received)
        item = answer(index)
        if index == 1:
            item = {
                "type": "function_call",
                "id": "fc_send",
                "call_id": "call_send",
                "name": "room_send",
                "namespace": "mcp__room",
                "arguments": json.dumps({"text": "来自测试的主动发言"}, ensure_ascii=False),
                "status": "completed",
            }
        if index in (4, 5):
            function = "room_history" if index == 4 else "room_remind"
            args = {"limit": 5} if index == 4 else {"seconds": 120, "note": "两分钟后查看报名人数"}
            item = {
                "type": "function_call",
                "id": f"fc_{index}",
                "call_id": f"call_{index}",
                "namespace": "mcp__room",
                "name": function,
                "arguments": json.dumps(args),
                "status": "completed",
            }
        return web.Response(text=sse(index, item), content_type="text/event-stream")

    model = web.Application()
    model.router.add_post("/responses", fake)
    async with TestServer(model) as mock, aiohttp.ClientSession() as http:
        s = client.app[STORE]
        s.cfg = replace(s.cfg, responses=str(mock.make_url("/responses")))
        f = await setup(client)
        guide = await call(
            client,
            "/api/profiles",
            f.tenant_key,
            name="阅读室",
            model="gpt-5.4",
            instructions="如实回答",
            skill="示例周末导览安排在下午四点。",
        )
        await call(client, f.path, f.admin, "PATCH", profile_id=guide["id"])
        await call(client, f.hook, **dict(EVENT, messageId="first"))
        key = (await call(client, "/node/sync", f.node))["desired"][0]["token"]
        api = str(client.make_url("/")).rstrip("/")
        worker = Worker(http, api, key, Path(tmp_path))
        try:
            async with asyncio.timeout(40):
                assert await worker.step() == 0
                thread = worker.codex.thread
        finally:
            await worker.codex.close()
        assert thread and len(received) == 2
        await call(client, f.hook, **dict(EVENT, spoken="聊点别的吧", messageId="two"))
        w = Worker(http, api, key, Path(tmp_path))
        try:
            async with asyncio.timeout(40):
                assert await w.step() == 0
                assert w.codex.thread == thread
                server_pid = w.codex.proc.pid
                await call(client, f.hook, **dict(EVENT, spoken="稍后提醒我", messageId="third"))
                assert await w.step() == 0
                assert w.codex.thread == thread and server_pid == w.codex.proc.pid
        finally:
            await w.codex.close()
        assert len(received) == 6
        assert "示例周末导览" in json.dumps(received[0]["input"], ensure_ascii=False)
        assert "wake_at" in json.dumps(received[-1]["input"])
        assert "messages" in json.dumps(
            [x for x in received[-2]["input"] if x["type"] == "function_call_output"]
        )
        assert "今天开门吗" in json.dumps(received[-1]["input"], ensure_ascii=False)
        log = await call(client, f.path + "/history", f.admin, "GET")
        assert len(log["replies"]) == 1
        assert log["replies"][0]["body"] == "来自测试的主动发言"
        assert log["replies"][0]["state"] == "preview"
        assert len(log["runs"]) == 3
        assert [run["tokens"] for run in log["runs"]] == [90, 30, 60]
        assert "每轮输入包含" in json.dumps(received[0]["input"], ensure_ascii=False)
        assert "preview" in json.dumps(
            [x for x in received[1]["input"] if x["type"] == "function_call_output"]
        )
        assert all("test-only-key" not in json.dumps(d) for d in received)
        assert all(
            t.get("name") not in ("shell", "exec_command", "apply_patch")
            for t in received[0]["tools"]
        )
