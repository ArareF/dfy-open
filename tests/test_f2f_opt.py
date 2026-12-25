"""面对面响应降速与排队积压治理（方案 A）测试。

覆盖：
1. 面对面队列合批（多条 said + scene 合进同一轮，仅带最新图，且 scene 仍回 saw）
2. 面对面当面说话优先于后台私信震动
3. 连续轮次同图去重（SHA-256 文件名一致时不重复塞进上下文）
4. 非面对面保持原有逐条节奏
5. 思考结束后即时检查收件箱并触发 gate.stale（防过期重答），且回放零分叉
6. 历史图片分批卸载（ev.FORGET images_before）保缓存、降字节，且回放零分叉
"""

from datetime import timedelta

import pytest

from dfy import config, devices
from dfy import events as ev
from dfy.devices import Signal
from dfy.replay import replay

from .test_camera import give
from .test_eyes import BOTH, SEE, ref, replays, scene
from .test_pet import HERE, PC, QUIET, Body, _close_logs, at  # noqa: F401


def said_back(when, bid="1", device=PC):
    return Signal(when, devices.SAID, device, True, "spoken", {"id": bid})


def face_msg(when, text, *, seen=None, heard=True, device=PC):
    extra = {"heard": heard} | ({"seen": seen} if seen else {})
    return (when, text, device, extra)


def _img_files(stim_event):
    return [x["file"] for x in stim_event.payload.get("images", ())]


# ---- 任务 1：面对面队列合批 + 过期画面收敛 + 同图去重 ----

def test_phone_hear_keeps_only_latest_seen_image_in_burst():
    """同一拍到达的多条当面消息（如 TTS 阻塞期间积压）：文字全部合并保留，附图只留最新一张。"""
    t = at("10:00")
    b = Body(
        [BOTH, ("先说一句", []), QUIET, QUIET],
        HERE + [give("09:59", "screen", True, "connect"), said_back(t + timedelta(seconds=8), "1")],
        messages=[
            face_msg(t + timedelta(seconds=2), "第一句", seen=ref("u1.jpg")),
            face_msg(t + timedelta(seconds=2), "第二句", seen=ref("u2.jpg")),
            face_msg(t + timedelta(seconds=2), "第三句", seen=ref("u3.jpg")),
        ],
        echo=False,
    ).run("10:05")
    stims = [e for e in b.events(ev.STIMULUS) if "第一句" in e.payload["text"]]
    assert len(stims) == 1
    txt = stims[0].payload["text"]
    assert "第一句" in txt and "第二句" in txt and "第三句" in txt
    assert _img_files(stims[0]) == ["u3.jpg"]
    replays(b)


def test_f2f_batches_queued_scene_and_multiple_said_into_one_turn_with_latest_image():
    """说话期间积压了 scene + 多条不同时间到达的 said：一轮合并交给她，只带最新图，且照常回 saw。"""
    t = at("10:00")
    b = Body(
        [BOTH, ("我先说一句", []), QUIET, QUIET],
        HERE + [
            give("09:59", "screen", True, "connect"),
            scene("10:00", seconds=1, id="scene-1", main=ref("s1.jpg"), board=ref("b1.jpg"),
                  notes=[{"ago": 5, "text": "画面切到结算"}]),
            said_back(t + timedelta(seconds=8), "1"),
        ],
        messages=[
            face_msg(t + timedelta(seconds=3), "等一下，这选哪个？", seen=ref("u1.jpg")),
            face_msg(t + timedelta(seconds=6), "左边还是右边？", seen=ref("u2.jpg")),
        ],
        echo=False,
    ).run("10:05")
    # 说话放完后，scene + 两条 said 必须在同一条 STIMULUS 里合并给出，而不是拆成 3 轮逐条回
    merged = [e for e in b.events(ev.STIMULUS) if "左边还是右边？" in e.payload["text"]]
    assert len(merged) == 1
    txt = merged[0].payload["text"]
    assert "画面切到结算" in txt
    assert "等一下，这选哪个？" in txt
    assert "左边还是右边？" in txt
    assert _img_files(merged[0]) == ["u2.jpg"]
    assert b.pet.saws == [(PC, "scene-1")]  # 合并进来的 scene 照常回 saw，不卡客户端
    replays(b)


