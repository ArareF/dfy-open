"""QQ 空间：看动态、说说和评论，把公开的字和图送出去。对应「QQ」。"""
import json

from .. import config
from ..hands import Outcome, Tool
from ..received import local


def line(name, at, text):
    return f"{name}，{local(at):%m月%d日 %H:%M}：{text}"


class Qzone:
    def __init__(self, qq):
        self.qq, self.chat = qq, qq.chat

    def register(self, hands):
        user = {"user": "谁的 QQ 号，不写就是我自己"}
        post = user | {"post": "说说编号"}
        page = {"offset": {"type": "integer", "description": "从第几条开始，第一页是 0"}}
        picture = {"source": "要带的图在哪一条，或者哪件作品，不带图就不写"}
        for tool in (
            Tool("qq_space", "看好友的空间动态。", {"cursor": "下一页的游标，不写就从头看"}, self.feeds, awaited=True),
            Tool("qq_posts", "看一个人的说说。", user | page, self.posts, awaited=True),
            Tool("qq_post", "点开一条说说，看评论。", post | page, self.detail, ("post",), awaited=True),
            Tool("qq_publish", "发一条说说，可以带图。", {"text": "说说的原话"} | picture,
                 self.publish, ("text",), slow=True, sends=True, lane="qzone"),
            Tool("qq_comment", "评论说说，或者回复一条评论。", post | picture | {
                "text": "评论的原话", "comment": "父评论编号，直接评论说说就不写，0 也有效",
                "comment_user": "父评论作者 QQ 号", "reply_user": "回复里要找的那个人的 QQ 号",
                "reply_name": "那个人的名字"}, self.comment, ("post", "text"), slow=True, sends=True, lane="qzone"),
            Tool("qq_like", "点赞或取消说说的赞。", post | {"on": {"type": "boolean"},
                "at": {"type": "integer", "description": "说说的发表时间"}}, self.like,
                 ("post", "on", "at"), slow=True, sends=True, lane="qzone"),
            Tool("qq_delete_post", "删掉自己发的一条说说。", {"post": "说说编号"}, self.delete,
                 ("post",), slow=True, sends=True, lane="qzone"),
        ):
            hands.register(tool)

    def target(self, args):
        return {"target_uin": int(args.get("user", self.qq.self_id))}

    async def images(self, urls):
        return tuple([self.chat.media.pictures.add(await self.qq.download(url))
                      for url in urls[:config.PICTURES_AT_ONCE]])

    async def feeds(self, call, args):
        params = {"count": config.CHAT_QQ_SPACE_PAGE}
        if "cursor" in args:
            params["cursor"] = args["cursor"]
        got = await self.qq.call("get_qzone_feeds", params)
        lines, urls, notes = [], [], []
        for feed in got["feeds"]:
            lines.append(line(feed["nickname"], feed["time"], feed["content"] if feed["content"] is not None else "（这条动态的正文没读出来）"))
            urls.extend(feed["images"] or [])
            if feed["tid"] is not None:
                notes.append({"post": feed["tid"], "user": feed["uin"], "at": feed["time"], "name": feed["nickname"]})
        note = {"posts": notes, "cursor": got["next_cursor"] if got["has_more"] else None}
        return Outcome("\n".join(lines) or "没有新的动态。", images=await self.images(urls),
                       note=json.dumps(note, ensure_ascii=False), outside=True)

    async def posts(self, call, args):
        target, offset = self.target(args), args.get("offset", 0)
        got = await self.qq.call("get_qzone_msg_list", target | {"pos": offset, "num": config.CHAT_QQ_SPACE_PAGE})
        who = (await self.qq.call("get_stranger_info", {"user_id": target["target_uin"]}))["nickname"]
        posts = got["msglist"]
        note = {"posts": [{"post": p["tid"], "user": target["target_uin"], "at": p["time"]} for p in posts]}
        if posts and offset + len(posts) < got["total"]:
            note["offset"] = offset + len(posts)
        return Outcome("\n".join(line(who, p["time"], p["content"]) for p in posts) or "没有说说。",
                       images=await self.images([url for p in posts for url in p["images"]]),
                       note=json.dumps(note, ensure_ascii=False), outside=True)

    async def detail(self, call, args):
        target, offset = self.target(args), args.get("offset", 0)
        got = await self.qq.call("get_qzone_msg_detail", target | {
            "tid": args["post"], "pos": offset, "num": config.CHAT_QQ_SPACE_PAGE})
        who = (await self.qq.call("get_stranger_info", {"user_id": target["target_uin"]}))["nickname"]
        lines, comments = [f"{who}：{got['content']}"], []
        for comment in got["comments"]:
            lines.append(line(comment["name"], comment["time"], comment["content"]))
            comments.append({"comment": comment["comment_id"], "comment_user": comment["uin"], "name": comment["name"]})
            for reply in comment["replies"]:
                lines.append(line(reply["name"], reply["time"], reply["content"]))
                comments.append({"comment": reply["parent_comment_id"], "comment_user": reply["parent_comment_uin"],
                                 "reply_user": reply["uin"], "reply_name": reply["name"]})
        note = {"post": got["tid"], "user": target["target_uin"], "comments": comments}
        if got["comments"] and offset + len(got["comments"]) < got["comment_num"]:
            note["offset"] = offset + len(got["comments"])
        return Outcome("\n".join(lines), note=json.dumps(note, ensure_ascii=False), outside=True)

    async def write(self, call, args, action, params, done):
        result = {}
        async def send():
            if args.get("source"):
                file, data = self.qq.picture(call, args)
                await self.qq.shown(file)
                params["images"] = [data]
            result.update(await self.qq.call(action, params | {"content": args["text"]}))
        got = await self.chat.attempt(self.chat.public("", args["text"], send), done=done)
        return Outcome(got.text, got.state, note=json.dumps(result, ensure_ascii=False) if result else "")

    async def publish(self, call, args):
        return await self.write(call, args, "send_qzone_msg", {}, "说说发了。")

    async def comment(self, call, args):
        params = self.target(args) | {"tid": args["post"]}
        if "comment" in args:
            if args.get("source"):
                return Outcome("回复评论不能带图。", "failed")
            params.update(comment_id=args["comment"], comment_uin=int(args["comment_user"]))
        if "reply_user" in args:
            params.update(reply_uin=int(args["reply_user"]), reply_name=args["reply_name"])
        return await self.write(call, args, "comment_qzone", params, "评论发了。")

    async def like(self, call, args):
        return await self.chat.attempt(self.chat.public("", "点赞" if args["on"] else "取消赞", lambda: self.qq.call(
            "like_qzone" if args["on"] else "unlike_qzone", self.target(args) | {"tid": args["post"], "abstime": args["at"]})),
            done="点了赞。" if args["on"] else "取消赞了。")

    async def delete(self, call, args):
        return await self.chat.attempt(self.qq.call("delete_qzone_msg", {"tid": args["post"]}), done="说说删了。")
