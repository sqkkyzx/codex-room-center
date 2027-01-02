"""Weixin iLink owner binding and direct text messaging, using Tencent's Bot API.

Wire reference: Tencent/openclaw-weixin, docs/protocol_zh_CN.md (3.1.1-beta).
No retries here. In particular a lost send response never implies non-delivery.
"""

import base64
import json
import re
import secrets
from dataclasses import dataclass

import aiohttp

BASE_URL = "https://ilinkai.weixin.qq.com"
_HOST = r"ilinkai[a-z0-9-]{0,32}\.weixin\.qq\.com"
_HEADERS = {"iLink-App-Id": "bot", "iLink-App-ClientVersion": str(3 << 16 | 1 << 8 | 1)}
_INFO = {
    "channel_version": "3.1.1-beta/codex-room-center-0.1.0",
    "bot_agent": "CodexRoomCenter/0.1.0",
}
_LOGIN_STATES = {
    "wait",
    "scaned",
    "confirmed",
    "expired",
    "scaned_but_redirect",
    "need_verifycode",
    "verify_code_blocked",
    "binded_redirect",
}


class ILinkError(Exception):
    """Only a local category and optional numeric upstream code may cross this boundary."""

    def __init__(self, code: str, errcode: int | None = None):
        super().__init__(code)
        self.code = code
        self.errcode = errcode


@dataclass(frozen=True, repr=False)
class QRCode:
    qrcode: str
    url: str


@dataclass(frozen=True, repr=False)
class Login:
    status: str
    base_url: str
    bot_id: str = ""
    user_id: str = ""
    token: str = ""


@dataclass(frozen=True, repr=False)
class Inbound:
    message_id: str
    user_id: str
    to_user_id: str
    text: str
    kind: int
    context_token: str
    created_ms: int


@dataclass(frozen=True, repr=False)
class Updates:
    cursor: str
    messages: list[Inbound]
    timeout_ms: int


def validate_base_url(url: str) -> str:
    """Only iLink HTTPS origins. A login response cannot specify a port, path or credentials."""
    if not isinstance(url, str) or not re.fullmatch(rf"https://{_HOST}/?", url):
        raise ILinkError("protocol")
    return url.rstrip("/")


def validate_qr_url(url: str) -> str:
    """The UI renders this value locally as QR data. It is never fetched by Center."""
    if (
        not isinstance(url, str)
        or not re.fullmatch(
            rf"https://(?:{_HOST}|liteapp\.weixin\.qq\.com)/[^\x00-\x20\x7f\\]{{1,2000}}", url
        )
        or not url.isascii()
    ):
        raise ILinkError("protocol")
    return url


def _opaque(value, limit=16384, *, optional=False) -> str:
    if optional and value == "":
        return ""
    if not isinstance(value, str) or len(value) > limit or not re.fullmatch(r"[!-~]+", value):
        raise ILinkError("protocol")
    return value


def _user(value) -> str:
    user = _opaque(value, 256)
    if user.lower().endswith(("@chatroom", "@im.group", "@im.bot", "@ilink.bot")):
        raise ILinkError("protocol")
    return user


def _message_id(value) -> str:
    # Python integers preserve uint64 message IDs exactly.
    if type(value) is int and 0 < value < 2**64:
        return str(value)
    if isinstance(value, str) and value not in ("", "0"):
        return _opaque(value, 256)
    return ""


def _text(value) -> str:
    if not isinstance(value, str) or len(value) > 16000 or "\0" in value:
        raise ILinkError("protocol")
    try:
        value.encode()
    except UnicodeError:
        raise ILinkError("protocol") from None
    return value