def test_f2f_said_prioritizes_over_background_buzz():
    """面对面说话期间同时来了后台私信震动和他的当面说话：先合并处理当面说话，后台私信留到下一轮。"""
    t = at("10:00")
    b = Body(
        [BOTH, ("先说一句", []), QUIET, QUIET, QUIET],
        HERE + [
            give("09:59", "screen", True, "connect"),
            said_back(t + timedelta(seconds=8), "1"),
        ],
        messages=[
            (t + timedelta(seconds=2), "后台发一条私信"),
            face_msg(t + timedelta(seconds=5), "当面问你一句", seen=ref("u1.jpg")),
        ],
        echo=False,
    ).run("10:05")
    stims = b.events(ev.STIMULUS)
    idx_said = next(i for i, e in enumerate(stims) if "当面问你一句" in e.payload["text"])
    idx_dm = next(i for i, e in enumerate(stims) if "后台发一条私信" in e.payload["text"])
    assert idx_said < idx_dm
    replays(b)


def test_f2f_dedups_identical_image_across_consecutive_turns():
    """连续两轮面对面刺激带了同一张图（file 相同）：第二轮不重复注入上下文，换新图时照常带。"""
    b = Body(
        [SEE, QUIET, QUIET, QUIET, QUIET],
        HERE + [
            give("09:59", "screen", True, "connect"),
            scene("10:01", main=ref("same.jpg")),
        ],
        messages=[
            face_msg(at("10:02"), "这张图怎么看？", seen=ref("same.jpg")),
            face_msg(at("10:03"), "切新画面了", seen=ref("new.jpg")),
        ],
    ).run("10:05")
    s1 = next(e for e in b.events(ev.STIMULUS) if "那边有了变化" in e.payload["text"])
    s2 = next(e for e in b.events(ev.STIMULUS) if "这张图怎么看？" in e.payload["text"])
    s3 = next(e for e in b.events(ev.STIMULUS) if "切新画面了" in e.payload["text"])
    assert _img_files(s1) == ["same.jpg"]
    assert _img_files(s2) == []
    assert _img_files(s3) == ["new.jpg"]
    replays(b)


def test_non_f2f_keeps_one_by_one_stimulus_behavior():
    """非面对面时保持原有逐条弹出，不把无关普通刺激合并到同一轮。"""
    from dfy.kernel.stimuli import Level

    b = Body([QUIET, QUIET, QUIET], []).run("10:01")
    assert not devices.face_to_face(b.core.state)
    b.core._q.add("[10:01:01] 第一件普通事", Level.PLAIN, "buzz")
    b.core._q.add("[10:01:02] 第二件普通事", Level.PLAIN, "said")
    b.core._think(b.core.clock.now())
    text = b.events(ev.STIMULUS)[-1].payload["text"]
    assert "第一件普通事" in text and "第二件普通事" not in text
    assert any(x.kind == "said" for x in b.core._q.ready())


# ---- 任务 2：修通 gate.stale（思考后即时检查收件箱并触发防过期重答）----

