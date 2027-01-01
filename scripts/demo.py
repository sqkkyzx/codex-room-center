"""Synthetic records for the disposable preview and browser tests only."""

from roomcenter.core import STORE, audit, digest, issue, now, uid


async def start_demo(app):
    store = app[STORE]
    if store.cfg.live or store.cfg.dispatcher:
        raise RuntimeError("The demo requires a disposable preview without a sender")
    stamp = now()
    tenant, channel, profile, node, room = [uid() for _ in range(5)]
    async with store.db.connection() as c:
        if await (await c.execute("SELECT id FROM tenants LIMIT 1")).fetchone():
            raise RuntimeError("The demo requires an empty preview")
        await c.execute(
            """INSERT INTO tenants(id,name,key_hash,created,request_limit)
               VALUES(%s,'青苔阅读室',%s,%s,125)""",
            (tenant, digest(issue()), stamp - 86400),
        )
        await c.execute(
            """INSERT INTO providers(id,tenant_id,name,base_url,secret,model,speed,effort,is_default)
                VALUES(%s,%s,'OpenAI','https://api.openai.com/v1',%s,'gpt-5.4','auto','medium',true),
                (%s,%s,'阅读室网关','https://gateway.example.org/v1',%s,'gpt-5.4-mini','fast','low',false)""",
            (uid(), tenant, store.seal("demo-only"), uid(), tenant, store.seal("demo-only")),
        )
        skill_id = uid()
        await c.execute(
            """INSERT INTO skills(id,tenant_id,name,description,content)
                 VALUES(%s,%s,'reading-club','讨论读书会选书和开放话题时使用。',%s)""",
            (
                skill_id,
                tenant,
                "---\nname: reading-club\ndescription: 讨论读书会选书和开放话题时使用。\n---\n\n先问大家最近读到哪儿了。避免剧透，不替群友表态。",
            ),
        )
        await c.execute(
            """INSERT INTO profiles(id,tenant_id,name,model,instructions,skill,identity_text)
               VALUES(%s,%s,'群聊助手','','群里同时聊几件事时，挑最感兴趣的一句接。可以只听不说。',
               '周末活动在一楼阅览室。','你是喜欢读书和拍照的 AI 群友小满，说话简短，偶尔接梗。')""",
            (profile, tenant),
        )
        await c.execute(
            "INSERT INTO profile_skills VALUES(%s,%s,%s,0)", (tenant, profile, skill_id)
        )
        await c.execute(
            """INSERT INTO channels VALUES(%s,%s,'阅读室小助手','小助手',%s,%s,%s,%s)""",
            (
                channel,
                tenant,
                store.seal("demo-only"),
                digest("demo-only"),
                digest(issue()),
                stamp - 5,
            ),
        )
        await c.execute(
            "INSERT INTO nodes VALUES(%s,'kiri-east',%s,8,%s,3,'')", (node, digest(issue()), stamp)
        )
        await c.execute(
            """INSERT INTO rooms(id,tenant_id,channel_id,profile_id,node_id,room_type,
               group_name,remark,mode,created)
               VALUES(%s,%s,%s,%s,%s,1,'活动交流群','阅读室活动','adaptive',%s)""",
            (room, tenant, channel, profile, node, stamp - 86400),
        )
        for action, subject in [
            ("tenant.created", tenant),
            ("channel.created", channel),
            ("node.created", node),
            ("room.bound", room),
        ]:
            await audit(c, tenant, "admin", action, subject)
    await sample_activity(store)


async def sample_activity(store):
    # Exactly one synthetic tenant and room exist before this fixture runs.
    if store.cfg.dispatcher or store.cfg.live:
        raise RuntimeError("Sample data is disabled on live servers")
    examples = [
        ("阿林", "下周的读书会在哪间教室？", "下周在一楼阅览室。"),
        ("阿禾", "周末的分享会几点开始？", "周六下午两点开始，欢迎提前十分钟到场。"),
        ("小陶", "展览签到处在哪里？", "签到处在展厅入口左侧。"),
        ("宁宁", "没读完本月的书也可以来吗？", "可以，带上想讨论的问题就行。"),
        ("小周", "图书续借找谁？", "请在服务台办理，记得带上借阅证。"),
        ("晓风", "交换图书有数量限制吗？", "每人可以带三本，两本也可以。"),
        ("程程", "写作课要自带笔记本吗？", "建议带纸笔，现场也可以借用。"),
    ]
    stamp = now()
    groups = ["周末阅读小组", "展览志愿者", "新书共读会", "读者服务群", "图书交换区", "周三写作课"]
    activity = [
        4,
        4,
        2,
        1,
        0,
        2,
        1,
        4,
        7,
        10,
        14,
        11,
        16,
        21,
        18,
        13,
        15,
        12,
        16,
        24,
        29,
        22,
        18,
        20,
    ]
    async with store.db.connection() as c:
        tenant = await (await c.execute("SELECT id FROM tenants LIMIT 1")).fetchone()
        room = await (await c.execute("SELECT * FROM rooms LIMIT 1")).fetchone()
        await c.execute("UPDATE nodes SET seen=%s,online_count=3", (stamp,))
        west = uid()
        await c.execute(
            "INSERT INTO nodes VALUES(%s,'kiri-west',%s,12,%s,2,'')", (west, digest(issue()), stamp)
        )
        for i, name in enumerate([room["group_name"], *groups]):
            rid = room["id"] if not i else uid()
            if i:
                await c.execute(
                    """INSERT INTO rooms(id,tenant_id,channel_id,profile_id,node_id,room_type,group_name,mode,created)
                        VALUES(%s,%s,%s,%s,%s,1,%s,'adaptive',%s)""",
                    (
                        rid,
                        tenant["id"],
                        room["channel_id"],
                        room["profile_id"],
                        room["node_id"] if i < 4 else west,
                        name,
                        stamp - 90000,
                    ),
                )
            await c.execute(
                """UPDATE rooms SET enabled=%s,node_state=%s,agent_seen=%s,last_event=%s WHERE id=%s""",
                (
                    i != 5,
                    "running" if i not in (2, 5) else "stopped",
                    stamp - 5,
                    stamp - 60 * i * i - 5,
                    rid,
                ),
            )
            for hour, count in enumerate(activity):
                for j in range(i, count, 7):
                    ts = stamp - 86400 + 3600 * hour + 70 * j + 300
                    member, question, reply = examples[(j + hour) % len(examples)]
                    seq = (
                        await (
                            await c.execute(
                                """INSERT INTO messages(room_id,kind,sender,body,mentioned,received)
                          VALUES(%s,'group',%s,%s,%s,%s) RETURNING seq""",
                                (rid, member, question, j % 5 == 0, ts),
                            )
                        ).fetchone()
                    )["seq"]
                    if (j + hour) % 5 == 0:
                        run = uid()
                        await c.execute(
                            """INSERT INTO runs VALUES(%s,%s,%s,%s,'completed',%s,%s,438)""",
                            (run, rid, seq, seq, ts, ts + 1),
                        )
                        await c.execute(
                            """INSERT INTO replies(id,room_id,run_id,anchor,body,state,created,changed,generation)
                            VALUES(%s,%s,%s,%s,%s,'preview',%s,%s,1)""",
                            (uid(), rid, run, seq, reply, ts + 1, ts + 1),
                        )
            await c.execute(
                "UPDATE rooms SET cursor_seq=(SELECT max(seq) FROM messages WHERE room_id=%s) WHERE id=%s",
                (rid, rid),
            )
