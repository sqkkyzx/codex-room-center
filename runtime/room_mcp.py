"""A narrow stdio MCP for a single room. No recipient, URL or credential arguments."""

import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
TOOLS = {
    "room_send": (
        "Send one plain text message to the bound group, or preview it in preview mode.",
        {"text": {"type": "string", "minLength": 1, "maxLength": 1800}},
        ["text"],
    ),
    "room_history": (
        "Read recent messages from this group.",
        {"limit": {"type": "integer", "minimum": 1, "maximum": 40}},
        [],
    ),
    "room_remind": (
        "Schedule one future follow-up in the same conversation. Replaces the previous reminder.",
        {
            "seconds": {"type": "integer", "minimum": 60, "maximum": 86400},
            "note": {"type": "string", "maxLength": 300},
        },
        ["seconds", "note"],
    ),
}


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def call(name, args):
    ticket = Path(os.environ["ROOM_TICKET"]).read_text().strip()
    if not ticket:
        raise ValueError("no task")
    request = urllib.request.Request(
        os.environ["ROOM_API"] + "/runtime/tools/" + name,
        headers={
            "Content-Type": "application/json",
            "Authorization": "Bearer " + os.environ["ROOM_TOKEN"],
        },
        data=json.dumps({"arguments": args, "run_id": ticket}).encode(),
    )
    client = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    with client.open(request, timeout=12) as resp:
        return json.load(resp)


def dispatch(method, params):
    if method == "initialize":
        v = params.get("protocolVersion")
        return {
            "protocolVersion": v if v in VERSIONS else VERSIONS[0],
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "room", "version": "0.1.0"},
        }
    if method == "ping":
        return {}
    if method == "tools/list":
        return {
            "tools": [
                dict(
                    name=name,
                    description=info[0],
                    inputSchema=dict(
                        type="object",
                        properties=info[1],
                        required=info[2],
                        additionalProperties=False,
                    ),
                    annotations=dict(
                        readOnlyHint=name == "room_history",
                        destructiveHint=False,
                        idempotentHint=True,
                        openWorldHint=name == "room_send",
                    ),
                )
                for name, info in TOOLS.items()
            ]
        }
    if method == "tools/call":
        name, args = params.get("name"), params.get("arguments", {})
        if name not in TOOLS or not isinstance(args, dict) or set(args) - set(TOOLS[name][1]):
            raise ValueError
        try:
            obj = call(name, args)
            return {
                "content": [{"type": "text", "text": json.dumps(obj, ensure_ascii=False)}],
                "isError": "error" in obj,
            }
        except Exception:
            return {
                "isError": True,
                "content": [{"type": "text", "text": "Operation unavailable. Do not retry."}],
            }
    raise KeyError


def main():
    for line in sys.stdin.buffer:
        rid = None
        try:
            obj = json.loads(line)
            if not isinstance(obj, dict):
                raise ValueError
            if "id" not in obj:
                continue
            rid = obj["id"]
            result = {"result": dispatch(obj["method"], obj.get("params", {}))}
        except KeyError:
            result = {"error": {"code": -32601, "message": "Unknown method"}}
        except Exception:
            result = {"error": {"code": -32602, "message": "Invalid request"}}
        print(json.dumps({"jsonrpc": "2.0", "id": rid, **result}), flush=True)


if __name__ == "__main__":
    main()
