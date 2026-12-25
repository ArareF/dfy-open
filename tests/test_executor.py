"""同步手脚执行层（dfy/core/executor.py）：意图翻译、原文机械透传、零延迟接着看、反问不瞎猜、静默自纠与离线回放。"""

import json
from dataclasses import replace

import httpx
import pytest

from dfy import config, images
from dfy import events as ev
from dfy.core import executor, hand
from dfy.core.cards import Cards
from dfy.llm import DeepSeek
from dfy.replay import replay
from dfy.simworld import fake_completion, local
from dfy.tools import Tool, Toolbox
from dfy.tools.collection import COLLECT, COLLECTED_TO_STUDIO
from dfy.tools.draw import tool as draw_tool
from dfy.tools.voice import HIS_TO_STUDIO

from .conftest import DAY


def _ds_transport(replies):
    """按顺序返回假 DeepSeek 响应，并记录每次请求体。"""
    queue = list(replies)
    seen = []

    def handle(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen.append(body)
        item = queue.pop(0)
        if isinstance(item, int):
            return httpx.Response(item, json={"error": {"message": "boom"}})
        content = json.dumps(item, ensure_ascii=False) if isinstance(item, dict) else item
        return httpx.Response(200, json={
            "model": config.HAND_MODEL,
            "choices": [{"message": {"role": "assistant", "content": content}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 300, "prompt_cache_hit_tokens": 0, "completion_tokens": 40},
        })

    return httpx.MockTransport(handle), seen


def _make_cards(log_calls: list):
    """构造一个带聊天、群、more 的轻量工具箱，方便独立单测。"""
    def run_look(hands, args):
        log_calls.append(("look_at_phone", args))
        return "他刚发来一条：晚上吃啥？"

    def run_msg(hands, args):
        log_calls.append(("message_him", args))
        return f"已发：{args['text']}"

    def run_say_in(hands, args):
        log_calls.append(("say_in", args))
        return f"群[{args['group']}]已发：{args['text']}"

    def run_more(hands, args):
        log_calls.append(("more", args))
        return "后半段内容"

    tb = Toolbox([
        Tool("look_at_phone", "我能看手机上的私信", {"type": "object", "properties": {}}, "看手机", run=run_look),
        Tool("message_him", "我能发私信给他",
             {"type": "object", "properties": {"text": {"type": "string"}, "reply": {"type": "string"}},
              "required": ["text"]}, "发私信", run=run_msg),
        Tool("say_in", "我能在群里说话",
             {"type": "object", "properties": {"group": {"type": "string"}, "text": {"type": "string"}},
              "required": ["group", "text"]}, "群里说话", run=run_say_in),
        Tool("more", "往下看", {"type": "object", "properties": {}}, "接着看", run=run_more),
    ])
    return Cards(tb, extras={"聊天": "可用表情：[开心]、[点赞]"})


def test_executor_translates_and_injects_verbatim_without_dumping_manual(awake_at):
    """不思考 Flash 把自然语言译成精确调用；text 经 $TEXT 原样机械替换；结果不倾倒块说明书。"""
    rig = awake_at("10:00")
    calls = []
    cards = _make_cards(calls)
    verbatim = "原封不动！\n带缩进：\n    def f(): return '$TEXT_SAFE'"
    transport, seen = _ds_transport([{"tool": "message_him", "args": {"text": config.HAND_TEXT_TOKEN}}])
    ds = DeepSeek("k", rig.clock, rig.awake.rec.model_call, transport)

    name, out = executor.execute(ds, cards, rig.awake,
                                 {"block": "聊天", "say": "用聊天软件把这段话发给他", "text": verbatim},
                                 night=False)
    assert name == "message_him"
    assert out == f"已发：{verbatim}"
    assert calls == [("message_him", {"text": verbatim})]
    assert "【聊天的说明】" not in out
    # 验证是不思考 + json_mode，且正文未被整段塞给手脚层去抄写
    assert len(seen) == 1
    assert seen[0]["thinking"] == {"type": "disabled"}
    assert seen[0]["response_format"] == {"type": "json_object"}
    assert "可用表情：[开心]" in seen[0]["messages"][0]["content"]
    assert rig.events(ev.MODEL_CALL)[-1].payload["role"] == "hand"


def _execute_draw(rig, intent, *attempts):
    calls = []

    def record(hands, args):
        calls.append(args)
        return "画好了"

    cards = Cards(Toolbox([replace(draw_tool(("GPT",)), run=record)]))
    transport, seen = _ds_transport([{"tool": "draw", "args": args} for args in attempts])
    ds = DeepSeek("k", rig.clock, rig.awake.rec.model_call, transport)
    assert executor.execute(ds, cards, rig.awake, {"block": "画画", **intent}, night=False) == ("draw", "画好了")
    assert len(seen) == len(attempts) and len(calls) == 1
    return calls[0], seen


def test_draw_retries_when_style_is_prepended_to_verbatim(awake_at):
    text = "靠墙手插兜，\n  望向窗外。"
    args, seen = _execute_draw(awake_at(), {"say": "按原文画", "text": text},
                               {"prompt": "卡通角色插画，$TEXT"}, {"prompt": "$TEXT"})
    assert "prompt 必须只填" in seen[1]["messages"][-1]["content"]
    assert args == {"prompt": text}


def test_draw_shows_the_whole_text_and_what_each_sheet_wears(awake_at):
    """选参考图要看原文后半段写的衣服：画画把原文整段给它看，说明里每张人设图写明穿什么。"""
    text = "雪夜的街。" * 20 + "穿黑色长大衣，竖构图。"
    args, seen = _execute_draw(awake_at(), {"say": "画我站在街上", "text": text},
                               {"prompt": "$TEXT", "refs": ["我:黑大衣"], "shape": "竖"})
    system, user = [m["content"] for m in seen[0]["messages"]]
    assert text in user and text not in system
    for name, look in config.OUTFITS.items():
        assert f"「我:{name}」：{look}" in system
    assert args == {"prompt": text, "refs": ["我:黑大衣"], "shape": "竖"}


def test_draw_candidates_are_live_and_only_in_user_message(awake_at, tmp_path):
    rig = awake_at(images_dir=tmp_path)
    rec = rig.awake.rec
    for i in range(4):
        rec(ev.DRAW, {"path": f"画的/窗口{i}.png", "prompt": f"雨夜{i}", "groups": []})
    rec(ev.DRAW, {"path": "画的/失败.png", "prompt": "未完成", "error": "失败", "groups": []})
    pic = images.save(b"fox", "image/png", tmp_path)
    msg = rec(ev.MESSAGE_IN, {"text": "", "images": [pic], "platform_id": "1"})
    dm = rec(ev.LOOK, {"msg": msg.seq, "file": pic["file"], "seen": "白狐狸"})
    group = {"channel": "qq:500", "channel_name": "二号群"}
    cat = images.save(b"cat", "image/png", tmp_path, config.SEEN_IMAGES)
    moving = {"type": "video/mp4", "file": "moving.mp4"}
    (tmp_path / moving["file"]).write_bytes(b"video")
    gone = {"type": "image/png", "file": "gone.png"}
    msg = rec(ev.GROUP_IN, {**group, "kind": "message", "author_id": "qq:7", "author": "小明",
                            "platform_id": "qq:2", "text": "", "images": [cat, moving, gone]})
    looks = [rec(ev.GROUP_LOOK, {**group, "msg": msg.seq, "file": p["file"], "glance": desc})
             for p, desc in zip((cat, moving, gone), ("花猫", "跳舞动图", "过期图片"))]
    _, seen = _execute_draw(rig, {"say": "画雨景"}, {"prompt": "雨景"})
    system, user = [m["content"] for m in seen[0]["messages"]]
    at = f"{rig.clock.now().astimezone(config.LIFE_TZ):%m-%d %H:%M}"
    assert "近期的图" in user
    for line in ("画的/窗口3.png：雨夜3", "画的/窗口1.png：雨夜1",
                 f"看过的图:#{dm.seq}：{at} 他发的白狐狸", f"看过的图:#{looks[0].seq}：{at} 群「二号群」里小明发的花猫"):
        assert line in user and line not in system
    assert all(x not in user for x in ("窗口0.png", "失败.png", "跳舞动图", "过期图片"))
    dm_ref, group_ref = f"看过的图:#{dm.seq}", f"看过的图:#{looks[0].seq}"
    good = {"prompt": "改花猫", "refs": [group_ref, dm_ref]}
    args, _ = _execute_draw(rig, {"say": "把群里刚发的图照着改一下"},
                            {"prompt": "改花猫", "refs": [dm_ref, group_ref]}, good)
    assert args == good


@pytest.mark.parametrize("say, bad", [
    ("照上一张改", []), ("照上一张改", ["我:完全体"]),
    ("照上一张改", ["我:完全体", "画的/狐狸.png"]),
    ("照上一张改", ["画的/旧图.png", "画的/狐狸.png"]),
    ("把他刚发的图照着改一下", ["画的/狐狸.png"]),
    ("照他刚发的图", []), ("照他刚发的图", ["我:完全体"]),
    ("画狐狸", ["看过的图:#999999"]),
])
def test_draw_repairs_missing_or_invented_reference_before_drawing(awake_at, tmp_path, say, bad):
    rig = awake_at(images_dir=tmp_path)
    rec = rig.awake.rec
    path = "画的/狐狸.png"
    rec(ev.DRAW, {"path": "画的/旧图.png", "prompt": "旧图", "groups": []})
    rec(ev.DRAW, {"path": path, "prompt": "狐狸", "groups": []})
    pic = images.save(b"fox", "image/png", tmp_path)
    msg = rec(ev.MESSAGE_IN, {"text": "", "images": [pic], "platform_id": "1"})
    look = rec(ev.LOOK, {"msg": msg.seq, "file": pic["file"], "seen": "狐狸"})
    good = {"prompt": "狐狸", "refs": [path if "上一张" in say else f"看过的图:#{look.seq}"]}
    args, _ = _execute_draw(rig, {"say": say}, {"prompt": "狐狸", "refs": bad}, good)
    assert args == good


def test_a_picture_from_his_dm_is_never_swapped_for_his_voice(awake_at, tmp_path):
    """她要把他私信发的图放进工作室：填「他」会对上他最近的语音，要退回去选图；她说的就是语音时照旧。"""
    rig = awake_at("11:40", images_dir=tmp_path)
    rec = rig.awake.rec
    pic = images.save(b"horns", "image/png", tmp_path)
    msg = rec(ev.MESSAGE_IN, {"text": "这个是卡牌的", "images": [pic], "platform_id": "1"})
    look = rec(ev.LOOK, {"msg": msg.seq, "file": pic["file"], "seen": "带角的女孩"})
    calls = []

    def record(hands, args):
        calls.append(args)
        return "好了"
    cards = Cards(Toolbox([replace(HIS_TO_STUDIO, run=record)]))
    voice, good = {"which": "他", "why": "P 帽子"}, {"which": f"看过的图:#{look.seq}", "why": "P 帽子"}
    for say, want in (("把他私信里发的最近一张图片放进工作室", good), ("把他发的带角的那张放进工作室", good),
                      ("把他最近那条语音放进工作室", voice)):
        calls.clear()
        transport, _ = _ds_transport([{"tool": "his_to_studio", "args": voice}, {"tool": "his_to_studio", "args": good}])
        ds = DeepSeek("k", rig.clock, rec.model_call, transport)
        assert executor.execute(ds, cards, rig.awake, {"block": "聊天", "say": say}, night=False) == ("his_to_studio", "好了")
        assert calls == [want]


@pytest.mark.parametrize("block, tool, fill", [
    ("收藏", "collection_to_studio", lambda which: {"which": which, "group": "卡牌"}),
    ("收藏", "collect", lambda which: {"which": which, "group": "卡牌", "why": "P 帽子的原图"}),
    ("画画", "draw", lambda which: {"prompt": "加圣诞帽", "refs": [which]}),
])
def test_the_picture_she_means_wins_over_an_older_one_with_the_same_words(awake_at, tmp_path, block, tool, fill):
    """她说「早点睡觉 11:40 发的紫发女孩」：昨天别人那张写着"紫发女孩"也不能拿来顶，要按编号认准她说的那张。"""
    rig = awake_at("11:40", images_dir=tmp_path)
    rec = rig.awake.rec
    group = {"channel": "qq:500", "channel_name": "卡牌"}

    def shown(author, data, glance, **kw):
        pic = images.save(data, "image/png", tmp_path, config.SEEN_IMAGES)
        msg = rec(ev.GROUP_IN, {**group, "kind": "message", "author_id": "qq:7", "author": author,
                                "platform_id": f"qq:{author}", "text": "（发了1张图片）", "images": [pic], **kw})
        return rec(ev.GROUP_LOOK, {**group, "msg": msg.seq, "file": pic["file"], "glance": glance})

    shown("Dave", b"old", "一名紫发女孩抛出小人", sent_at=local(DAY, "10:34").isoformat())
    wanted = shown("早点睡觉(bug,@我)", b"new", "浅紫色长发、带角的半身像")
    good = fill(f"看过的图:#{wanted.seq}")
    calls = []

    def record(hands, args):
        calls.append(args)
        return "好了"

    inner = {"collection_to_studio": COLLECTED_TO_STUDIO, "collect": COLLECT, "draw": draw_tool(("GPT",))}[tool]
    cards = Cards(Toolbox([replace(inner, run=record)]))
    for say in ("把 11:40 那张紫发女孩拿来", "把早点睡觉发的那张紫发女孩拿来"):
        for bad in ("看过的图:紫发女孩", "看过的图:谁也没写过的词", "看过的图:#999999"):
            calls.clear()
            transport, seen = _ds_transport([{"tool": tool, "args": fill(bad)}, {"tool": tool, "args": good}])
            ds = DeepSeek("k", rig.clock, rec.model_call, transport)
            assert executor.execute(ds, cards, rig.awake, {"block": block, "say": say}, night=False) == (tool, "好了")
            assert calls == [good] and f"看过的图:#{wanted.seq}" in seen[0]["messages"][-1]["content"]
    # 她说的就是旧的那张：照词找到的合得上，不拦
    calls.clear()
    old = fill("看过的图:紫发女孩")
    transport, seen = _ds_transport([{"tool": tool, "args": old}])
    ds = DeepSeek("k", rig.clock, rec.model_call, transport)
    executor.execute(ds, cards, rig.awake, {"block": block, "say": "Dave 发的那张紫发女孩"}, night=False)
    assert calls == [old] and len(seen) == 1


def test_executor_more_shortcuts_without_calling_llm(awake_at):
    """say='接着看' 零模型短路直接走 more，不花钱不增延迟。"""
    rig = awake_at("10:00")
    calls = []
    cards = _make_cards(calls)
    transport, seen = _ds_transport([])
    ds = DeepSeek("k", rig.clock, rig.awake.rec.model_call, transport)

    name, out = executor.execute(ds, cards, rig.awake, {"say": "接着看"}, night=False)
    assert name == "more" and out == "后半段内容"
    assert seen == [] and calls == [("more", {})]


def test_executor_ask_and_manual_on_demand(awake_at):
    """缺关键信息返回反问不瞎猜；明确想看说明书时按需返回完整 manual。"""
    rig = awake_at("10:00")
    calls = []
    cards = _make_cards(calls)
    transport, _ = _ds_transport([
        {"ask": "请说明要发到哪个群"},
        {"manual": True},
    ])
    ds = DeepSeek("k", rig.clock, rig.awake.rec.model_call, transport)

    name1, out1 = executor.execute(ds, cards, rig.awake, {"block": "群", "say": "发一句你好"}, night=False)
    assert name1 is None and "需要确认：请说明要发到哪个群" in out1 and calls == []

    name2, out2 = executor.execute(ds, cards, rig.awake, {"block": "聊天", "say": "看看我能用哪些表情"}, night=False)
    assert name2 is None and "【聊天的说明】" in out2 and "[开心]" in out2 and calls == []


def test_executor_self_repairs_once_and_blocks_cross_block_tools(awake_at):
    """手脚层第一次填错参数或越界调别块工具，静默自纠重试 1 次成功，不打扰主大脑。"""
    rig = awake_at("10:00")
    calls = []
    cards = _make_cards(calls)
    transport, seen = _ds_transport([
        {"tool": "say_in", "args": {"group": "卡牌", "text": "越界调群"}},  # 不在「聊天」块里
        {"tool": "look_at_phone", "args": {}},  # 自纠成功
    ])
    ds = DeepSeek("k", rig.clock, rig.awake.rec.model_call, transport)

    name, out = executor.execute(ds, cards, rig.awake, {"block": "聊天", "say": "看看私信"}, night=False)
    assert name == "look_at_phone" and "晚上吃啥" in out
    assert len(seen) == 2 and "本块没有叫" in seen[1]["messages"][-1]["content"]


def test_executor_tells_her_what_this_call_left_undone(awake_at):
    """一句话托了两件事：做了第一件，没做的那件接在结果后面照实说；都做到了的不提。"""
    rig = awake_at("10:00")
    calls = []
    transport, seen = _ds_transport([{"tool": "look_at_phone", "args": {}, "left": "跟他说晚上吃面"},
                                     {"tool": "look_at_phone", "left": ""}])
    ds = DeepSeek("k", rig.clock, rig.awake.rec.model_call, transport)
    ask = {"block": "聊天", "say": "看看私信，再跟他说晚上吃面"}
    assert executor.execute(ds, _make_cards(calls), rig.awake, ask, night=False)[1] == (
        "他刚发来一条：晚上吃啥？\n还有「跟他说晚上吃面」没做，要做就再说一次。")
    assert executor.execute(ds, _make_cards(calls), rig.awake, ask, night=False)[1] == "他刚发来一条：晚上吃啥？"
    assert len(seen) == 2 and calls == [("look_at_phone", {})] * 2


def test_executor_takes_params_written_beside_the_tool(awake_at):
    """漏写 args 这一层也照样做，不多问一次模型；多出来的参数照旧被校验拦下。"""
    rig = awake_at("10:00")
    calls = []
    transport, seen = _ds_transport([{"tool": "message_him", "text": "在吗", "ask": ""},
                                     {"tool": "message_him", "text": "在吗", "loud": True},
                                     {"tool": "message_him", "args": {"text": "在的"}}])
    ds = DeepSeek("k", rig.clock, rig.awake.rec.model_call, transport)
    for said in ("在吗", "在的"):
        assert executor.execute(ds, _make_cards(calls), rig.awake, {"block": "聊天", "say": "问他在不在"},
                                night=False) == ("message_him", f"已发：{said}")
    assert len(seen) == 3 and calls == [("message_him", {"text": "在吗"}), ("message_him", {"text": "在的"})]


def test_executor_handles_llm_failure_transparently(awake_at):
    """手脚层模型挂了照实报错，绝不静默失败。"""
    rig = awake_at("10:00")
    cards = _make_cards([])
    transport, _ = _ds_transport([503, 503])
    ds = DeepSeek("k", rig.clock, rig.awake.rec.model_call, transport)

    name, out = executor.execute(ds, cards, rig.awake, {"block": "聊天", "say": "看手机"}, night=False)
    assert name is None and "手脚层暂时没响应" in out


def test_core_use_via_hand_executor_replays_cleanly(awake_at, tmp_path):
    """主循环经 use(block, say) 走同步手脚层，记 model_call(hand) 与 model_io，离线回放零分叉。"""
    rig = awake_at("10:00", db=tmp_path / "e.db")
    step = {"i": 0}

    class _Agent:
        def respond(self, body):
            step["i"] += 1
            if step["i"] == 1:
                return fake_completion({
                    "role": "assistant", "content": "", "reasoning_content": "看看手机。",
                    "tool_calls": [{"id": "c1", "type": "function",
                                    "function": {"name": hand.USE,
                                                 "arguments": json.dumps({"block": "聊天", "say": "看看手机私信"},
                                                                         ensure_ascii=False)}}],
                })
            return fake_completion({"role": "assistant", "content": "", "reasoning_content": "没事，安静待着。",
                                    "tool_calls": [{"id": "c2", "type": "function",
                                                    "function": {"name": hand.QUIET, "arguments": "{}"}}]})

    rig.world.agent = _Agent()
    orig_deepseek = rig.world._deepseek

    def fake_ds(body):
        if body.get("thinking") == {"type": "disabled"} and (body.get("response_format") or {}).get("type") == "json_object":
            rig.world.calls.append("hand")
            return httpx.Response(200, json={
                "model": config.HAND_MODEL,
                "choices": [{"message": {"role": "assistant",
                                         "content": json.dumps({"tool": "look_at_phone", "args": {}})},
                             "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 300, "prompt_cache_hit_tokens": 0, "completion_tokens": 20},
            })
        return orig_deepseek(body)

    rig.world._deepseek = fake_ds
    rig.awake.boot()
    rig.awake.run_until(local(DAY, "10:05"))
    hand_calls = [e for e in rig.events(ev.MODEL_CALL) if e.payload.get("role") == "hand"]
    assert len(hand_calls) == 1
    assert any(e.payload.get("name") == hand.USE and "【聊天的说明】" not in e.payload.get("content", "")
               for e in rig.events(ev.TOOL_RESULT))
    r = replay(rig.log, reason="测试手脚层回放", persona=rig.persona, clock=rig.clock, images_dir=tmp_path / "images")
    assert r.ok, r.divergence and (r.divergence.why, r.divergence.expected, r.divergence.got)


def test_executor_blocks_hallucinated_text_token_and_self_repairs(awake_at):
    """未提供 text（或传空串）时，手脚层幻觉输出 $TEXT 必须被硬拦截并静默自纠，绝不发往底层工具。"""
    rig = awake_at("10:00")
    calls = []
    cards = _make_cards(calls)
    transport, seen = _ds_transport([
        {"tool": "message_him", "args": {"text": config.HAND_TEXT_TOKEN}},
        {"tool": "message_him", "args": {"text": "好的，下次分开写。"}},
        {"tool": "message_him", "args": {"text": config.HAND_TEXT_TOKEN}},
        {"tool": "message_him", "args": {"text": "空串也一样"}},
    ])
    ds = DeepSeek("k", rig.clock, rig.awake.rec.model_call, transport)

    name1, out1 = executor.execute(ds, cards, rig.awake,
                                   {"block": "聊天", "say": "回他：好的，下次分开写。"}, night=False)
    assert name1 == "message_him" and out1 == "已发：好的，下次分开写。"
    assert calls[0] == ("message_him", {"text": "好的，下次分开写。"})
    assert len(seen) == 2 and config.HAND_TEXT_TOKEN in seen[1]["messages"][-1]["content"]

    name2, out2 = executor.execute(ds, cards, rig.awake,
                                   {"block": "聊天", "say": "回他：空串也一样", "text": ""}, night=False)
    assert name2 == "message_him" and out2 == "已发：空串也一样"
    assert calls[1] == ("message_him", {"text": "空串也一样"})


def test_executor_never_leaks_text_token_even_after_retry_exhausted(awake_at):
    """未提供 text 时，哪怕手脚层自纠后仍输出 $TEXT（含拼接/嵌套），也彻底拒执行，物理零泄漏。"""
    rig = awake_at("10:00")
    calls = []
    cards = _make_cards(calls)
    transport, _ = _ds_transport([
        {"tool": "say_in", "args": {"group": "卡牌", "text": f"开头 {config.HAND_TEXT_TOKEN}"}},
        {"tool": "say_in", "args": {"group": "卡牌", "text": config.HAND_TEXT_TOKEN}},
    ])
    ds = DeepSeek("k", rig.clock, rig.awake.rec.model_call, transport)

    name, out = executor.execute(ds, cards, rig.awake,
                                 {"block": "群", "say": "在卡牌群里问大家晚饭吃啥"}, night=False)
    assert name is None and "用工具 没做" in out and calls == []


def test_executor_allows_literal_dollar_text_only_when_she_wrote_it_in_say(awake_at):
    """她自己在 say 里讨论 $TEXT 时允许发完整句，但手脚层偷懒只回孤立的 $TEXT 仍被拦下自纠。"""
    rig = awake_at("10:00")
    calls = []
    cards = _make_cards(calls)
    transport, _ = _ds_transport([
        {"tool": "message_him", "args": {"text": config.HAND_TEXT_TOKEN}},
        {"tool": "message_him", "args": {"text": "刚才不小心发了个 $TEXT 笑死"}},
    ])
    ds = DeepSeek("k", rig.clock, rig.awake.rec.model_call, transport)

    name, out = executor.execute(ds, cards, rig.awake,
                                 {"block": "聊天", "say": "回他：刚才不小心发了个 $TEXT 笑死"}, night=False)
    assert name == "message_him" and calls == [("message_him", {"text": "刚才不小心发了个 $TEXT 笑死"})]


def test_executor_blocks_dropping_verbatim_text_and_self_repairs(awake_at):
    """提供了非空 text 时，手脚层忘了用 $TEXT 而照抄截断预览，必须被拦截并自纠为机械透传全文。"""
    rig = awake_at("10:00")
    calls = []
    cards = _make_cards(calls)
    full_text = "第一行完整原话\n" + "很长很长的第二行" * 20 + "\n结尾不能丢"
    transport, seen = _ds_transport([
        {"tool": "message_him", "args": {"text": "第一行完整原话\n很长很长的..."}},  # 忘了用 $TEXT
        {"tool": "message_him", "args": {"text": config.HAND_TEXT_TOKEN}},  # 自纠成功
    ])
    ds = DeepSeek("k", rig.clock, rig.awake.rec.model_call, transport)

    name, out = executor.execute(ds, cards, rig.awake,
                                 {"block": "聊天", "say": "把这段完整发给他", "text": full_text}, night=False)
    assert name == "message_him" and calls == [("message_him", {"text": full_text})]
    assert len(seen) == 2 and config.HAND_TEXT_TOKEN in seen[1]["messages"][-1]["content"]
    # 验证首次 user prompt 不会把 100 字长预览塞给手脚层诱发抄写
    assert "很长很长的第二行" * 5 not in seen[0]["messages"][1]["content"]


def test_executor_preserves_verbatim_containing_token_literally(awake_at):
    """她亲手放在 text 里的原文自己包含 $TEXT 时，机械透传原样保留不二次破坏。"""
    rig = awake_at("10:00")
    calls = []
    cards = _make_cards(calls)
    verbatim = "echo '$TEXT' && print('$TEXT')"
    transport, _ = _ds_transport([{"tool": "message_him", "args": {"text": config.HAND_TEXT_TOKEN}}])
    ds = DeepSeek("k", rig.clock, rig.awake.rec.model_call, transport)

    name, out = executor.execute(ds, cards, rig.awake,
                                 {"block": "聊天", "say": "原样发给他", "text": verbatim}, night=False)
    assert name == "message_him" and calls == [("message_him", {"text": verbatim})]


def test_executor_group_block_lists_non_empty_tuple_groups(awake_at):
    """hands.state.groups 是 tuple[Group, ...]：进「群」块时正常列出所有群全称，绝不因 .values() 崩溃。"""
    rig = awake_at("10:00")
    rig.awake.boot()
    rig.awake.rec(ev.GROUP_IN, {
        "kind": "message", "channel": "qq:123", "channel_name": "卡牌交流群",
        "platform_id": "qq:1", "author_id": "qq:9", "author": "小明", "text": "叫一下小雨",
    })
    assert isinstance(rig.awake.state.groups, tuple) and len(rig.awake.state.groups) == 1

    calls = []
    cards = _make_cards(calls)
    transport, seen = _ds_transport([{"tool": "say_in", "args": {"group": "卡牌交流群", "text": "来了"}}])
    ds = DeepSeek("k", rig.clock, rig.awake.rec.model_call, transport)

    name, out = executor.execute(ds, cards, rig.awake,
                                 {"block": "群", "say": "在卡牌群说一声来了"}, night=False)
    assert name == "say_in" and "卡牌交流群" in out
    assert "卡牌交流群" in seen[0]["messages"][0]["content"]




def test_executor_knows_which_group_she_is_talking_in(awake_at):
    """她没写群名时：正在哪个群里聊着（刚看过、刚说过话），手脚层就知道是那个群；不在哪个群里聊，提示里写着只能反问。
    12-04 她说「在群里说：……」没写群名，手脚层挑了另一个群发出去了。"""
    rig = awake_at("10:00")
    rig.awake.boot()
    for ch, name in (("qq:1", "卡牌交流群"), ("qq:2", "测试群的纪念")):
        rig.awake.rec(ev.GROUP_IN, {"kind": "message", "channel": ch, "channel_name": name, "platform_id": "qq:5",
                                    "author_id": "qq:9", "author": "小明", "text": "在吗"})
    cards = _make_cards([])
    block = cards.blocks["群"]
    assert "没在哪个群里聊" in executor._block_prompt(cards, block, rig.awake)
    rig.awake.rec(ev.GROUP_READ, {"channel": "qq:2", "upto": 0, "n": 0})
    prompt = executor._block_prompt(cards, block, rig.awake)
    assert "她这会儿正在群「测试群的纪念」里聊着" in prompt and "没在哪个群里聊" not in prompt


def test_cards_dynamic_extras_reflects_newly_collected_sticker(awake_at):
    """附注支持动态读取：会话中新收的表情包立刻出现在手脚层提示和块说明书里，不等重启或开新会话。"""
    from dfy.tools import collection, refs

    rig = awake_at("10:00")
    rig.awake.boot()
    assert "加油加油" not in rig.awake.cards.extra("聊天")
    assert "加油加油" not in executor._block_prompt(rig.awake.cards, rig.awake.cards.blocks["聊天"], rig.awake)

    rig.awake.rec(ev.COLLECT, {"op": "add", "file": f"{9:064d}.png", "description": "站在台阶上", "seen": "",
                               "tags": [], "url": "", "title": "", "alt": "", "source": "他",
                               "storage": "身体", "sticker": "加油加油", "shared": True})
    assert "加油加油" in refs.stickers(rig.awake.state)
    assert "加油加油" in rig.awake.cards.extra("聊天")
    assert "加油加油" in rig.awake.cards.manual("聊天")
    assert "加油加油" in executor._block_prompt(rig.awake.cards, rig.awake.cards.blocks["聊天"], rig.awake)
    assert "加油加油" in rig.awake.cards.extra("群")
    # 收藏块提示应明确：收他私信图发图人写「他」，不填网名；并提示提取 share_why / why
    col_cards = Cards(Toolbox(collection.TOOLS))
    col_prompt = executor._block_prompt(col_cards, col_cards.blocks["收藏"], rig.awake)
    assert "share_why" in col_prompt and "不要填他的网名" in col_prompt


def test_chat_card_and_executor_expose_group_voice_sending(awake_at):
    """「聊天」名片写明工作室音频可当语音发到群里，手脚层「聊天」块同步附带精确群名列表但不替私信乱填 group。"""
    rig = awake_at("10:00")
    rig.awake.boot()
    rig.awake.rec(ev.GROUP_IN, {
        "kind": "message", "channel": "qq:100000001", "channel_name": "卡牌交流群",
        "platform_id": "qq:1", "author_id": "qq:9", "author": "小明", "text": "hi",
    })
    card = rig.awake.cards.card_text()
    assert "语音气泡" in card and "发给他或发到群里" in card
    chat_prompt = executor._block_prompt(rig.awake.cards, rig.awake.cards.blocks["聊天"], rig.awake)
    assert "卡牌交流群" in chat_prompt
    assert "发给他时不填 group" in chat_prompt
    assert "正在群" not in chat_prompt


def test_executor_injects_recent_group_messages_into_user_prompt_preserving_system_cache(awake_at):
    """手脚层进「群」块时，近期已看消息（带 #seq）放进 user prompt 而非 system prompt，保持系统提示缓存稳定且不暴露未看消息。"""
    rig = awake_at("10:00")
    rig.awake.boot()
    m1 = rig.awake.rec(ev.GROUP_IN, {
        "kind": "message", "channel": "qq:100000002", "channel_name": "测试群的纪念",
        "platform_id": "qq:1", "author_id": "qq:10", "author": "小黄", "text": "@NightOwl 加班和调休是什么",
    })
    m2 = rig.awake.rec(ev.GROUP_IN, {
        "kind": "message", "channel": "qq:100000002", "channel_name": "测试群的纪念",
        "platform_id": "qq:2", "author_id": "qq:20", "author": "NightOwl", "text": "这么智能小雨点",
    })
    rig.awake.rec(ev.GROUP_READ, {"channel": "qq:100000002", "upto": m2.seq, "n": 2})
    m_unseen = rig.awake.rec(ev.GROUP_IN, {
        "kind": "message", "channel": "qq:100000002", "channel_name": "测试群的纪念",
        "platform_id": "qq:3", "author_id": "qq:30", "author": "路人", "text": "这条还没看",
    })

    calls = []
    cards = _make_cards(calls)
    transport, seen = _ds_transport([
        {"tool": "say_in", "args": {"group": "测试群的纪念", "text": "$TEXT"}},
    ])
    ds = DeepSeek("k", rig.clock, rig.awake.rec.model_call, transport)
    executor.execute(ds, cards, rig.awake,
                     {"block": "群", "say": "在测试群里回 NightOwl", "text": "先查查看"}, night=False)
    sys_msg = seen[0]["messages"][0]["content"]
    usr_msg = seen[0]["messages"][1]["content"]
    assert f"#{m1.seq}" not in sys_msg and f"#{m2.seq}" not in sys_msg
    assert f"[#{m1.seq}]" in usr_msg and f"[#{m2.seq}]" in usr_msg
    assert "NightOwl：这么智能小雨点" in usr_msg
    assert f"#{m_unseen.seq}" not in usr_msg and "这条还没看" not in usr_msg


def test_executor_injects_recent_dm_messages_into_chat_user_prompt(awake_at):
    """手脚层进「聊天」块时，user prompt 带上近期已读私信（含 #seq 与软件名），不带未读私信。"""
    rig = awake_at("10:00")
    rig.awake.boot()
    d1 = rig.awake.rec(ev.MESSAGE_IN, {"text": "不过确实好用", "sender": "他", "platform_id": "1001", "app": "discord"})
    rig.awake.rec(ev.READ, {"seqs": [d1.seq], "by": "look_at_phone"})
    d2 = rig.awake.rec(ev.MESSAGE_IN, {"text": "未读私信", "sender": "他", "platform_id": "1002", "app": "discord"})

    calls = []
    cards = _make_cards(calls)
    transport, seen = _ds_transport([{"tool": "message_him", "args": {"text": "确实", "reply": f"#{d1.seq}"}}])
    ds = DeepSeek("k", rig.clock, rig.awake.rec.model_call, transport)
    executor.execute(ds, cards, rig.awake, {"block": "聊天", "say": "回他刚才说好用那句：确实"}, night=False)
    usr_msg = seen[0]["messages"][1]["content"]
    assert f"[#{d1.seq}]" in usr_msg and "不过确实好用" in usr_msg
    assert f"#{d2.seq}" not in usr_msg and "未读私信" not in usr_msg


def test_executor_repairs_hallucinated_seq_and_bare_speaker_name(awake_at):
    """手脚层编造不存在的 #seq 或把发言人名直接塞进 reply 时，执行层在落工具前拦截并触发静默自纠。"""
    rig = awake_at("10:00")
    rig.awake.boot()
    m1 = rig.awake.rec(ev.GROUP_IN, {
        "kind": "message", "channel": "qq:100000002", "channel_name": "测试群的纪念",
        "platform_id": "qq:1", "author_id": "qq:20", "author": "NightOwl", "text": "这么智能小雨点",
    })
    rig.awake.rec(ev.GROUP_READ, {"channel": "qq:100000002", "upto": m1.seq, "n": 1})

    calls = []
    tb = Toolbox([
        Tool("say_in", "我能在群里说话",
             {"type": "object",
              "properties": {"group": {"type": "string"}, "text": {"type": "string"}, "reply": {"type": "string"}},
              "required": ["group", "text"]},
             "群里说话", run=lambda h, a: (calls.append(a) or "ok")),
    ])
    cards = Cards(tb)
    transport, seen = _ds_transport([
        {"tool": "say_in", "args": {"group": "测试群的纪念", "text": "$TEXT", "reply": "#999999"}},
        {"tool": "say_in", "args": {"group": "测试群的纪念", "text": "$TEXT", "reply": f"#{m1.seq}"}},
        {"tool": "say_in", "args": {"group": "测试群的纪念", "text": "$TEXT", "reply": "NightOwl"}},
        {"tool": "say_in", "args": {"group": "测试群的纪念", "text": "$TEXT", "reply": f"#{m1.seq}"}},
    ])
    ds = DeepSeek("k", rig.clock, rig.awake.rec.model_call, transport)

    name1, _ = executor.execute(ds, cards, rig.awake,
                                {"block": "群", "say": "在测试群回 NightOwl", "text": "先查查看"}, night=False)
    name2, _ = executor.execute(ds, cards, rig.awake,
                                {"block": "群", "say": "在测试群回 NightOwl", "text": "再来一句"}, night=False)
    assert name1 == "say_in" and name2 == "say_in"
    assert [c["reply"] for c in calls] == [f"#{m1.seq}", f"#{m1.seq}"]
    assert len(seen) == 4


def test_executor_group_reply_end_to_end_uses_seq_and_hides_seq_from_brain(awake_at):
    """端到端走真实 say_in 工具：手脚层选 #seq 精准引用 NightOwl，不误引旧 @NightOwl，且回执对主大脑不泄露 #seq。"""
    from dfy.tools import groups as grouptools

    sent = []
    rig = awake_at("10:00", sender=lambda text, image=None, to=None, **more: sent.append((text, to, more)))
    rig.awake.boot()
    rig.awake.rec(ev.GROUP_IN, {
        "kind": "message", "channel": "qq:100000002", "channel_name": "测试群的纪念",
        "platform_id": "qq:101", "author_id": "qq:10", "author": "小黄", "text": "@NightOwl 加班和调休是什么",
    })
    wc = rig.awake.rec(ev.GROUP_IN, {
        "kind": "message", "channel": "qq:100000002", "channel_name": "测试群的纪念",
        "platform_id": "qq:102", "author_id": "qq:20", "author": "NightOwl", "text": "这么智能小雨点",
    })
    rig.awake.rec(ev.GROUP_READ, {"channel": "qq:100000002", "upto": wc.seq, "n": 2})

    cards = Cards(Toolbox([grouptools.SAY_IN]))
    transport, _ = _ds_transport([
        {"tool": "say_in", "args": {"group": "测试群的纪念", "text": "$TEXT", "reply": f"#{wc.seq}"}},
    ])
    ds = DeepSeek("k", rig.clock, rig.awake.rec.model_call, transport)
    name, out = executor.execute(ds, cards, rig.awake,
                                 {"block": "群", "say": "在「测试群的纪念」里回 NightOwl", "text": "智能啥，先查查看"},
                                 night=False)
    assert name == "say_in"
    assert "NightOwl" in out and "这么智能小雨点" in out
    assert f"#{wc.seq}" not in out
    rig.awake.outbox.typing = None
    rig.awake.run_until(local(DAY, "10:05"))
    assert sent == [("智能啥，先查查看", "qq:100000002", {"reply": "qq:102"})]


def test_executor_blocks_unsolicited_dm_reply_and_omits_seq_magnet_on_plain_chat(awake_at):
    """复现 12-09 20:44 & 20:47 事故：私信里她只说「跟他说：…」，既不应往 user prompt 塞 #seq 列表诱发强迫引用，
    哪怕手脚层强行填了 reply 也必须被前置守卫拦下自纠去掉；明确要求「回他刚才说 XX 那句」才开放引用。"""
    rig = awake_at("10:00")
    rig.awake.boot()
    d1 = rig.awake.rec(ev.MESSAGE_IN, {"text": "今天事情太多，把这个忘了", "sender": "他", "platform_id": "1001", "app": "discord"})
    rig.awake.rec(ev.READ, {"seqs": [d1.seq], "by": "look_at_phone"})

    calls = []
    cards = _make_cards(calls)
    transport, seen = _ds_transport([
        {"tool": "message_him", "args": {"text": "$TEXT", "reply": f"#{d1.seq}"}},  # 顺着聊却擅自挂引用 -> 应拦截
        {"tool": "message_him", "args": {"text": "$TEXT"}},  # 自纠去掉 reply -> 成功
    ])
    ds = DeepSeek("k", rig.clock, rig.awake.rec.model_call, transport)
    name, _ = executor.execute(ds, cards, rig.awake, {
        "block": "聊天",
        "say": "跟他说：没事，我又不会跑。忙完了没",
        "text": "没事，我又不会跑。忙完了没",
    }, night=False)
    assert name == "message_him"
    assert calls == [("message_him", {"text": "没事，我又不会跑。忙完了没"})]
    assert f"[#{d1.seq}]" not in seen[0]["messages"][1]["content"]  # 不塞诱发列表
    assert len(seen) == 2 and "reply" in seen[1]["messages"][-1]["content"]


