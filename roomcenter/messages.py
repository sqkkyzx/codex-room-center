"""Translate documented WorkTool QA callbacks. No routing decisions by the model."""

import hashlib
import json
import unicodedata
from dataclasses import dataclass


def valid_name(value: object) -> bool:
    return (
        isinstance(value, str)
        and bool(value.strip())
        and len(value) <= 256
        and not any(unicodedata.category(c) in {"Cc", "Cf", "Cs", "Zl", "Zp"} for c in value)
    )


def number(value: object) -> int:
    if (
        type(value) in (int, str)
        and len(str(value)) <= 3
        and str(value).isascii()
        and str(value).isdigit()
    ):
        return int(value)
    return -1


@dataclass(frozen=True)
class Message:
    room_type: int
    group_name: str
    remark: str
    sender: str
    mentioned: bool
    kind: int
    text: str
    message_id: str | None

    @property
    def target(self) -> str:
        return self.remark or self.group_name

    @property
    def fingerprint(self) -> str:
        values = [self.sender, self.kind, self.text, self.mentioned]
        return hashlib.sha256(json.dumps(values, ensure_ascii=False).encode()).hexdigest()


def parse(data: object) -> Message | None:
    if not isinstance(data, dict):
        return None
    rt = number(data.get("roomType"))
    group, sender = data.get("groupName"), data.get("receivedName")
    remark = data.get("groupRemark")
    if remark is None:
        remark = ""
    if rt not in (1, 3) or not valid_name(group) or not valid_name(sender):
        return None
    if remark != "" and not valid_name(remark):
        return None
    mentioned = data.get("atMe")
    kind = number(data.get("textType"))
    text = data.get("rawSpoken") or data.get("spoken") or ""
    if not isinstance(text, str) or "\x00" in text or len(text) > 16000:
        return None
    if not text.strip() and kind in (1, 15):
        return None
    if not text.strip():
        text = {
            2: "[图片]",
            3: "[语音]",
            5: "[视频]",
            7: "[小程序]",
            8: "[链接]",
            9: "[文件]",
            13: "[聊天记录]",
        }.get(kind, "[未知消息]")
    mid = data.get("messageId")
    if mid is not None and mid != "":
        if type(mid) not in (str, int) or not valid_name(str(mid)):
            return None
        mid = str(mid)
    try:
        text.encode()
    except UnicodeError:
        return None
    return Message(
        rt, group, remark, sender, mentioned is True or mentioned == "true", kind, text, mid or None
    )
