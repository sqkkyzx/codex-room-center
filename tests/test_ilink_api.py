"""iLink exchange against a loopback-only fixture, without real accounts."""

import asyncio
import base64
import traceback
from urllib.parse import urlsplit

import aiohttp
import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from roomcenter.ilink_api import (
    BASE_URL,
    ILink,
    ILinkError,
    Login,
    QRCode,
    Updates,
    parse_message,
    validate_base_url,
    validate_qr_url,
)

QR = "example-registration+code&test"
QR_URL = "https://liteapp.weixin.qq.com/q/example-qr"
OTHER = "https://ilinkai2.weixin.qq.com"
TOKEN = "example-bot-token"
USER = "owner@im.wechat"
BOT = "test@im.bot"
CTX = "example-context/=="
MID = 18446744073709551615
INBOUND = {
    "message_type": 1,
    "message_state": 2,
    "message_id": MID,
    "create_time_ms": 1800000000123,
    "from_user_id": USER,
    "to_user_id": BOT,
    "context_token": CTX,
    "item_list": [{"type": 1, "text_item": {"text": "周末见？"}}],
}


class Loopback:
    """Replace only the transport target. Keep method, path, query and body intact."""

    def __init__(self):
        self.calls = []
        self.origins = []
        self.reply = None

    def request(self, method, url, **kwargs):
        parsed = urlsplit(url)
        self.origins.append((parsed.netloc, kwargs["timeout"].total))
        return self.client.request(method, self.server.make_url(parsed.path), **kwargs)

    async def handle(self, request):
        body = await request.json() if request.can_read_body else None
        self.calls.append(
            (request.method, request.path, dict(request.query), body, request.headers)
        )
        if isinstance(self.reply, web.Response):
            return self.reply
        if self.reply == "slow":
            await asyncio.sleep(0.2)
        return web.json_response(self.reply)


@pytest.fixture
async def wire():
    stub = Loopback()
    app = web.Application()
    app.router.add_route("*", "/{path:.*}", stub.handle)
    async with TestServer(app) as stub.server, aiohttp.ClientSession() as stub.client:
        yield stub


def common_headers(headers, authenticated=False):
    assert headers["iLink-App-Id"] == "bot"
    assert int(headers["iLink-App-ClientVersion"]) == 0x030101
    if authenticated:
        assert headers["Authorization"] == "Bearer " + TOKEN
    else:
        assert "Authorization" not in headers
    if headers.get("Content-Type") == "application/json":
        assert headers["AuthorizationType"] == "ilink_bot_token"
        uin = base64.b64decode(headers["X-WECHAT-UIN"], validate=True)
        assert uin.isdigit() and 0 <= int(uin) < 2**32
    else:
        assert "AuthorizationType" not in headers
        assert "X-WECHAT-UIN" not in headers


async def test_owner_login_pin_and_idc_redirect(wire):
    wire.reply = {"qrcode": QR, "qrcode_img_content": QR_URL, "ret": 0}
    qr = await ILink(wire, OTHER).qr()
    assert qr == QRCode(QR, QR_URL)
    assert QR not in repr(qr) and QR_URL not in repr(qr)
    assert wire.origins == [("ilinkai.weixin.qq.com", 15)]
    assert wire.calls[0][:4] == (
        "POST",
        "/ilink/bot/get_bot_qrcode",
        {"bot_type": "3"},
        {"local_token_list": []},
    )
    common_headers(wire.calls[0][-1])
    api = ILink(wire)
    for state in ("wait", "expired", "verify_code_blocked", "binded_redirect"):
        wire.reply = {"status": state}
        assert await api.status(QR) == Login(state, BASE_URL)
    wire.reply = {"status": "scaned_but_redirect", "redirect_host": "ilinkai2.weixin.qq.com"}
    redirect = await api.status(QR)
    assert redirect == Login("scaned_but_redirect", OTHER)
    api = ILink(wire, redirect.base_url)
    for raw in ("need_verifycode", "confirmed_but_need_verifycode"):
        wire.reply = {"status": raw, "bot_token": TOKEN}
        assert await api.status(QR) == Login("need_verifycode", OTHER)
        assert wire.calls[-1][2] == {"qrcode": QR}
    wire.reply = {"status": "scaned"}
    assert await api.status(QR, "0012") == Login("scaned", OTHER)
    assert wire.calls[-1][2] == {"qrcode": QR, "verify_code": "0012"}
    wire.reply = {
        "status": "confirmed",
        "ilink_bot_id": BOT,
        "ilink_user_id": USER,
        "bot_token": TOKEN,
        "baseurl": BASE_URL + "/",
    }
    login = await api.status(QR)
    assert login == Login("confirmed", BASE_URL, BOT, USER, TOKEN)
    assert TOKEN not in repr(login)
    assert wire.origins[-1] == ("ilinkai2.weixin.qq.com", 35)
    assert wire.calls[-1][2] == {"qrcode": QR}
    for method, path, params, body, headers in wire.calls[1:]:
        assert (method, path, params["qrcode"], body) == (
            "GET",
            "/ilink/bot/get_qrcode_status",
            QR,
            None,
        )
        common_headers(headers)


