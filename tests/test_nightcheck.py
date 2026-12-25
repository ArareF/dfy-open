"""校对员：大睡醒来前那次整理，调 tidy 收尾时先请 Claude 看一遍；
有话就推给她、她改完再调 tidy 才起来，一次整理只看一次；没话、没看成照常起来；没接就照旧。给校对员看的材料、请求的样子、回放。"""

import time

from dfy import config, llm, nightcheck
from dfy import events as ev
from dfy.inbox import Arrival
from dfy.replay import replay
from dfy.simworld import local
from dfy.state import fold

from .conftest import DAY
from .test_night import first, night_rig

FINDING = {"kind": "和档案对不上", "where": "长期记忆 [1]", "what": "他说过周末也加班，你只写了晚上。",
           "evidence": "#12"}


def run(rig):
    """跑过一夜：23 点去睡，07:30 睡够了，起来之前整理一次（大睡那次）。返回 (事件, 整理开始的 act, 整理完的 session_end)。"""
    rig.awake.boot()
    rig.awake.run_until(local(DAY, "07:40", days=1))
    events = rig.events()
    start = first(events, ev.ACT, lambda e: e.payload == {"act": "tidy", "why": "big"})
    return events, start, first(events, ev.SESSION_END, after=start.seq)


def checker_requests(rig):
    return [r["body"] for r in rig.world.requests if r["url"] == config.ANTHROPIC_URL]


def test_findings_go_to_it_and_it_gets_up_after_the_second_tidy():
    rig = night_rig(arrivals=[Arrival(local(DAY, "23:00"), "今天也加班")], checker=[FINDING])
    events, start, end = run(rig)
    told = first(events, ev.STIMULUS, after=start.seq).payload["text"]
    assert "收尾时校对员会把这次的整理和日记看一遍" in told
    tidies = [e for e in events if e.kind == ev.TOOL_RESULT and e.payload["name"] == "tidy" and e.seq > start.seq]
    assert len(tidies) == 2
    [check] = rig.events(ev.NIGHT_CHECK)
    assert check.payload == {"findings": [FINDING]} and tidies[0].seq < check.seq < tidies[1].seq
    said = first(events, ev.STIMULUS, after=check.seq).payload["text"]
    assert "1. 和档案对不上（长期记忆 [1]）：他说过周末也加班，你只写了晚上。（依据：#12）" in said
    assert "这些只是校对员的看法，不是他说的" in said and "处理完再调一次 tidy 就起来" in said
    # 它听了改了一条，再调 tidy 才真起来；整理照常记下，查过的标记跟着清掉
    edit = [e for e in events if e.kind == ev.MEMORY and e.seq > check.seq]
    assert edit and edit[0].payload["ops"]["edit"][0]["text"] == rig.agent.night_memory_checked
    assert end.payload == {"why": "tidy", "tidy": "big"} and first(events, ev.MEMORY_TIDY, after=check.seq).seq < end.seq
    assert len(checker_requests(rig)) == 1 and not rig.awake.state.night_checked
    assert fold(rig.log.all()) == rig.awake.state
    rig.log.close()


def test_what_the_checker_sees_and_how_it_is_asked():
    rig = night_rig(arrivals=[Arrival(local(DAY, "23:00"), "今天也加班")], checker=[])
    run(rig)
    [body] = checker_requests(rig)
    assert body["model"] == config.CLAUDE_MODEL and body["fallbacks"] == "default"
    assert body["output_config"]["effort"] == config.CLAUDE_EFFORT
    assert body["output_config"]["format"]["type"] == "json_schema"
    assert "只读、只指出来" in body["system"] and f"最多 {config.NIGHT_CHECK_MAX_FINDINGS} 条" in body["system"]
    seen = body["messages"][0]["content"]
    assert "睡了一大觉" in seen and "今天也加班" in seen  # 这次回看的材料原样
    assert f"长期记忆 加 [1]：{rig.agent.night_memory}" in seen  # 这几层的改动
    assert f"## 长期记忆\n\n[1] {rig.agent.night_memory}" in seen  # 整理后的各层带编号
    assert f"# 今晚的日记（10-24）\n\n{rig.agent.diary}" in seen  # 入睡那天的那篇
    assert "明天问问他还累不累" in seen  # 约定
    # 没话：一次 tidy 就起来，记一条空的 night_check
    [check] = rig.events(ev.NIGHT_CHECK)
    assert check.payload == {"findings": []}
    assert rig.events(ev.SESSION_END)[-1].payload == {"why": "tidy", "tidy": "big"}
    call = [e for e in rig.events(ev.MODEL_CALL) if e.payload["provider"] == "anthropic"]
    assert call[0].payload["cost"] == (30000 * 4 + 2000 * 20) / 1e6
    rig.log.close()


