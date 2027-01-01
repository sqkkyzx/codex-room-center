import traceback
import unittest
from unittest.mock import patch

import aiohttp
from aiohttp import web
from aiohttp.test_utils import TestServer

from roomcenter.worktool import WorkTool, WorkToolError

ROBOT = "robot+secret&value"
GROUP = "演示群"
TEXT = "原文\n第二行"
COMMAND = "1784417250785046528"


class WorkToolTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.calls = []
        self.reply = {"code": 200, "data": COMMAND}

        async def handle(request):
            body = await request.json() if request.can_read_body else None
            self.calls.append((request.method, request.path, dict(request.query), body))
            if isinstance(self.reply, web.Response):
                return self.reply
            return web.json_response(self.reply)

        app = web.Application()
        app.router.add_route("*", "/{path:.*}", handle)
        server = TestServer(app)
        await server.start_server()
        self.addAsyncCleanup(server.close)
        self.session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=2))
        self.addAsyncCleanup(self.session.close)
        self.client = WorkTool(self.session, str(server.make_url("/")), ROBOT)

    async def test_send_once_to_one_group_without_mentions(self):
        self.assertEqual(await self.client.send(GROUP, TEXT), COMMAND)
        expected = {
            "socketType": 2,
            "list": [{"type": 203, "titleList": [GROUP], "receivedContent": TEXT}],
        }
        self.assertEqual(
            self.calls, [("POST", "/wework/sendRawMessage", {"robotId": ROBOT}, expected)]
        )

    async def test_one_validated_mention(self):
        self.assertEqual(await self.client.send(GROUP, TEXT, mention="小孟"), COMMAND)
        self.assertEqual(
            self.calls[0][3]["list"],
            [{"type": 203, "titleList": [GROUP], "receivedContent": TEXT, "atList": ["小孟"]}],
        )

    async def test_accepted_with_and_without_id(self):
        for data, expected in [
            (int(COMMAND), COMMAND),
            ({"messageId": COMMAND}, COMMAND),
            (None, None),
            ("", None),
            (True, None),
        ]:
            with self.subTest(data=data):
                self.reply = {"code": 0, "data": data}
                self.assertEqual(await self.client.send(GROUP, TEXT), expected)

    async def test_status_only_matches_requested_command(self):
        other = {"messageId": "other", "rawSuccess": 0}
        self.reply = {
            "code": 200,
            "data": [
                other,
                {"messageId": COMMAND, "robotId": "another", "rawSuccess": 0},
                {"messageId": COMMAND, "type": 204, "rawSuccess": 0},
            ],
        }
        self.assertEqual(await self.client.status(COMMAND), "pending")
        self.assertEqual(
            self.calls,
            [
                (
                    "GET",
                    "/robot/rawMsg/list",
                    {
                        "robotId": ROBOT,
                        "messageId": COMMAND,
                        "page": "1",
                        "size": "10",
                        "sort": "run_time,desc",
                    },
                    None,
                )
            ],
        )

    async def test_status_execution_not_top_level_code(self):
        row = {"messageId": COMMAND, "type": 203, "robotId": ROBOT, "rawSuccess": 0}
        self.reply = {"code": 200, "data": []}
        self.assertEqual(await self.client.status(COMMAND), "pending")
        self.reply = {"code": 200, "data": [row]}
        self.assertEqual(await self.client.status(COMMAND), "succeeded")
        self.reply = {"code": "0", "data": {"list": [dict(row, rawSuccess=201102)]}}
        self.assertEqual(await self.client.status(COMMAND), "failed")
        self.assertTrue(all(call[0] == "GET" for call in self.calls))

    async def test_status_fault_is_not_a_result(self):
        for reply in (
            {"code": 403},
            {"code": 200, "data": None},
            {"code": 200, "data": [{"messageId": COMMAND}]},
            {"code": 200, "data": [{"messageId": COMMAND, "rawSuccess": False}]},
        ):
            with self.subTest(reply=reply):
                self.reply = reply
                with self.assertRaises(WorkToolError):
                    await self.client.status(COMMAND)

    async def test_invalid_inputs_never_sent(self):
        with self.assertRaises(WorkToolError):
            await self.client.send(" ", TEXT)
        with self.assertRaises(WorkToolError):
            await self.client.send(GROUP, "")
        with self.assertRaises(WorkToolError):
            await self.client.status("")
        self.assertEqual(self.calls, [])

    def assert_redacted(self, error):
        formatted = "".join(traceback.format_exception(error))
        for value in (ROBOT, GROUP, TEXT, "private-response"):
            self.assertNotIn(value, formatted)

    async def test_http_and_protocol_errors_no_retry_or_redirect(self):
        secret = f"{ROBOT} {GROUP} {TEXT} private-response"
        for reply in (
            web.Response(status=307, headers={"Location": "/moved"}),
            web.Response(status=503, text=secret),
            web.Response(text=secret),
            {"code": 403, "message": secret},
            {"code": False},
            {"data": COMMAND},
        ):
            with self.subTest(reply=reply):
                self.calls.clear()
                self.reply = reply
                with self.assertRaises(WorkToolError) as caught:
                    await self.client.send(GROUP, TEXT)
                self.assert_redacted(caught.exception)
                self.assertEqual(len(self.calls), 1)

    async def test_timeout_hidden_and_not_retried(self):
        error = TimeoutError(f"{ROBOT} {GROUP} {TEXT} private-response")
        with patch.object(self.session, "request", side_effect=error) as request:
            with self.assertRaises(WorkToolError) as caught:
                await self.client.send(GROUP, TEXT)
            self.assert_redacted(caught.exception)
            request.assert_called_once()
