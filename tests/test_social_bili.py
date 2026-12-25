"""B 站收件和评论串只连内存里的假接口。"""

from urllib.parse import parse_qs

import httpx
import pytest

from plugins.bili import api
from plugins.common import ToolError, Unsure
from plugins.social import bili

VIDEO = "https://www.bilibili.com/zh-Hans/video/BV17x411w7KC"
POST = "https://www.bilibili.com/opus/456"


def _row(rid, root=0, *, dynamic=False, liked=0):
    return {"type": 11 if dynamic else 1, "oid": 789 if dynamic else 123, "mid": 21,
            "rpid": rid, "root": root, "rcount": 12 if not root else 0, "action": liked,
            "content": {"message": f"这句话 {rid}"}, "member": {"uname": "小白"}}


class _Station:
    account = 71
    locked = False
    deleted = False
    liked = 0
    timeout = False
    failed = ""
    edited = False

    def __init__(self):
        self.writes, self.feeds = [], []

    def __call__(self, request):
        path, q = request.url.path, request.url.params
        assert request.url.host == "api.bilibili.com"
        assert "SESSDATA=fake" in request.headers["Cookie"]
        if request.method == "POST":
            form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
            self.writes.append((path, form))
            if self.timeout:
                raise httpx.ReadTimeout("没有回音", request=request)
            data = {"rpid": 88} if path == "/x/v2/reply/add" else None
        elif path == "/x/web-interface/nav":
            data = {"isLogin": True, "mid": self.account,
                    "wbi_img": {"img_url": "a" * 32 + ".png", "sub_url": "b" * 32 + ".png"}}
        elif path.startswith("/x/msgfeed/"):
            feed = path.rsplit("/", 1)[1]
            self.feeds.append((feed, dict(q)))
            if self.failed == feed:
                return httpx.Response(200, json={"code": -412})
            at = feed == "at"
            item = ({"uri": POST + "#reply12", "source_content": "提到我了"} if at else
                    {"uri": VIDEO + "#reply12", "source_content": "问我好", "source_id": 12, "root_id": 10})
            data = {"items": [{"id": 17, "user": {"nickname": "小白"}, "item": item,
                               feed + "_time": 45 if at else 46}],
                    "cursor": {"id": 17, "time": 42, "is_end": "id" in q}}
        elif path == "/x/web-interface/view":
            assert q["bvid"] == VIDEO.split("/")[-1]
            data = {"bvid": q["bvid"], "aid": 123, "title": "云朵", "desc": "雨后的云", "owner": {"name": "小蓝"}}
        elif path == "/x/polymer/web-dynamic/v1/detail":
            assert q["id"] == "456"
            data = {"item": {"id_str": "456", "basic": {"comment_type": 11, "comment_id_str": "789"},
                             "modules": {"module_author": {"name": "小蓝"}, "module_dynamic": {"desc": {"text": "有彩虹"}}}}}
        else:
            dynamic = q["type"] == "11"
            assert q["oid"] == ("789" if dynamic else "123")
            root = _row(10, dynamic=dynamic)
            reply = _row(12, 10, dynamic=dynamic, liked=self.liked)
            if self.edited:
                reply["content"]["message"] = "我刚刚改了原话"
            if path == "/x/v2/reply/wbi/main":
                assert "w_rid" in q and q["seek_rpid"] in ("10", "12")
                data = {"replies": [root | {"replies": [] if self.deleted else [reply]}]}
            else:
                page = int(q["pn"])
                assert q["ps"] == "10"
                data = {"page": {"num": page, "size": 10, "count": 12},
                        "control": {"input_disable": self.locked}}
                if path == "/x/v2/reply/reply":
                    assert q["root"] == "10"
                    data["root"] = root
                    data["replies"] = [] if self.deleted else [reply] if page == 1 else [_row(19, 10)]
                else:
                    assert path == "/x/v2/reply"
                    data["replies"] = [root]
        return httpx.Response(200, json={"code": 0, "data": data})