def test_a_failed_check_does_not_keep_her_from_getting_up():
    rig = night_rig(checker=[FINDING])
    rig.world.check_status = 529
    events, start, end = run(rig)
    [check] = rig.events(ev.NIGHT_CHECK)
    assert "HTTP 529" in check.payload["error"] and "findings" not in check.payload
    assert end.payload == {"why": "tidy", "tidy": "big"}
    assert not any("校对员的看法" in e.payload["text"] for e in rig.events(ev.STIMULUS))
    rig.log.close()


def test_without_a_key_tidy_gets_her_up_as_before():
    rig = night_rig()
    events, start, end = run(rig)
    assert "校对员" not in first(events, ev.STIMULUS, after=start.seq).payload["text"]
    assert not rig.events(ev.NIGHT_CHECK) and not checker_requests(rig)
    assert end.payload == {"why": "tidy", "tidy": "big"}
    rig.log.close()


def test_a_night_with_the_checker_replays(tmp_path):
    rig = night_rig(arrivals=[Arrival(local(DAY, "23:00"), "今天也加班")], checker=[FINDING], db=tmp_path / "e.db")
    run(rig)
    r = replay(rig.log, reason="测试回放", persona=None, clock=rig.clock)
    assert r.ok, r.divergence and (r.divergence.why, r.divergence.expected, r.divergence.got)
    assert not r.prompt_changes and r.compared == r.total  # 校对员那次调用也按记录喂回去、对上了
    rig.log.close()


def test_waiting_for_the_checker_keeps_the_signal_fresh(monkeypatch):
    # 校对员思考挡高，一次要读几分钟：等的时候刷存活信号，时限不受"一次调用不刷信号"那条约束
    monkeypatch.setattr(config, "NIGHT_CHECK_BEAT_SECONDS", 0.01)
    beats = []
    with nightcheck._beating(lambda: beats.append(1)):
        time.sleep(0.1)
    after = len(beats)
    assert after >= 1
    time.sleep(0.05)
    assert len(beats) == after  # 看完就不再刷
    assert "night_check" not in config.LLM_DEADLINES
    assert llm._deadline("night_check") == llm._deadline("night_check_chat") == 600


def test_big_tidy_allows_bounded_checker_consultation(awake_at):
    """方案 A：大睡整理期间最多向校对员商量 NIGHT_CHECK_MAX_CHATS 轮，超限拦截，非大睡期间拒绝。"""
    from .test_rest import scripted

    rig = awake_at("20:00", checker=[])
    ask = ("use", {"block": "校对员", "do": "问", "on": "这条旧工具记录要不要删？"})
    scripted(rig, [
        ("", [ask]),  # 平时调校对员：被拒
        ("", [("sleep", {"minutes": 240})]),
        ("", [ask]),  # 大睡整理第 1 轮商量
        ("", [ask]),  # 大睡整理第 2 轮商量
        ("", [ask]),  # 第 3 轮：超限被拒
        ("", [("tidy", {})]),
    ])
    rig.awake.boot()
    rig.awake.run_until(local(DAY, "00:20", days=1))
    results = [e.payload["content"] for e in rig.events(ev.TOOL_RESULT) if e.payload["name"] == "use"]
    assert "只在大睡那次整理时才在" in results[0]
    assert "校对员回你：" in results[1] and "还能商量 1 轮" in results[1]
    assert "校对员回你：" in results[2] and "商量次数用完了" in results[2]
    assert "已经和校对员商量过 2 轮了" in results[3]
    chats = [e for e in rig.events(ev.NIGHT_CHECK) if "asked" in e.payload]
    assert len(chats) == 2 and all(e.payload.get("reply") for e in chats)
    assert rig.awake.state.night_chats == 0  # 整理完 memory_tidy 清零
    assert fold(rig.log.all()) == rig.awake.state
    rig.log.close()


def test_big_tidy_consumes_one_shot_note_file(awake_at, tmp_path):
    """一次性大睡整理附言（big_tidy_note.txt）：大睡整理开头带入并当场删除，不留永久阈值。"""
    from .test_rest import scripted

    db = tmp_path / "events.db"
    note = tmp_path / "big_tidy_note.txt"
    note.write_text("这次是满月关口的全面大整理。", encoding="utf-8")
    rig = awake_at("20:00", db=db)
    scripted(rig, [("", [("sleep", {"minutes": 240})]), ("", [("tidy", {})])])
    rig.awake.boot()
    rig.awake.run_until(local(DAY, "00:10", days=1))
    big = first(rig.events(), ev.ACT, lambda e: e.payload == {"act": "tidy", "why": "big"})
    told = first(rig.events(), ev.STIMULUS, after=big.seq).payload["text"]
    assert "这次是满月关口的全面大整理。" in told
    assert not note.exists()
    rig.log.close()