@pytest.mark.parametrize(
    "value",
    [
        "http://ilinkai.weixin.qq.com",
        BASE_URL + "/other",
        BASE_URL + ":444",
        BASE_URL + "@example.org",
        BASE_URL + ".example.org",
        BASE_URL + "?query",
        "https://example.weixin.qq.com",
        "https://ilinkai.weixin.qq.com\\@example.org",
        "https://127.0.0.1",
        "https://user:pass@ilinkai.weixin.qq.com",
        None,
    ],
)
def test_api_origin_must_be_official(value):
    with pytest.raises(ILinkError, match="protocol"):
        validate_base_url(value)


async def test_no_foreign_qr_or_credentials_on_incomplete_confirmation(wire):
    assert validate_qr_url(BASE_URL + "/ilink/q/fake")
    for url in (
        "https://example.org/test",
        "javascript:void(0)",
        BASE_URL + "@example.org/q/1",
        "",
    ):
        wire.reply = {"qrcode": QR, "qrcode_img_content": url}
        with pytest.raises(ILinkError, match="protocol"):
            await ILink(wire).qr()
    for reply in (
        {"status": "confirmed", "bot_token": TOKEN, "ilink_bot_id": BOT},
        {"status": "confirmed", "ilink_bot_id": BOT, "ilink_user_id": USER},
        {
            "status": "confirmed",
            "baseurl": "https://example.org/",
            "bot_token": TOKEN,
            "ilink_bot_id": BOT,
            "ilink_user_id": USER,
        },
        {"status": "scaned_but_redirect", "redirect_host": "other.invalid"},
        {"status": "scaned_but_redirect"},
        {"status": "unknown"},
        {"status": []},
    ):
        wire.reply = reply
        with pytest.raises(ILinkError, match="protocol"):
            await ILink(wire).status(QR)
    count = len(wire.calls)
    with pytest.raises(ILinkError, match="protocol"):
        await ILink(wire).status(QR, "12&bad")
    assert len(wire.calls) == count


async def test_long_poll_accepts_direct_messages_and_keeps_last_nonempty_cursor(wire):
    wire.reply = {
        "ret": 0,
        "get_updates_buf": "next/==",
        "longpolling_timeout_ms": 45000,
        "msgs": [None, {"message_type": 1}, INBOUND, dict(INBOUND, group_id="a-group")],
    }
    api = ILink(wire)
    updates = await api.updates(TOKEN, "old")
    assert CTX not in repr(updates)
    assert updates.cursor == "next/==" and updates.timeout_ms == 45000
    assert len(updates.messages) == 1
    (msg,) = updates.messages
    assert msg.message_id == str(MID)
    assert (msg.user_id, msg.to_user_id, msg.text, msg.kind) == (USER, BOT, "周末见？", 1)
    assert msg.context_token == CTX and CTX not in repr(msg)
    assert msg.created_ms == 1800000000123
    method, path, _, body, headers = wire.calls[-1]
    common_headers(headers, True)
    assert (method, path, body["get_updates_buf"]) == ("POST", "/ilink/bot/getupdates", "old")
    assert body["base_info"]["channel_version"].startswith("3.1.1")
    assert body["base_info"]["bot_agent"].startswith("CodexRoomCenter/")
    wire.reply = {
        "ret": 0,
        "get_updates_buf": "",
        "sync_buf": "ignored",
        "longpolling_timeout_ms": 1,
    }
    assert await api.updates(TOKEN, updates.cursor, updates.timeout_ms) == Updates(
        "next/==", [], 45000
    )
    assert wire.origins[-1][-1] == 45
    wire.reply = {"errcode": 0}
    assert await api.updates(TOKEN, "last") == Updates("last", [], 35000)


def test_inbound_missing_optional_recipient_and_context_is_readable():
    minimal = {k: INBOUND[k] for k in ("message_type", "message_id", "from_user_id", "item_list")}
    msg = parse_message(minimal)
    assert msg.user_id == USER and msg.to_user_id == ""
    assert msg.context_token == "" and msg.created_ms == 0


@pytest.mark.parametrize(
    "item,kind,text",
    [
        ({"type": 3, "voice_item": {"text": "收到"}}, 3, "收到"),
        ({"type": 3}, 3, "[语音]"),
        ({"type": 2, "image_item": {"media": {"full_url": "private"}}}, 2, "[图片]"),
        ({"type": 4, "file_item": {"file_name": "private"}}, 9, "[文件]"),
        ({"type": 5}, 5, "[视频]"),
    ],
)
def test_message_item_fallback_and_no_cdn_download(item, kind, text):
    msg = parse_message(dict(INBOUND, message_id="", item_list=[dict(item, msg_id="item-id")]))
    assert (msg.message_id, msg.kind, msg.text) == ("item-id", kind, text)


def test_separate_message_ids_and_preserve_item_order():
    msg = dict(
        INBOUND,
        message_id=None,
        seq=52,
        context_token="",
        item_list=[*INBOUND["item_list"], {"type": 4}, {"type": 11}],
    )
    assert parse_message(msg).text == "周末见？\n[文件]"
    assert parse_message(msg).message_id != parse_message(dict(msg, seq=53)).message_id
    assert parse_message(dict(msg, client_id="item")).message_id == "client:item"