def test_post_turn_inbox_poll_triggers_gate_stale_and_merges_unsent_with_new_speech(monkeypatch):
    """她思考 5 秒期间他开口说了新话：思考完立即收件箱并判 reanswer，过期草稿不发，与新话同轮一起重答。"""
    from dfy import simworld

    orig_perceive = simworld._perceive
    monkeypatch.setattr(
        simworld, "_perceive",
        lambda name, state: (True, 0.9) if name == "reanswer" else orig_perceive(name, state),
    )

    t = at("10:01")
    b = Body(
        [BOTH, QUIET, ("那去右边吧", []), ("行，那就换左边", []), QUIET],
        HERE + [give("09:59", "screen", True, "connect")],
        messages=[
            face_msg(t, "去哪边？", seen=ref("u1.jpg")),
            # 在她思考「去哪边？」的 5 秒里（10:01:02）他又改口了
            face_msg(t + timedelta(seconds=2), "算了别去了，换左边", seen=ref("u2.jpg")),
        ],
    )
    orig_turn = b.core.ds.turn

    def slow_turn(*args, **kwargs):
        msgs = args[3] if len(args) > 3 else kwargs.get("messages", ())
        if any("去哪边？" in str(m.get("content", "")) for m in msgs[-1:]):
            b.clock.wait_until(b.clock.now() + timedelta(seconds=5), None)
        return orig_turn(*args, **kwargs)

    monkeypatch.setattr(b.core.ds, "turn", slow_turn)
    b.run("10:05")

    reans = [e for e in b.events(ev.SENSE) if e.payload.get("question") == "reanswer"]
    assert len(reans) == 1 and reans[0].payload["yes"] is True
    assert b.pet.bubbles == ["行，那就换左边"]  # 过期的「那去右边吧」没发出去
    # 未发出的草稿提示必须和他的新话在同一个 STIMULUS 里一起交给她，不拆成两轮
    retry_stim = next(e for e in b.events(ev.STIMULUS) if "算了别去了，换左边" in e.payload["text"])
    assert "刚才写好的这几句还没说出口" in retry_stim.payload["text"]
    assert "那去右边吧" in retry_stim.payload["text"]
    replays(b)


def test_post_turn_inbox_poll_still_sends_reply_when_not_stale(monkeypatch):
    """思考期间来了新话但 reanswer 判还接得上：原话照常发出，新话下一轮接着回，且回放零分叉。"""
    from dfy import simworld

    orig_perceive = simworld._perceive
    monkeypatch.setattr(
        simworld, "_perceive",
        lambda name, state: (False, 0.9) if name == "reanswer" else orig_perceive(name, state),
    )

    t = at("10:01")
    b = Body(
        [BOTH, QUIET, ("先答第一句", []), ("再答第二句", []), QUIET],
        HERE + [give("09:59", "screen", True, "connect")],
        messages=[
            face_msg(t, "第一句问题", seen=ref("u1.jpg")),
            face_msg(t + timedelta(seconds=2), "补充一句", seen=ref("u2.jpg")),
        ],
    )
    orig_turn = b.core.ds.turn

    def slow_turn(*args, **kwargs):
        msgs = args[3] if len(args) > 3 else kwargs.get("messages", ())
        if any("第一句问题" in str(m.get("content", "")) for m in msgs[-1:]):
            b.clock.wait_until(b.clock.now() + timedelta(seconds=5), None)
        return orig_turn(*args, **kwargs)

    monkeypatch.setattr(b.core.ds, "turn", slow_turn)
    b.run("10:05")

    reans = [e for e in b.events(ev.SENSE) if e.payload.get("question") == "reanswer"]
    assert len(reans) == 1 and reans[0].payload["yes"] is False
    assert b.pet.bubbles == ["先答第一句", "再答第二句"]
    replays(b)


# ---- 任务 3：历史图片分批卸载（保前缀缓存 + 降字节 + 回放零分叉）----

