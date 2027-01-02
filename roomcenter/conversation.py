"""Resolve an earlier speaker using a room-local, already visible message."""

import re
import unicodedata

from aiohttp import web

from .core import flag, now, number, one, rows, string

TTL = 30 * 86400


async def context(c, room, batch):
    if not room["remember"]:
        return []
    return await rows(
        c,
        """SELECT sender,note AS excerpt FROM preferences WHERE room_id=%s
             AND changed>%s AND sender=ANY(%s) ORDER BY changed DESC""",
        (room["id"], now() - TTL, [m["sender"] for m in batch if m["kind"] in ("group", "direct")]),
    )


async def source(c, room, seq):
    return await one(
        c,
        """SELECT seq,sender,body,media_type FROM (
        SELECT m.seq,m.sender,m.body,m.media_type FROM messages m JOIN runs j ON j.room_id=m.room_id
        WHERE m.room_id=%s AND j.id=%s AND m.seq<=j.last_seq AND m.kind IN ('group','direct')
        ORDER BY m.seq DESC LIMIT 40) visible WHERE seq=%s""",
        (room["id"], room["active_run"], seq),
    )


async def remember(c, room, args):
    if not room["remember"]:
        return {"error": "本会话未开启偏好记忆"}
    seq = number(args, "seq", 1, 2**63 - 1)
    item = await source(c, room, seq)
    if not item:
        return {"error": "找不到本会话中的近期发言"}
    note = string(args, "excerpt", 100)
    if (
        item["media_type"] != 1
        or note not in item["body"]
        or re.search(r"[\r\n@]|\d{6}|https?://", note, re.I)
    ):
        return {"error": "只能保留发言者明确表达的简短兴趣或称呼原文"}
    # Cap each group even when many display names participate.
    await c.execute(
        """INSERT INTO preferences(room_id,sender,note,source_seq,changed)
          VALUES(%s,%s,%s,%s,%s) ON CONFLICT(room_id,sender) DO UPDATE
          SET note=excluded.note,source_seq=excluded.source_seq,changed=excluded.changed""",
        (room["id"], item["sender"], note, seq, now()),
    )
    await c.execute(
        """DELETE FROM preferences WHERE room_id=%s AND sender IN
         (SELECT sender FROM preferences WHERE room_id=%s ORDER BY changed DESC,source_seq DESC OFFSET 100)""",
        (room["id"], room["id"]),
    )
    return {"saved": True}


async def reference(c, room, args):
    entry = await one(
        c,
        """SELECT s.docs ->> %s AS content FROM skills s
           JOIN profile_skills ps ON s.id=ps.skill_id
           WHERE ps.profile_id=%s AND s.tenant_id=%s AND s.name=%s""",
        (
            string(args, "path", 300),
            room["profile_id"],
            room["tenant_id"],
            string(args, "skill", 64),
        ),
    )
    if not entry or not entry["content"]:
        return {"error": "当前模板未绑定该资料"}
    return entry


def safe_mention(sender):
    label = unicodedata.normalize("NFKC", sender)
    return label not in ("所有人", "全体成员", "全员", "everyone", "all") and not re.search(
        r"[\s@()\-]", label
    )


async def outgoing(c, room, args):
    text = string(args, "text", 1800)
    mention, quote = flag(args, "mention"), flag(args, "quote")
    if mention and room.get("room_type") == 2:
        raise web.HTTPBadRequest(text="微信私聊不支持 @")
    seq = number(args, "reply_to", 1, 2**63 - 1) if "reply_to" in args else None
    target = None
    if seq or mention or quote:
        item = await source(c, room, seq) if seq else None
        if not item:
            raise web.HTTPBadRequest(text="只能接续本会话最近 40 条已读消息")
        if mention:
            if not safe_mention(item["sender"]):
                raise web.HTTPBadRequest(text="无法可靠地 @ 此昵称")
            target = item["sender"]
        if quote:
            if item["media_type"] != 1:
                raise web.HTTPBadRequest(text="只可摘引纯文本")
            excerpt = " ".join(item["body"].split())
            excerpt = excerpt[:72] + ("…" if len(excerpt) > 72 else "")
            text = f"「{item['sender']}：{excerpt}」\n{text}"
    if (
        len(text) > 1800
        or len(text.encode()) > 3600
        or "@所有人" in unicodedata.normalize("NFKC", text)
    ):
        raise web.HTTPBadRequest(text="文本超出发送范围")
    return text, seq, target
