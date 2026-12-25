"""工具块（dfy/core/cards.py）：名片、走进去才读的说明、"用工具"翻成里层的程序。"""

from dfy.core.cards import MAKE, MORE, PLAY, SOCIAL, Cards
from dfy.tools import AWAKE, NIGHT, Result, Tool, Toolbox
from dfy.tools.draw import DRAW as DRAW_TOOL


def tool(name, props=None, required=(), when=AWAKE, run=None, describe=None):
    return Tool(name=name, describe=describe or f"我能{name}。", label=name, when=when,
                params={"type": "object", "properties": props or {}, "required": list(required)},
                run=run or (lambda hands, args, n=name: f"{n} 做了：{sorted(args.items())}"))


def box(*extra):
    return Toolbox([
        tool("look_at_phone"),
        tool("send", {"what": {"type": "string", "description": "发什么"}, "about": {"type": "string"}},
             required=["what"]),
        tool("draw", {"prompt": {"type": "string", "description": "画什么"}, "shape": {"type": "string"}},
             required=["prompt"], run=lambda h, a: Result("画好了", ({"file": "x.png", "type": "image/png"},))),
        tool("uncollect", {"id": {"type": "integer"}, "why": {"type": "string"}}, required=["id", "why"], when=NIGHT),
        tool("web_search", {"query": {"type": "string"}}, required=["query"]),
        tool("web_fetch", {"url": {"type": "string"}}, required=["url"]),
        tool("studio_run", {"path": {"type": "string"}}),
        tool("studio_my_weather", describe="我能查天气。\n更多说明"),
        tool("write_today", {"add": {"type": "array"}}),  # 她手上那几样接的（记·今日已经发生），不进任何一块
        tool("more", run=lambda h, a: "后面还有一段"),
        *extra,
    ])


def test_draw_card_does_not_expose_painter_selection():
    base = "想画一张图、或者让一张图动起来时；画图可以带上我的人设图、私信或群里看过的图、收藏或工作室里的画当参考"
    base += "。除了平时那身街头日常，我还有别的衣服：黑大衣、暖冬斗篷。画我穿这几身时只写是哪一身，样子照人设图；要改哪里才写哪里"
    assert Cards(Toolbox([DRAW_TOOL])).blocks["画画"].when == base
    assert Cards(Toolbox([tool("animate")])).blocks["画画"].when == base


def test_chat_hints_follow_the_session_without_changing_the_shared_tool():
    from dfy.tools.phone import MESSAGE_HIM

    tools = box(MESSAGE_HIM)
    for apps, hint in [((), "没接聊天软件"), (("qq",), "只接了 QQ"), (("discord",), "只接了 Discord")]:
        cards = Cards(tools, chat_apps=apps)
        assert hint in cards.card_text() and hint in cards.manual("聊天")
        assert hint in cards.toolbox.get("message_him").describe
    assert "自带 Discord 和 QQ" in Cards(tools).card_text()
    assert "接着 Discord 和 QQ" in Cards(tools).manual("聊天")


def test_blocks_follow_the_session_tools():
    c = Cards(box())
    assert list(c.blocks) == ["聊天", "搜", "收藏", "画画", "工作室", "weather"]
    assert [a.do for a in c.blocks["搜"].actions] == ["搜", "读网页"]
    assert [a.do for a in c.blocks["工作室"].actions] == ["跑"]  # 工作室自带的按前缀归进来，认得的换成中文
    assert c.blocks["weather"].kind == MAKE and c.blocks["weather"].when == "我能查天气。"
    assert "write_today" not in {a.tool for b in c.blocks.values() for a in b.actions}


def test_extras_ride_after_their_block_manual():
    """块的说明后面附的那一段（工作室的说明书、「聊天」「群」的表情清单）：只附在那一块后面。"""
    c = Cards(box(tool("look_at_group")), extras={"聊天": "【能用的表情】……", "群": "【能用的表情】……"})
    assert c.manual("聊天").endswith("\n【能用的表情】……") and c.manual("群").endswith("\n【能用的表情】……")
    assert "能用的表情" not in c.manual("搜")


def test_own_tools_sit_on_the_card_the_way_she_declared():
    """她在 tools.toml 里声明的摆法：写了同一个 block 的几样归成一块、各是一种做法，哪一类、名片上那一句也照她写的；
    没写 block 的照旧一样一块（写了 kind 就照它）。块名撞了身体的，身体的优先，她那一样自己成一块。"""
    import dataclasses

    def placed(name, **how):
        return dataclasses.replace(tool(name, {"x": {"type": "string"}}, required=["x"], describe=f"我能{name}。"), placed=how)

    c = Cards(box(
        placed("studio_my_board_move", block="棋", do="下", kind=PLAY, card="想和他下棋时"),
        placed("studio_my_board_look", block="棋", do="看"),
        placed("studio_my_board_zz", block="棋", do="下"),  # 做法重名：只留前一个（按工具名排）
        placed("studio_my_clock", kind=SOCIAL),
        placed("studio_my_mine", block="搜", do="看"),  # 撞了身体的「搜」
    ))
    b = c.blocks["棋"]
    assert (b.kind, b.when) == (PLAY, "想和他下棋时")
    assert [(a.do, a.tool, a.on) for a in b.actions] == [("看", "studio_my_board_look", "x"), ("下", "studio_my_board_move", "x")]
    assert c.blocks["clock"].kind == SOCIAL and c.blocks["weather"].kind == MAKE
    assert [a.tool for a in c.blocks["搜"].actions] == ["web_search", "web_fetch"]
    assert [(a.do, a.tool) for a in c.blocks["mine"].actions] == [("用", "studio_my_mine")]
    assert "- 棋（看、下）：想和他下棋时" in c.card_text()
    _, act, args = c.resolve({"block": "棋", "do": "下", "on": "H8"})
    assert act.tool == "studio_my_board_move" and args == {"x": "H8"}


