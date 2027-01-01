"""WorkTool Enterprise WeChat commands. Submission never implies delivery."""

import aiohttp


class WorkToolError(Exception):
    """Safe to log without exposing robot IDs, recipients or message content."""


class WorkTool:
    def __init__(self, session: aiohttp.ClientSession, base_url: str, robot_id: str):
        self._session = session
        self._base_url = base_url.rstrip("/")
        self._robot_id = robot_id

    async def _request(self, method: str, path: str, *, params=None, body=None) -> object:
        # A redirect could replay the POST. A lost response may mean it already ran.
        try:
            async with self._session.request(
                method,
                self._base_url + path,
                params={"robotId": self._robot_id, **(params or {})},
                json=body,
                allow_redirects=False,
            ) as response:
                if response.status != 200:
                    raise WorkToolError("WorkTool HTTP request failed")
                result = await response.json(content_type=None)
        except WorkToolError:
            raise
        except Exception:
            # aiohttp errors may include the full URL, including robotId.
            raise WorkToolError("WorkTool request or response error") from None

        if not isinstance(result, dict) or str(result.get("code")) not in ("0", "200"):
            raise WorkToolError("WorkTool did not confirm the request")
        return result.get("data")

    async def send(self, target: str, text: str, *, mention: str | None = None) -> str | None:
        """Submit once and return the command ID if supplied by WorkTool."""
        if not all(isinstance(s, str) and s.strip() for s in (target, text)):
            raise WorkToolError("Invalid WorkTool text command")
        item = {"type": 203, "titleList": [target], "receivedContent": text}
        if mention:
            item["atList"] = [mention]
        data = await self._request(
            "POST",
            "/wework/sendRawMessage",
            body={
                "socketType": 2,
                "list": [item],
            },
        )
        if isinstance(data, dict):
            data = data.get("messageId")
        if type(data) in (str, int):
            return str(data).strip() or None
        return None

    async def status(self, command_id: str) -> str:
        """Query execution once. An empty result is pending, never a retry signal."""
        if not isinstance(command_id, str) or not command_id.strip():
            raise WorkToolError("Missing WorkTool command ID")
        rows = await self._request(
            "GET",
            "/robot/rawMsg/list",
            params={"messageId": command_id, "page": 1, "size": 10, "sort": "run_time,desc"},
        )
        if isinstance(rows, dict):
            rows = rows.get("list")
        if not isinstance(rows, list):
            raise WorkToolError("Invalid WorkTool execution response")
        for row in rows:
            if not isinstance(row, dict) or type(row.get("messageId")) not in (str, int):
                raise WorkToolError("Invalid WorkTool execution record")
            if str(row["messageId"]) != command_id:
                continue
            if (
                row.get("robotId", self._robot_id) != self._robot_id
                or str(row.get("type", 203)) != "203"
            ):
                continue
            code = str(row.get("rawSuccess"))
            if not code.isascii() or not code.isdigit():
                raise WorkToolError("Invalid WorkTool execution code")
            return "succeeded" if code == "0" else "failed"
        return "pending"
