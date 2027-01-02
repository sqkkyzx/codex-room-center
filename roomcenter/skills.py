"""Tenant-owned, text-only Codex skills. Read bounded ZIP members in memory."""

import base64
import binascii
import io
import json
import re
import stat
import zipfile
import zlib

import yaml
from aiohttp import web
from psycopg.types.json import Jsonb

from .core import STORE, audit, body, one, rows, string, uid
from .settings import lock_tenant, owner, refresh_rooms, tenant_id

routes = web.RouteTableDef()
MAX_FILE = 65536
MAX_PACKAGE = 524288
MAX_SELECTED = 8
RESERVED = {"room-chat", "room-guide"}


def text_file(blob):
    if len(blob) > MAX_FILE:
        raise web.HTTPBadRequest(text="单个文本文件不能超过 64 KiB")
    try:
        content = blob.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n").strip()
    except UnicodeDecodeError:
        raise web.HTTPBadRequest(text="请使用 UTF-8 文本文件") from None
    if not content or "\x00" in content:
        raise web.HTTPBadRequest(text="Skill 文件为空或含有无效字符")
    return content


def unpack(blob):
    if len(blob) > MAX_PACKAGE:
        raise web.HTTPBadRequest(text="ZIP 文件不能超过 512 KiB")
    files = {}
    size = 0
    with zipfile.ZipFile(io.BytesIO(blob)) as archive:
        if len(archive.infolist()) > 64:
            raise web.HTTPBadRequest(text="压缩包内条目过多")
        for item in archive.infolist():
            parts = item.filename.rstrip("/").split("/")
            mode = stat.S_IFMT(item.external_attr >> 16)
            if (
                mode not in (0, stat.S_IFREG, stat.S_IFDIR)
                or item.flag_bits & 1
                or item.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
                or any(
                    not p
                    or p in {".", ".."}
                    or "\\" in p
                    or ":" in p
                    or not p.isprintable()
                    or len(p) > 128
                    for p in parts
                )
                or item.filename != item.orig_filename
                or len(item.filename) > 300
            ):
                raise web.HTTPBadRequest(text="压缩包含有不支持的路径或文件类型")
            if item.is_dir() or parts[0] == "__MACOSX" or parts[-1] == ".DS_Store":
                continue
            size += item.file_size
            if size > MAX_PACKAGE or item.file_size > MAX_FILE or item.filename in files:
                raise web.HTTPBadRequest(text="压缩包重复或解压后超过限制")
            files[item.filename] = text_file(archive.read(item))
    roots = [p for p in files if p.split("/")[-1] == "SKILL.md"]
    if len(roots) != 1:
        raise web.HTTPBadRequest(text="ZIP 中需包含一个 SKILL.md")
    source = files.pop(roots[0])
    prefix = roots[0].removesuffix("SKILL.md")
    docs = {}
    for path, value in files.items():
        relative = path.removeprefix(prefix)
        if (
            not path.startswith(prefix)
            or not relative.startswith("references/")
            or not relative.lower().endswith((".md", ".txt", ".csv", ".json"))
        ):
            raise web.HTTPBadRequest(
                text="仅支持 SKILL.md 和 references 下的文本资料，请移除脚本或其他文件"
            )
        docs[relative] = value
    if len(docs) > 20:
        raise web.HTTPBadRequest(text="最多附带 20 份参考资料")
    return source, docs


def parse(data):
    docs = {}
    if "zip" in data:
        try:
            source, docs = unpack(base64.b64decode(string(data, "zip", 700000), validate=True))
        except (
            binascii.Error,
            ValueError,
            RuntimeError,
            zipfile.BadZipFile,
            zlib.error,
            EOFError,
            OSError,
        ):
            raise web.HTTPBadRequest(text="无法读取 ZIP，请确认文件完整且未加密") from None
    else:
        source = text_file(string(data, "content", MAX_FILE).encode())
    header = re.match(r"\A---[ \t]*\n(.*?)\n---[ \t]*\n(.*)\Z", source, re.S)
    if not header or not header[2].strip() or len(header[1]) > 8192:
        raise web.HTTPBadRequest(text="需要 YAML 头部、name、description 和正文")
    try:
        for event in yaml.parse(header[1], Loader=yaml.SafeLoader):
            if getattr(event, "anchor", None) or getattr(event, "tag", None):
                raise ValueError()
        meta = yaml.safe_load(header[1])
    except (ValueError, RecursionError, yaml.YAMLError):
        raise web.HTTPBadRequest(text="无法解析 Skill 的 YAML 头部") from None
    if not isinstance(meta, dict):
        raise web.HTTPBadRequest(text="请检查 Skill 的 YAML 头部")
    slug = string(meta, "name", 64)
    description = string(meta, "description", 1024)
    if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", slug) or slug in RESERVED:
        raise web.HTTPBadRequest(text="Skill 名称仅限小写英文、数字和连字符，不能与内置名称重复")
    if re.search(r"[<>]", description):
        raise web.HTTPBadRequest(text="说明中不能包含尖括号")
    # Only ship Codex's text fields. Uploaded tool declarations never grant permissions.
    content = (
        "---\nname: "
        + json.dumps(slug)
        + "\ndescription: "
        + json.dumps(description, ensure_ascii=False)
        + "\n---\n\n"
        + header[2].strip()
        + "\n"
    )
    if len(content.encode()) > MAX_FILE:
        raise web.HTTPBadRequest(text="Skill 正文过长")
    return dict(name=slug, description=description, content=content, docs=docs)


