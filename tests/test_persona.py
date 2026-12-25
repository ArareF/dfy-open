"""冷启动（第 11 节）：档案从种子和第一版自传开始；人格从事件表折叠出来。"""

import json

import httpx
import pytest

import dfy.__main__ as entry
from dfy import config, memdoc, prompting
from dfy import events as ev
from dfy.llm import DeepSeek
from dfy.persona import ColdStartError, Deep, cold_start, read_seeds
from dfy.recorder import Recorder
from dfy.replay import replay
from dfy.simworld import day_script, local
from dfy.state import fold

from .conftest import DAY

SEEDS = [("他的画像", "# 他的画像\n\n他在小城修钟表。"), ("他眼里的我", "# 他眼里的我\n\n他说做我是因为好奇。")]


def born(rig, seeds=SEEDS, transport=None):
    rec = Recorder(rig.log, rig.clock)
    ds = DeepSeek("test", rig.clock, rec.model_call, transport or rig.world.transport())
    return cold_start(rec, Deep(ds), seeds)


def deep_requests(rig):
    return [r["body"] for r in rig.world.requests if r["body"].get("model") == config.DEEP_MODEL
            and r["body"].get("reasoning_effort") == config.DEEP_REASONING_EFFORT]


def test_archive_starts_with_seeds_then_autobiography(awake_at):
    rig = awake_at(persona=None, client=False)  # 档案要从种子开始：不预先记客户端连着
    persona = born(rig)
    kinds = [e.kind for e in rig.events()]
    # 自传里没做完的事同时写成最初的长期记忆（"我想做的事"）
    assert kinds == [ev.SEED, ev.SEED, ev.MODEL_IO, ev.MODEL_CALL, ev.PERSONA, ev.MEMORY]
    longterm = rig.events(ev.MEMORY)[0].payload
    assert longterm == {"part": "longterm", "by": "cold_start", "text": "## 我想做的事\n\n- 弄明白自己喜欢什么"}
    seeds = rig.events(ev.SEED)
    assert [e.payload["source"] for e in seeds] == ["你", "你"]
    p = rig.events(ev.PERSONA)[0].payload
    assert p["version"] == 1 and p["why"] == "cold_start"
    assert p["sources"] == [e.seq for e in seeds]
    assert p["unfinished"] == ["弄明白自己喜欢什么"]
    # 我和他：种子原文，以"他告诉我"放进来
    assert p["relationship"].startswith("他告诉我")
    assert all(text in p["relationship"] for _, text in SEEDS)
    assert rig.events(ev.PERSONA)[0].inner  # 人格版本属于病历
    assert persona.version == 1
    # 写自传用深度档：高思考，读得到种子
    body = deep_requests(rig)[0]
    assert body["reasoning_effort"] == config.DEEP_REASONING_EFFORT
    assert "他在小城修钟表" in body["messages"][-1]["content"]


def test_unfinished_is_longterm_memory_not_a_wish(awake_at):
    """新档案：没做完的事只进长期记忆，不算愿望。
    旧档案的冷启动只写了自传，没做完的事照旧折成愿望（之后迁进长期记忆，dfy/layers.py）。"""
    rig = awake_at(persona=None)
    born(rig)
    events = rig.events()
    s = fold(events)
    assert s.old.wishes == () and "弄明白自己喜欢什么" in memdoc.plain(s.longterm)
    old = fold(e for e in events if e.kind != ev.MEMORY)
    assert [w.text for w in old.old.wishes] == ["弄明白自己喜欢什么"]


def test_cold_start_only_on_unstarted_archive(awake_at):
    rig = awake_at(persona=None)
    rig.awake.boot()
    with pytest.raises(ColdStartError):
        born(rig)
    rig2 = awake_at(persona=None)
    born(rig2)
    with pytest.raises(ColdStartError):
        born(rig2)