def test_session_forget_images_before_strips_old_images_and_keeps_recent():
    """ev.FORGET 带 images_before：卸掉该下标之前消息的图、保留原文字并附淡去说明，且不改旧视图。"""
    from dfy.events import Event
    from dfy.session import FORGOTTEN_IMAGE, apply_session

    t = at("10:00")
    v = apply_session(None, Event(1, t, None, ev.SESSION_START, True, {"system": "sys"}))
    v = apply_session(v, Event(2, t, None, ev.STIMULUS, True, {"text": "图一", "images": [{"file": "a.jpg", "type": "image/jpeg"}]}))
    v = apply_session(v, Event(3, t, None, ev.TURN, True, {"content": "", "reasoning": ""}))
    v = apply_session(v, Event(4, t, None, ev.STIMULUS, True, {"text": "图二", "images": [{"file": "b.jpg", "type": "image/jpeg"}]}))
    v = apply_session(v, Event(5, t, None, ev.TURN, True, {"content": "", "reasoning": ""}))
    v = apply_session(v, Event(6, t, None, ev.STIMULUS, True, {"text": "图三", "images": [{"file": "c.jpg", "type": "image/jpeg"}]}))

    before_forget = v
    v2 = apply_session(v, Event(7, t, None, ev.FORGET, True, {"images_before": 4, "why": "images"}))

    # 旧视图不可变
    assert before_forget.messages[0]["images"] == [{"file": "a.jpg", "type": "image/jpeg"}]
    assert before_forget.messages[2]["images"] == [{"file": "b.jpg", "type": "image/jpeg"}]
    # 新视图：下标 0、2 的图卸掉并保留原文字，下标 4 的新图不动
    assert "images" not in v2.messages[0] and v2.messages[0]["content"] == "图一" + FORGOTTEN_IMAGE
    assert "images" not in v2.messages[2] and v2.messages[2]["content"] == "图二" + FORGOTTEN_IMAGE
    assert v2.messages[4]["images"] == [{"file": "c.jpg", "type": "image/jpeg"}]


def test_batch_image_eviction_triggers_once_at_threshold_keeps_recent_and_replays(tmp_path, monkeypatch):
    """图片累计重量越过 CTX_IMAGE_TRIM_BYTES 后，一次性卸掉较早的图只留最近 CTX_IMAGE_KEEP_IMAGES 张，且回放零分叉。"""
    from PIL import Image

    peek = tmp_path / config.PEEK_IMAGES
    peek.mkdir(parents=True)
    # 造 5 张各不相同的真实小图（WebP data URL 每张约几百字节）
    names = []
    for k in range(5):
        name = f"{k:064x}.jpg"
        img = Image.new("RGB", (64, 64), (k * 40, 80, 200 - k * 30))
        img.save(peek / name, "JPEG")
        names.append(name)

    # 先量 1 张图转 WebP 后的 data URL 大致长度，把阈值定在约 2.5 张图的重量，保留最近 2 张
    from dfy import images as imgmod
    one_size = len(imgmod.light_url({"file": names[0], "type": "image/jpeg", "dir": config.PEEK_IMAGES}, peek))
    monkeypatch.setattr(config, "CTX_IMAGE_TRIM_BYTES", int(one_size * 2.5))
    monkeypatch.setattr(config, "CTX_IMAGE_KEEP_IMAGES", 2)

    sigs = HERE + [give("09:59", "screen", False, "connect")] + [
        scene("10:01", seconds=k * 10, main=ref(name)) for k, name in enumerate(names)
    ]
    b = Body([SEE] + [QUIET] * 8, sigs, images_dir=tmp_path).run("10:05")

    forgets = [e for e in b.events(ev.FORGET) if "images_before" in e.payload]
    # 5 张图依次进来，只在越过 2.5 张阈值那次分批卸一次（之后降回 2 张，再到第 5 张才 3 张可能再卸一次，绝非每轮都卸）
    assert 1 <= len(forgets) <= 2

    # 检查最后一轮发给模型的请求体里，实际带的 image_url 数量 <= 3（已卸载最旧的图，而不是全部 5 张全带）
    last_msgs = b.script.bodies[-1]["messages"]
    sent_pics = [
        p for m in last_msgs if isinstance(m.get("content"), list)
        for p in m["content"] if p.get("type") == "image_url"
    ]
    assert len(sent_pics) <= 3
    # 较早的图位置已经变成文字占位，原文字还在
    all_text = "\n".join(
        m["content"] if isinstance(m["content"], str)
        else "\n".join(p["text"] for p in m["content"] if p.get("type") == "text")
        for m in last_msgs
    )
    assert "这张图看过了，细节记不清了" in all_text
    # 回放零分叉
    r = replay(b.log, reason="测试分批清图回放", persona=lambda: "我是它。", clock=b.clock, images_dir=tmp_path)
    assert r.ok, r.divergence and (r.divergence.why, r.divergence.expected, r.divergence.got)