async def check_direct_profile(c, pid):
    # The name was valid for user-installed group skills before iLink was added.
    if await one(
        c,
        """SELECT 1 FROM profile_skills p JOIN skills s ON s.id=p.skill_id
                            WHERE p.profile_id=%s AND s.name='weixin-direct'""",
        (pid,),
    ):
        raise web.HTTPBadRequest(
            text="微信私聊已有内置 weixin-direct，请选择未安装同名 Skill 的模板"
        )


async def attach(c, tid, pid, ids):
    if (
        not isinstance(ids, list)
        or len(ids) > MAX_SELECTED
        or not all(
            isinstance(x, str) and len(x) <= 64 and x.isascii() and "\0" not in x for x in ids
        )
        or len(set(ids)) != len(ids)
    ):
        raise web.HTTPBadRequest(text="最多选择 8 个不同的 Skill")
    if ids:
        check = await rows(c, "SELECT id FROM skills WHERE tenant_id=%s AND id=ANY(%s)", (tid, ids))
        if len(check) != len(ids):
            raise web.HTTPBadRequest(text="请选择本租户已安装的 Skill")
    await c.execute("DELETE FROM profile_skills WHERE profile_id=%s", (pid,))
    for pos, sid in enumerate(ids):
        await c.execute("INSERT INTO profile_skills VALUES(%s,%s,%s,%s)", (tid, pid, sid, pos))
    if await one(c, "SELECT 1 FROM rooms WHERE profile_id=%s AND room_type=2", (pid,)):
        await check_direct_profile(c, pid)


@routes.post("/api/skills/inspect")
async def inspect(req):
    s = req.app[STORE]
    async with s.db.connection() as c:
        await s.principal(req, c)
    return web.json_response(parse(await body(req)))


@routes.get("/api/skills/{id}")
async def detail(req):
    s = req.app[STORE]
    async with s.db.connection() as c:
        principal = await s.principal(req, c)
        row = await one(
            c,
            """SELECT name,description,content,docs FROM skills
              WHERE id=%s AND (%s::text IS NULL OR tenant_id=%s)""",
            (req.match_info["id"], principal, principal),
        )
        if not row:
            raise web.HTTPNotFound(text="找不到 Skill")
    return web.json_response(row)


@routes.post("/api/skills")
@routes.patch("/api/skills/{id}")
async def install(req):
    s = req.app[STORE]
    data = await body(req)
    sid = req.match_info.get("id")
    async with s.db.connection() as c:
        principal = await s.principal(req, c)
        actor = "tenant" if principal else "admin"
        skill = parse(data)
        if sid:
            tid = await owner(c, "skills", sid, principal)
            cur = await c.execute(
                """UPDATE skills SET content=%s,docs=%s,description=%s
              WHERE id=%s AND tenant_id=%s AND name=%s""",
                (
                    skill["content"],
                    Jsonb(skill["docs"]),
                    skill["description"],
                    sid,
                    tid,
                    skill["name"],
                ),
            )
            if not cur.rowcount:
                raise web.HTTPBadRequest(text="更新时 Skill 名称需与原版相同")
            profiles = await rows(
                c, "SELECT profile_id FROM profile_skills WHERE skill_id=%s", (sid,)
            )
            await refresh_rooms(c, tid, [p["profile_id"] for p in profiles], actor)
            action = "skill.updated"
        else:
            tid = tenant_id(principal, data)
            await lock_tenant(c, tid)
            sid = uid()
            await c.execute(
                "INSERT INTO skills VALUES(%s,%s,%s,%s,%s,%s)",
                (
                    sid,
                    tid,
                    skill["name"],
                    skill["description"],
                    skill["content"],
                    Jsonb(skill["docs"]),
                ),
            )
            action = "skill.installed"
        await audit(c, tid, actor, action, sid)
    return web.json_response({"id": sid}, status=201 if req.method == "POST" else 200)


@routes.delete("/api/skills/{id}")
async def uninstall(req):
    s = req.app[STORE]
    sid = req.match_info["id"]
    async with s.db.connection() as c:
        principal = await s.principal(req, c)
        tid = await owner(c, "skills", sid, principal)
        if await one(c, "SELECT 1 FROM profile_skills WHERE skill_id=%s", (sid,)):
            raise web.HTTPConflict(text="请先在相关模板中取消勾选此 Skill")
        await c.execute("DELETE FROM skills WHERE id=%s", (sid,))
        await audit(c, tid, "tenant" if principal else "admin", "skill.removed", sid)
    return web.json_response({"id": sid})