@pytest.mark.parametrize(
    "change",
    [
        {"message_id": None},
        {"message_type": 2},
        {"message_type": True},
        {"message_state": 1},
        {"delete_time_ms": 1},
        {"group_id": "group"},
        {"from_user_id": BOT},
        {"from_user_id": "a@chatroom"},
        {"from_user_id": "a@ilink.bot"},
        {"from_user_id": ""},
        {"to_user_id": USER},
        {"to_user_id": "a@chatroom"},
        {"context_token": "bad\nkey"},
        {"create_time_ms": {}},
        {"item_list": None},
        {"item_list": [{"type": 1, "text_item": {"text": " "}}]},
        {"item_list": [{"type": 1, "text_item": {"text": "bad\x00"}}]},
        {"item_list": [{"type": 1, "text_item": {"text": "\ud800"}}]},
        {"item_list": [{"type": 11}]},
        {"item_list": [{"type": 1, "text_item": None}]},
    ],
)
def test_ignore_non_direct_messages_and_malformed_data(change):
    assert parse_message(dict(INBOUND, **change)) is None


async def test_reply_context_and_acknowledgement(wire):
    api = ILink(wire)
    args = (TOKEN, USER, CTX, "好的", "client-1")
    wire.reply = {"ret": 0, "message_id": MID}
    assert await api.send(*args) == str(MID)
    method, path, params, body, headers = wire.calls[-1]
    common_headers(headers, True)
    assert (method, path, params) == ("POST", "/ilink/bot/sendmessage", {})
    assert body["msg"] == {
        "from_user_id": "",
        "to_user_id": USER,
        "client_id": "client-1",
        "message_type": 2,
        "message_state": 2,
        "context_token": CTX,
        "item_list": [{"type": 1, "text_item": {"text": "好的"}}],
    }
    assert "base_info" in body
    wire.reply = {"ret": 0, "errmsg": ""}
    assert await api.send(*args) is None
    wire.reply = {}
    with pytest.raises(ILinkError, match="protocol"):
        await api.send(*args)
    with pytest.raises(ILinkError, match="protocol"):
        await api.send(TOKEN, USER, "", "无上下文", "client-2")
    with pytest.raises(ILinkError, match="protocol"):
        await api.send(TOKEN, BOT, CTX, "目标错误", "client-3")
    assert len(wire.calls) == 3


async def test_unclear_send_result_never_replays_or_follows_a_redirect(wire):
    api = ILink(wire)
    wire.reply = web.Response(status=307, headers={"Location": "/never"})
    with pytest.raises(ILinkError, match="protocol"):
        await api.send(TOKEN, USER, CTX, "测试", "client-a")
    assert len(wire.calls) == 1
    wire.reply = web.Response(status=504)
    with pytest.raises(ILinkError, match="network"):
        await api.send(TOKEN, USER, CTX, "测试", "client-b")
    assert len(wire.calls) == 2


async def test_cancelled_long_poll_propagates_to_worker(wire):
    def cancelled(*args, **kwargs):
        raise asyncio.CancelledError

    wire.request = cancelled
    with pytest.raises(asyncio.CancelledError):
        await ILink(wire).updates(TOKEN)


@pytest.mark.parametrize(
    "reply,code,errcode",
    [
        ({"errcode": -14, "ret": -1}, "expired", -14),
        ({"ret": -14}, "expired", -14),
        ({"ret": -2, "errmsg": TOKEN}, "rejected", -2),
        ({"ret": False}, "protocol", None),
        ({"ret": 0, "msgs": {}}, "protocol", None),
        ([], "protocol", None),
        (web.Response(status=401), "expired", None),
        (web.Response(status=403), "rejected", None),
        (web.Response(status=502), "network", None),
        (web.Response(status=504), "network", None),
        (web.Response(text=TOKEN), "protocol", None),
        (web.Response(status=307, headers={"Location": "/never"}), "protocol", None),
    ],
)
async def test_errors_are_sanitized_and_never_retried(wire, reply, code, errcode):
    wire.reply = reply
    with pytest.raises(ILinkError) as exc:
        await ILink(wire).updates(TOKEN)
    assert (exc.value.code, exc.value.errcode) == (code, errcode)
    assert TOKEN not in "".join(traceback.format_exception(exc.value))
    assert len(wire.calls) == 1


async def test_local_timeout_and_transport_failure_do_not_expose_qr_or_pin(wire):
    wire.reply = "slow"
    with pytest.raises(ILinkError, match="timeout"):
        await ILink(wire).updates(TOKEN, timeout_ms=30)

    def disconnected(*args, **kwargs):
        raise aiohttp.ClientConnectionError(str(kwargs))

    wire.request = disconnected
    with pytest.raises(ILinkError, match="network") as exc:
        await ILink(wire).status(QR, "002331")
    message = "".join(traceback.format_exception_only(exc.value))
    assert QR not in message and "002331" not in message
    assert exc.value.__suppress_context__