def parse_message(msg: object) -> Inbound | None:
    """Drop bots, groups, partials and malformed items. Never forward CDN links or media keys."""
    if not isinstance(msg, dict):
        return None
    state = msg.get("message_state", 2)
    items = msg.get("item_list")
    if (
        msg.get("group_id") not in (None, "")
        or type(msg.get("message_type")) is not int
        or msg["message_type"] != 1
        or type(state) is not int
        or state not in (0, 2)
        or msg.get("delete_time_ms")
        or not isinstance(items, list)
    ):
        return None
    try:
        user = _user(msg.get("from_user_id"))
        target = _opaque(msg.get("to_user_id", ""), 256, optional=True)
        if user == target or target.lower().endswith(("@chatroom", "@im.group")):
            return None
        created = msg.get("create_time_ms", 0)
        if type(created) is not int or not 0 <= created < 2**63:
            return None
        context = _opaque(msg.get("context_token", ""), optional=True)
        mid = _message_id(msg.get("message_id"))
        parts = []
        kind = None
        for item in items:
            if not isinstance(item, dict) or type(item.get("type")) is not int:
                return None
            if item.get("is_completed") is False:
                return None
            mid = mid or _message_id(item.get("msg_id"))
            code = item["type"]
            if code in (1, 3):
                data = item.get("text_item" if code == 1 else "voice_item", {})
                if not isinstance(data, dict):
                    return None
                part = _text(data.get("text", ""))
                if not part.strip():
                    if code == 1:
                        continue
                    part = "[语音]"
            elif code in (2, 4, 5):
                part = {2: "[图片]", 4: "[文件]", 5: "[视频]"}[code]
            else:
                continue
            if kind is None:
                kind = 9 if code == 4 else code
            parts.append(part)
        if not mid:
            client_id = _message_id(msg.get("client_id"))
            seq = _message_id(msg.get("seq"))
            if client_id:
                mid = f"client:{client_id}"
            elif seq and created:
                mid = f"seq:{created}:{seq}"
        if not mid or kind is None:
            return None
        return Inbound(mid, user, target, _text("\n".join(parts)), kind, context, created)
    except ILinkError:
        return None


def _check_result(data: object) -> dict:
    if not isinstance(data, dict):
        raise ILinkError("protocol")
    codes = [data.get(k, 0) for k in ("errcode", "ret")]
    if any(type(v) is not int for v in codes):
        raise ILinkError("protocol")
    if -14 in codes:
        raise ILinkError("expired", -14)
    if any(codes):
        raise ILinkError("rejected", codes[0] or codes[1])
    return data