def test_unregistered_tool_is_not_lost():
    c = Cards(box(tool("new_thing")))
    assert c.blocks["new_thing"].actions[0].tool == "new_thing"


def test_card_text_groups_by_kind():
    text = Cards(box()).card_text()
    assert text.index(f"{SOCIAL}：") < text.index(f"{PLAY}：") < text.index(f"{MAKE}：")
    assert "- 画画：想画一张图、或者让一张图动起来时；画图可以带上我的人设图、私信或群里看过的图、收藏或工作室里的画当参考" in text


def test_use_translates_and_puts_manual_first_time():
    c = Cards(box())
    name, out = c.call(None, {"block": "聊天", "do": "发", "on": "画的/猫.png", "with": {"about": "给你"}}, night=False)
    assert name == "send"
    assert out.startswith("【聊天的说明】") and "do「发」；on：发什么" in out
    assert out.endswith("send 做了：[('about', '给你'), ('what', '画的/猫.png')]")
    _, again = c.call(None, {"block": "聊天", "do": "看手机"}, night=False)
    assert not again.startswith("【聊天的说明】")  # 这一段里读过了，不再带


def test_images_come_back_with_manual():
    c = Cards(box())
    _, out = c.call(None, {"block": "画画", "do": "画", "on": "一只猫"}, night=False)
    assert isinstance(out, Result) and out.text.startswith("【画画的说明】") and out.text.endswith("画好了")
    assert out.images[0]["file"] == "x.png"


def test_inner_refusal_uses_her_words():
    c = Cards(box())
    c.read.add("画画")
    _, out = c.call(None, {"block": "画画", "do": "画"}, night=False)  # 没填 on：prompt 缺了
    assert out.startswith("画画·画 没做：")
    c.read.add("收藏")
    _, out = c.call(None, {"block": "收藏", "do": "拿掉", "on": 3, "with": {"why": "不喜欢了"}}, night=False)
    assert out.startswith("收藏·拿掉 没做：") and "只在大睡那次整理时做" in out


def test_bad_block_or_do():
    c = Cards(box())
    name, out = c.call(None, {"block": "钓鱼", "do": "钓"}, night=False)
    assert name is None and "没有叫\"钓鱼\"的工具块" in out and "画画" in out
    name, out = c.call(None, {"block": "画画", "do": "唱"}, night=False)
    assert name is None and "能做的：画、接着看" in out
    name, out = c.call(None, {"block": "画画", "do": "画", "with": "随便"}, night=False)
    assert name is None and "with 要是一个对象" in out


def test_more_in_any_block():
    c = Cards(box())
    c.read.add("搜")
    name, out = c.call(None, {"block": "搜", "do": MORE}, night=False)
    assert (name, out) == ("more", "后面还有一段")


def test_inner_name_also_works_as_do():
    c = Cards(box())
    c.read.add("搜")
    name, _ = c.call(None, {"block": "搜", "do": "web_fetch", "with": {"url": "https://x"}}, night=False)
    assert name == "web_fetch"


def test_the_programs_own_name_works_as_do():
    """工作室的手册、插件的回话写的是它们自己的叫法（run、my_weather）：do 写这个也认，说明里也标着。"""
    c = Cards(box())
    c.read.update({"工作室", "weather"})
    assert c.call(None, {"block": "工作室", "do": "run", "with": {"path": "a.py"}}, night=False)[0] == "studio_run"
    assert c.call(None, {"block": "weather", "do": "my_weather"}, night=False)[0] == "studio_my_weather"
    assert "do「跑」（run）" in c.manual("工作室") and "do「用」（my_weather）" in c.manual("weather")
    assert "（look_at_phone）" not in c.manual("聊天")  # 身体自己的工具不标


def test_on_goes_to_the_only_required_param_of_an_auto_action():
    """自动归进来的做法："对什么"填进那个程序唯一的必填参数；没有这样一个参数时照实说放 with，不悄悄丢掉。"""
    c = Cards(box(tool("studio_view", {"path": {"type": "string", "description": "哪张图"}}, required=["path"])))
    c.read.add("工作室")
    name, out = c.call(None, {"block": "工作室", "do": "看图", "on": "a.png"}, night=False)
    assert name == "studio_view" and "('path', 'a.png')" in out
    name, out = c.call(None, {"block": "工作室", "do": "跑", "on": "a.py"}, night=False)  # path 不是必填
    assert name is None and "「工作室·跑」没有\"对什么\"，参数都放 with" in out
    assert "do「看图」（view）；on：哪张图" in c.manual("工作室")


def test_more_does_not_count_as_entering_a_block():
    """「接着看」只是往下翻：填了一块还没读过说明的，也不贴说明、不算读过。"""
    c = Cards(box())
    name, out = c.call(None, {"block": "工作室", "do": MORE}, night=False)
    assert (name, out) == ("more", "后面还有一段") and "工作室" not in c.read