@pytest.fixture
def station(tmp_path, monkeypatch):
    cookies = tmp_path / "fake.json"
    api.save_cookies({"SESSDATA": "fake", "bili_jct": "csrf", "buvid3": "fake"}, cookies)
    service = _Station()
    session = bili._Session
    monkeypatch.setattr(bili, "_Session", lambda: session(httpx.MockTransport(service), cookie_file=cookies))
    return service


def test_reading_both_feeds_and_pages_never_writes(station):
    reply, at = bili.poll()
    assert reply["kind"] == "回复" and at["kind"] == "提及" and reply["id"] != at["id"]
    assert all(x["account"] == "71" for x in (reply, at))
    assert [(feed, q[feed + "_time"]) for feed, q in station.feeds if "id" in q] == [("reply", "42"), ("at", "42")]
    first, second = bili.thread(reply), bili.thread(reply, 2)
    assert first["more"] and not second["more"]
    assert "雨后的云" in first["text"] and "这句话 19" in second["text"]
    assert [t["rpid"] for t in second["targets"]] == [10, 12, 19]
    listing = bili.thread(bili.from_url(VIDEO))
    assert bili.thread(bili.from_url(listing["targets"][0]["url"]))["targets"][1]["rpid"] == 12
    assert "有彩虹" in bili.thread(at)["text"]
    assert not station.writes


@pytest.mark.parametrize("failed,received", [("reply", "提及"), ("at", "回复")])
def test_one_broken_feed_preserves_the_other(station, failed, received):
    station.failed = failed
    with pytest.raises(bili.PartialPoll, match="没收全") as exc:
        bili.poll()
    assert [n["kind"] for n in exc.value.items] == [received]
    assert not station.writes


def test_missing_link_or_vanished_reply_keeps_full_notice_without_targets(station):
    body = "收到一条很长的消息" * 100
    item = bili._notice({"id": 1, "user": {"nickname": "小白"}, "at_time": 45,
                         "item": {"source_content": body, "uri": ""}}, "at", "71")
    assert item["url"] == "https://message.bilibili.com/"
    assert body not in item["title"]
    station.deleted = True
    for notice in (item, item | {"url": VIDEO + "#reply12", "focus": 12, "root": 10}):
        view = bili.thread(notice)
        assert view["unavailable"] and body in view["text"] and not view["targets"]
    assert not station.writes


def test_reply_uses_exact_parent_and_dynamic_comment_area(station):
    target = bili.thread(bili.poll()[1])["targets"][1]
    result = bili.act(target, "回复", "看到了！")
    assert result["url"] == POST + "#reply88"
    assert station.writes == [("/x/v2/reply/add", {"type": "11", "oid": "789", "root": "10", "parent": "12",
                                                   "message": "看到了！", "plat": "1", "csrf": "csrf"})]


def test_comment_likes_do_not_toggle_the_video_or_repeat(station):
    target = bili.thread(bili.poll()[0])["targets"][1]
    bili.act(target, "点赞")
    station.liked = 1
    bili.act(target, "点赞")
    bili.act(target, "取消赞")
    assert station.writes == [("/x/v2/reply/action", {"type": "1", "oid": "123", "rpid": "12",
                                                      "action": action, "csrf": "csrf"}) for action in ("1", "0")]


def test_changed_account_deleted_comment_and_locked_thread_never_write(station):
    item = bili.poll()[0]
    target = bili.thread(item)["targets"][1]
    station.account = 82
    with pytest.raises(ToolError, match="换了账号"):
        bili.act(target, "回复", "你好")
    station.account, station.locked = 71, True
    with pytest.raises(ToolError, match="不能回复"):
        bili.act(target, "回复", "你好")
    station.locked, station.edited = False, True
    with pytest.raises(ToolError, match="变了"):
        bili.act(target, "回复", "你好")
    station.deleted = True
    with pytest.raises(ToolError, match="看不到"):
        bili.act(target, "点赞")
    assert not station.writes


def test_no_retry_after_an_uncertain_reply(station):
    station.timeout = True
    with pytest.raises(Unsure):
        bili.act(bili.thread(bili.poll()[0])["targets"][0], "回复", "你好")
    assert len(station.writes) == 1