def test_batch_image_eviction_falls_back_to_oldest_half_when_few_huge_images(tmp_path, monkeypatch):
    """即便带图张数没超过 CTX_IMAGE_KEEP_IMAGES，只要字节过线也会卸掉较旧的一半，不死循环在阈值上。"""
    from PIL import Image
    from dfy import images as imgmod

    peek = tmp_path / config.PEEK_IMAGES
    peek.mkdir(parents=True)
    names = []
    for k in range(3):
        name = f"{k + 10:064x}.jpg"
        Image.new("RGB", (64, 64), (50 + k * 60, 120, 90)).save(peek / name, "JPEG")
        names.append(name)
    one_size = len(imgmod.light_url({"file": names[0], "type": "image/jpeg", "dir": config.PEEK_IMAGES}, peek))
    monkeypatch.setattr(config, "CTX_IMAGE_TRIM_BYTES", int(one_size * 1.5))
    monkeypatch.setattr(config, "CTX_IMAGE_KEEP_IMAGES", 16)  # 远大于实际 3 张

    sigs = HERE + [give("09:59", "screen", False, "connect")] + [
        scene("10:01", seconds=k * 10, main=ref(name)) for k, name in enumerate(names)
    ]
    b = Body([SEE] + [QUIET] * 6, sigs, images_dir=tmp_path).run("10:05")
    forgets = [e for e in b.events(ev.FORGET) if "images_before" in e.payload]
    assert len(forgets) >= 1
    r = replay(b.log, reason="测试少张大图分批清图回放", persona=lambda: "我是它。", clock=b.clock, images_dir=tmp_path)
    assert r.ok, r.divergence and (r.divergence.why, r.divergence.expected, r.divergence.got)


def test_batch_image_eviction_does_not_double_trim_on_transient_llm_error(tmp_path, monkeypatch):
    """分批卸完旧图后若本轮模型瞬断报错重试，不应因为旧 ctx_bytes 没清而在重试时二次误卸刚保留的图。"""
    from PIL import Image
    from dfy import images as imgmod
    from dfy.llm import LLMError

    peek = tmp_path / config.PEEK_IMAGES
    peek.mkdir(parents=True)
    names = []
    for k in range(3):
        name = f"{k + 20:064x}.jpg"
        Image.new("RGB", (64, 64), (20 + k * 70, 60, 180)).save(peek / name, "JPEG")
        names.append(name)
    one_size = len(imgmod.light_url({"file": names[0], "type": "image/jpeg", "dir": config.PEEK_IMAGES}, peek))
    monkeypatch.setattr(config, "CTX_IMAGE_TRIM_BYTES", int(one_size * 1.5))
    monkeypatch.setattr(config, "CTX_IMAGE_KEEP_IMAGES", 2)

    sigs = HERE + [give("09:59", "screen", False, "connect")] + [
        scene("10:01", seconds=k * 10, main=ref(name)) for k, name in enumerate(names)
    ]
    b = Body([SEE] + [QUIET] * 8, sigs, images_dir=tmp_path)
    orig_turn = b.core.ds.turn
    failed_once = False

    def flaky_turn(*args, **kwargs):
        nonlocal failed_once
        if not failed_once and any("images_before" in e.payload for e in b.events(ev.FORGET)):
            failed_once = True
            raise LLMError("transient timeout")
        return orig_turn(*args, **kwargs)

    monkeypatch.setattr(b.core.ds, "turn", flaky_turn)
    b.run("10:05")
    assert failed_once
    forgets = [e for e in b.events(ev.FORGET) if "images_before" in e.payload]
    assert len(forgets) == 1  # 重试时不二次触发 FORGET