class ILink:
    def __init__(self, client: aiohttp.ClientSession, base_url: str = BASE_URL):
        self.client = client
        self.base_url = validate_base_url(base_url)

    async def _request(self, route, *, body=None, params=None, token=None, timeout_ms=15000):
        headers = _HEADERS.copy()
        if body is not None:
            headers["AuthorizationType"] = "ilink_bot_token"
            uin = str(secrets.randbits(32)).encode()
            headers["X-WECHAT-UIN"] = base64.b64encode(uin).decode()
        if token is not None:
            headers["Authorization"] = "Bearer " + _opaque(token)
        origin = BASE_URL if route == "get_bot_qrcode" else self.base_url
        try:
            async with self.client.request(
                "GET" if body is None else "POST",
                f"{origin}/ilink/bot/{route}",
                params=params,
                json=body,
                headers=headers,
                allow_redirects=False,
                timeout=aiohttp.ClientTimeout(total=timeout_ms / 1000),
            ) as response:
                if response.status == 401:
                    raise ILinkError("expired")
                if response.status in (408, 504, 524):
                    # A gateway failure is not an ordinary client-side long poll timeout.
                    raise ILinkError("network")
                if 400 <= response.status < 500:
                    raise ILinkError("rejected")
                if response.status >= 500:
                    raise ILinkError("network")
                if response.status != 200:
                    raise ILinkError("protocol")
                payload = bytearray()
                async for chunk in response.content.iter_chunked(65536):
                    payload.extend(chunk)
                    if len(payload) > 4 * 1024 * 1024:
                        raise ILinkError("protocol")
                return _check_result(json.loads(payload))
        except TimeoutError:
            raise ILinkError("timeout") from None
        except (aiohttp.ClientError, OSError):
            raise ILinkError("network") from None
        except (ValueError, RecursionError):
            raise ILinkError("protocol") from None

    async def notify(self, token: str, *, started: bool) -> None:
        """Best-effort Weixin availability hint. Binding and inbox state are authoritative."""
        try:
            await self._request(
                "msg/notifystart" if started else "msg/notifystop",
                body={"base_info": _INFO},
                token=_opaque(token),
                timeout_ms=2500,
            )
        except ILinkError:
            pass

    async def qr(self) -> QRCode:
        data = await self._request(
            "get_bot_qrcode", params={"bot_type": "3"}, body={"local_token_list": []}
        )
        return QRCode(_opaque(data.get("qrcode")), validate_qr_url(data.get("qrcode_img_content")))

    async def status(self, qrcode: str, verify_code: str | None = None) -> Login:
        params = {"qrcode": _opaque(qrcode)}
        if verify_code is not None:
            if not isinstance(verify_code, str) or not re.fullmatch(r"[0-9]{1,32}", verify_code):
                raise ILinkError("protocol")
            params["verify_code"] = verify_code
        data = await self._request("get_qrcode_status", params=params, timeout_ms=35000)
        state = data.get("status")
        if not isinstance(state, str):
            raise ILinkError("protocol")
        if "need_verifycode" in state:
            state = "need_verifycode"
        if state not in _LOGIN_STATES:
            raise ILinkError("protocol")
        if state == "scaned_but_redirect":
            host = _opaque(data.get("redirect_host"), 128)
            return Login(state, validate_base_url(f"https://{host}"))
        if state == "confirmed":
            bot = _opaque(data.get("ilink_bot_id"), 256)
            user = _user(data.get("ilink_user_id"))
            if bot == user:
                raise ILinkError("protocol")
            return Login(
                state,
                validate_base_url(data.get("baseurl", self.base_url)),
                bot,
                user,
                _opaque(data.get("bot_token")),
            )
        return Login(state, self.base_url)

    async def updates(self, token: str, cursor: str = "", timeout_ms: int = 35000) -> Updates:
        if type(timeout_ms) is not int or not 0 < timeout_ms <= 120000:
            raise ILinkError("protocol")
        data = await self._request(
            "getupdates",
            body={"get_updates_buf": _opaque(cursor, 262144, optional=True), "base_info": _INFO},
            token=_opaque(token),
            timeout_ms=timeout_ms,
        )
        batch = data.get("msgs", [])
        if not isinstance(batch, list) or not {
            "ret",
            "errcode",
            "msgs",
            "get_updates_buf",
        }.intersection(data):
            raise ILinkError("protocol")
        new_cursor = _opaque(data.get("get_updates_buf", ""), 262144, optional=True)
        suggested = data.get("longpolling_timeout_ms", 0)
        if type(suggested) is int and 5000 <= suggested <= 120000:
            timeout_ms = suggested
        messages = [message for raw in batch if (message := parse_message(raw))]
        return Updates(new_cursor or cursor, messages, timeout_ms)

    async def send(
        self, token: str, user_id: str, context_token: str, text: str, client_id: str
    ) -> str | None:
        """Submit once with the inbound reply context. An acknowledgment is not a read receipt."""
        if not _text(text).strip():
            raise ILinkError("protocol")
        msg = {
            "from_user_id": "",
            "to_user_id": _user(user_id),
            "client_id": _opaque(client_id, 256),
            "message_type": 2,
            "message_state": 2,
            "context_token": _opaque(context_token),
            "item_list": [{"type": 1, "text_item": {"text": text}}],
        }
        data = await self._request(
            "sendmessage", body={"msg": msg, "base_info": _INFO}, token=_opaque(token)
        )
        message_id = _message_id(data.get("message_id"))
        if data.get("ret") != 0 and not message_id:
            raise ILinkError("protocol")
        return message_id or None