def test_failed_autobiography_resumes_with_same_seeds(awake_at):
    rig = awake_at(persona=None)
    down = httpx.MockTransport(lambda request: httpx.Response(503, json={"error": "busy"}))
    with pytest.raises(ColdStartError):
        born(rig, transport=down)
    assert len(rig.events(ev.SEED)) == 2 and not rig.events(ev.PERSONA)
    assert len(rig.events(ev.ERROR)) == config.DEEP_ATTEMPTS
    with pytest.raises(ColdStartError):
        born(rig, seeds=SEEDS[:1])  # 种子变了不能接着写
    born(rig)
    assert len(rig.events(ev.SEED)) == 2  # 种子不重复入档
    assert rig.events(ev.PERSONA)


def test_read_seeds_sorted(tmp_path):
    (tmp_path / "b.md").write_text("乙\n", encoding="utf-8")
    (tmp_path / "a.md").write_text("甲\n", encoding="utf-8")
    assert read_seeds(tmp_path) == [("a", "甲"), ("b", "乙")]
    with pytest.raises(ColdStartError):
        read_seeds(tmp_path / "没有")


class _Says:
    """深度档的替身：只回一段固定的 json，记下收到的提示词。"""

    def __init__(self, out: dict):
        self.out, self.tasks = out, []

    def chat(self, role, model, messages, **kw):
        self.tasks.append(messages[-1]["content"])
        return json.dumps(self.out, ensure_ascii=False)


def test_autobiography_has_no_fixed_limit():
    former = 2000  # 取消字数上限之前自传最多这么多字
    text = "啊" * (former + 1)
    ds = _Says({"autobiography": text, "unfinished": []})
    assert Deep(ds).autobiography([("种子", "他")]).text == text
    assert str(former) not in ds.tasks[0]


def test_persona_prefix_comes_from_archive(awake_at):
    rig = awake_at("12:00", persona=None)
    born(rig)
    rig.awake.boot()
    rig.awake.run_until(local(DAY, "12:05"))
    turn = next(r["body"] for r in rig.world.requests if "tools" in r["body"])
    system = turn["messages"][0]["content"]
    assert "第 1 版" in system and "我刚醒，还没有经历" in system and "他在小城修钟表" in system


def test_replay_uses_persona_from_archive(awake_at):
    rig = awake_at("06:50", persona=None, arrivals=day_script(DAY))
    born(rig)
    rig.awake.boot()
    rig.awake.run_until(local(DAY, "08:30", days=1))
    r = replay(rig.log, reason="测试回放", clock=rig.clock)
    assert r.ok, r.divergence and r.divergence.why
    assert not r.prompt_changes  # 人格和当时一模一样


def test_entry_refuses_unborn_archive(awake_at, monkeypatch):
    rig = awake_at(persona=None, client=False)  # 要看档案一条都没写：不预先记客户端连着

    class FakeIM:
        send = staticmethod(lambda text: None)
        typing = staticmethod(lambda on: None)
        react = staticmethod(lambda message_id, emoji: None)

        def start(self):
            raise AssertionError("还没冷启动就不该连 Discord")

    monkeypatch.setattr(entry, "discord_from_env", lambda inbox, clock, groups=None: FakeIM())
    monkeypatch.setattr(entry.alive, "beat", lambda now, path=None: None)  # 一进来就写存活信号：别写到真的数据目录
    monkeypatch.setattr(entry, "pet_from_env", lambda inbox, signals, clock: None)  # 不开真的通道
    built = {}
    monkeypatch.setattr(entry, "build_from_env", lambda clock, **kw: built.update(kw) or rig.awake)
    with pytest.raises(SystemExit, match="冷启动"):
        entry.main()
    assert built["reactor"]  # 接上了 Discord 的表情回应
    assert not rig.events()


def test_unborn_trial_archive_uses_placeholder(awake_at):
    """没冷启动的试跑库照样能跑：人格那段是占位句。"""
    rig = awake_at("12:00", persona=None)
    rig.awake.boot()
    rig.awake.run_until(local(DAY, "12:05"))
    turn = next(r["body"] for r in rig.world.requests if "tools" in r["body"])
    assert turn["messages"][0]["content"].startswith(prompting.NO_PERSONA)
