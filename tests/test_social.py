"""社交收件箱。三个站用同一个站内编号，收件和翻页都不能代她发言。"""

import json
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from plugins.common import ToolError, Unsure
from plugins.social import PartialPoll, WAIT_FILE, __main__ as cli
from plugins.social.inbox import Inbox
from studio.jobs import Jobs
from studio.workspace import Workspace


def _item(site, n="1"):
    return dict(id=n, url=f"https://x.com/abc/status/{n}", account="她", title=f"{site} 的原话", kind="回复")


def test_poll_is_local_durable_and_independent_per_account(tmp_path, monkeypatch, capsys):
    workspace = Workspace(tmp_path, worker_uid=None)
    jobs = Jobs(workspace)
    home = tmp_path / "工具"
    home.mkdir()
    say = tmp_path / "留言" / "收件.txt"
    monkeypatch.setenv("STUDIO_SAY", str(say))

    def partial():
        raise PartialPoll("提及没读完", [_item("B站")])

    def offline():
        raise ToolError("需要登录")

    sites = {"X": SimpleNamespace(poll=lambda: [_item("X"), _item("X")]),
             "B站": SimpleNamespace(poll=partial), "YouTube": SimpleNamespace(poll=offline)}
    monkeypatch.setattr(cli, "SITES", sites)

    def invoke(op, **kwargs):
        monkeypatch.setenv("ARGS_JSON", json.dumps(kwargs))
        cli.main(home, op)
        return json.loads(capsys.readouterr().out)["text"]

    cli.main(home, "poll")
    cli.main(home, "poll")
    got = jobs.messages()
    assert "原话" not in str(got) and len(got["messages"]) == 1
    assert "X 1 条" in got["waiting"] and "B站 1 条" in got["waiting"]
    assert "waiting" not in jobs.messages()
    (say.parent / WAIT_FILE).write_bytes(bytes([255]))
    say.write_text("别的程序还有留言。\n", encoding="utf-8")
    got = jobs.messages()
    assert "waiting" not in got and got["messages"][0]["text"] == "别的程序还有留言。"
    text = invoke("inbox")
    assert text.count("原话") == 2 and "提及没读完" in text and "需要登录" in text
    invoke("mark", notice=1, mark="略过")
    invoke("mark", notice=2, mark="略过")
    assert jobs.messages()["waiting"] == ""
    sites["X"].poll = lambda: [_item("X") | {"account": "另一个号"}]
    sites["B站"].poll = lambda: [_item("B站")]
    sites["YouTube"].poll = lambda: [_item("YouTube")]
    cli.main(home, "poll")
    assert "B站 的原话" not in invoke("inbox")
    assert invoke("inbox", all=True).count("原话") == 4
    invoke("mark", notice=2, mark="留待再看")
    assert invoke("inbox", before=3).count("原话") == 1


def test_open_and_read_cannot_send_and_uncertain_action_never_retries(tmp_path):
    sent = []

    def read(item, page):
        assert item["account"] == "她"
        if page == 3:
            raise ToolError("中断")
        return {"text": "长" * 2000 + "末句", "more": page == 1,
                "targets": [_item("X", str(page)) | {"label": f"评论{page}"}]}

    def send(target, action, text):
        sent.append((target["id"], action, text))
        raise Unsure("没有回执")

    x = SimpleNamespace(poll=lambda: [_item("X")], thread=read, act=send, from_url=lambda url: {"url": url})
    with closing(sqlite3.connect(":memory:")) as db:
        box = Inbox(db, tmp_path, {"X": x}, lambda: datetime.now(timezone.utc))
        box.refresh()
        with pytest.raises(ToolError, match="中断"):
            box.thread(notice=1, page=3)
        assert (tmp_path / WAIT_FILE).read_text(encoding="utf-8")
        first = box.thread(notice=1)["page"]
        assert first["parts"] == 2 and (tmp_path / WAIT_FILE).read_bytes() == b""
        box.refresh()
        assert "末句" in box.thread(part=2)["page"]["text"]
        old = first["links"][0]["n"]
        box.inbox(all=True)
        with pytest.raises(ToolError):
            box.act(old, "点赞")
        old = box.thread(notice=1)["page"]["links"][0]["n"]
        box.thread(target=old)
        new = box.thread(page=2)["page"]["links"][0]["n"]
        assert old != new and not sent
        with pytest.raises(ToolError):
            box.act(old, "点赞")
        with pytest.raises(ToolError):
            box.act(new, "回复", " ")
        args = {"target": new, "action": "回复", "text": "我想说的话"}
        assert cli.run(box, "act", args)["unsure"]
        assert "error" in cli.run(box, "act", args)
        assert sent == [("2", "回复", "我想说的话")]
