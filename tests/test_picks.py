"""各家推荐：工作室记下各家首页的新标题（plugins/picks），心跳时取新的写成两三句（dfy/organs/picks.py）。不出网。"""

import json

import httpx
import pytest

from dfy import config
from dfy import events as ev
from dfy.inbox import Arrival
from dfy.replay import replay
from dfy.simworld import local
from plugins.bili import api as bili
from plugins.common import ToolError
from plugins.picks import STATE, store
from studio import picks
from studio.workspace import Workspace

from .conftest import DAY
from .test_studio_messages import rig_with_studio

SAID = "B站关注的「示例频道」发了东京晨间散步。"


def video(k, by="示例频道"):
    return {"title": f"视频{k}", "by": by, "url": f"https://example.test/{k}"}


def keep(root, data):
    path = root / STATE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def poll(data, *videos, site="B站", kind="首页推荐"):
    return store.refresh(data, [(site, kind, lambda: list(videos))], (ToolError,))


def test_each_link_is_kept_once_and_one_broken_site_does_not_stop_the_rest():
    def broken():
        raise ToolError("没显示出来，可能没登录")

    first = poll({}, video(1), video(2))
    again = store.refresh(first, [("X", "首页", broken), ("B站", "首页推荐", lambda: [video(3), video(1)])], (ToolError,))
    assert [x["title"] for x in again["items"]] == ["视频2", "视频1", "视频3"] and again["n"] == 3
    assert again["errors"] == ["X·首页没取到：没显示出来，可能没登录。"]
    assert store.show(again).splitlines()[1] == "- 视频3（示例频道） https://example.test/3"  # 新的在前，带链接
    assert store.show(again, "X") == again["errors"][0]
    with pytest.raises(ToolError):
        store.show({})


def test_studio_hands_over_only_what_is_new_since_last_time(tmp_path):
    ws = Workspace(tmp_path / "w", worker_uid=None)
    assert picks.take(ws) == ""  # 还没记过
    data = poll({}, video(1))
    keep(ws.root, data)
    assert picks.take(ws) == "B站·首页推荐：\n- 视频1（示例频道）" and picks.take(ws) == ""
    data = poll(data, *(video(k) for k in range(2, 30)))
    keep(ws.root, data)
    assert picks.take(ws).count("\n- ") == store.FRESH_EACH  # 攒多了一处只给最上面几条
    (ws.root / STATE).write_text("写坏了", encoding="utf-8")
    assert picks.take(ws) == ""


def test_bili_following_keeps_videos_only(tmp_path):
    def station(request):
        if request.url.path == "/x/web-interface/nav":
            return httpx.Response(200, json={"code": 0, "data": {"isLogin": True, "mid": 7, "wbi_img": {
                "img_url": "a" * 32 + ".png", "sub_url": "b" * 32 + ".png"}}})
        assert request.url.path == "/x/polymer/web-dynamic/v1/feed/all"
        author = {"name": "示例频道", "pub_ts": "1797672120"}
        return httpx.Response(200, json={"code": 0, "data": {"items": [
            {"modules": {"module_author": author, "module_dynamic": {"major": {"archive": {"bvid": "BV1", "title": "散步"}}}}},
            {"modules": {"module_author": author, "module_dynamic": {"major": None}}}]}})

    cookies = tmp_path / "cookies.json"
    cookies.write_text(json.dumps({"SESSDATA": "fake", "buvid3": "b"}), encoding="utf-8")
    client = bili.Bili(transport=httpx.MockTransport(station), cookie_file=cookies)
    assert client.following() == [{"bvid": "BV1", "title": "散步", "up": "示例频道", "at": 1797672120}]


@pytest.fixture
def heart(awake_at, tmp_path):
    """工作室里记着一条新的，便宜的模型换成假的。交回（身体，问了模型什么，工作室的作品目录）。"""
    def make(arrivals=()):
        rig, ws, _ = rig_with_studio(awake_at, tmp_path, arrivals)
        rig.awake.run_until(local(DAY, "09:01"))
        keep(ws.root, poll({}, video(1)))
        asked, chat = [], rig.awake.ds.chat

        def said(role, model, messages, **kw):
            if role != "picks":
                return chat(role, model, messages, **kw)
            asked.append((messages[-1]["content"], kw["thinking"]))
            return SAID

        rig.awake.ds.chat = said
        return rig, asked, ws
    return make


def told(rig):
    return [e.payload["text"] for e in rig.events(ev.STIMULUS)]


def test_heartbeat_ends_with_what_is_new_and_says_it_once(heart):
    rig, asked, _ = heart()
    rig.awake.senses.hidden = lambda *a, **k: (False, True)
    rig.awake.run_until(local(DAY, "10:20"))
    with_picks = [t for t in told(rig) if SAID in t]
    assert len(told(rig)) >= 3 and len(with_picks) == 1 and with_picks[0].endswith("\n" + SAID)
    assert asked == [("B站·首页推荐：\n- 视频1（示例频道）", False)]


def test_titles_that_read_like_orders_are_dropped(heart):
    rig, asked, _ = heart()
    rig.awake.senses.hidden = lambda *a, **k: (True, True)
    rig.awake.run_until(local(DAY, "09:40"))
    assert asked and not any(SAID in t for t in told(rig))


def test_his_message_does_not_wait_for_picks(heart):
    rig, asked, _ = heart([Arrival(local(DAY, "09:10"), "在吗")])
    rig.awake.run_until(local(DAY, "09:12"))
    assert any("在吗" in t for t in told(rig)) and not asked


def test_picks_replay(awake_at, tmp_path):
    rig, ws, _ = rig_with_studio(awake_at, tmp_path)
    rig.awake.run_until(local(DAY, "09:01"))
    keep(ws.root, poll({}, video(1)))
    rig.awake.run_until(local(DAY, "09:40"))
    assert [e for e in rig.events(ev.PLUGIN_IO) if e.payload.get("tool") == config.STUDIO_PICKS]
    assert [e for e in rig.events(ev.MODEL_CALL) if e.payload["role"] == "picks"]
    report = replay(rig.log, reason="各家推荐", persona=lambda: "我是测试用的它。",
                    images_dir=tmp_path / "images", clock=rig.clock)
    assert report.ok, report.divergence
