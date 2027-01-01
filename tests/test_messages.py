import pytest

from roomcenter.messages import parse

EVENT = dict(
    roomType=1,
    groupName="星云书房",
    groupRemark="书房一组",
    receivedName="读者",
    spoken="今天开门吗？",
    atMe=False,
    textType=1,
)


@pytest.mark.parametrize("at", [False, "false", None, True, "true"])
def test_all_group_text(at):
    m = parse(dict(EVENT, atMe=at))
    assert m and m.text == EVENT["spoken"] and m.target == "书房一组"
    assert m.mentioned == (at in (True, "true"))


def test_multi_line_and_non_text():
    m = parse(
        dict(
            EVENT,
            roomType="3",
            textType="15",
            rawSpoken="小明\n几点？",
            messageId=10,
            groupRemark=None,
        )
    )
    assert (m.target, m.message_id, m.text) == ("星云书房", "10", "小明\n几点？")
    pic = parse(dict(EVENT, textType=2, spoken="", fileBase64="no raw bytes"))
    assert pic.text == "[图片]" and "bytes" not in repr(pic)


@pytest.mark.parametrize(
    "overrides",
    [
        dict(roomType=True),
        dict(roomType=2),
        dict(roomType="4"),
        dict(receivedName=None),
        dict(messageId=[]),
        dict(spoken="\x00"),
        dict(groupRemark="\n"),
        dict(spoken=" "),
    ],
)
def test_malformed_or_dm(overrides):
    assert parse(dict(EVENT, **overrides)) is None
