"""B 站：视频、弹幕、动态和回复通知。"""
from datetime import datetime
import html
import re

from sandbox.tools.web import COOLDOWN, ZONE, Stopped, Web, item, main, result

BLOCKED = (-352, -412)
SESSIONS = "https://api.vc.bilibili.com/session_svr/v1/session_svr/get_sessions?session_type=1&group_fold=1&unfollow_fold=0&sort_rule=2&build=0&mobi_app=web"
CARDS = "https://api.vc.bilibili.com/account/v1/user/cards?uids="


class Bili(Web):
    search = "https://search.bilibili.com/all?keyword={query}"
    destinations = {"home": "https://www.bilibili.com/", "following": "https://t.bilibili.com/",
                    "popular": "https://www.bilibili.com/v/popular/all/", "messages": "https://message.bilibili.com/"}
    notifications = ("https://api.bilibili.com/x/msgfeed/reply", "https://api.bilibili.com/x/msgfeed/at", SESSIONS)

    def when(self, stamp):
        return datetime.fromtimestamp(stamp, ZONE).strftime("%m月%d日 %H:%M")

    def parse(self, packet):
        body, url = packet["body"], packet["url"]
        if body["code"] in BLOCKED:
            self.put("blocked", self.now() + COOLDOWN)
            raise Stopped(result("B 站暂时拦住了，得过一阵才能看。", "failed"))
        if body["code"] != 0:
            raise Stopped(result("B 站没让做，没办成。", "failed"))
        data, rows = body["data"], []
        if "/nav" in url:
            self.put("me", str(data["mid"]))
        elif "/msgfeed/" in url:
            feed = url.split("/msgfeed/")[1].split("?")[0]
            for r in data["items"]:
                p = r["item"]
                text = p["source_content"]
                if p.get("target_reply_content"):
                    text += "\n回复的是：" + p["target_reply_content"]
                rows.append(item(feed + str(r["id"]), r["user"]["nickname"], self.when(r[feed + "_time"]), text, p["uri"]))
        elif "/reply" in url:
            for r in data["replies"] or ():
                who = "我" if str(r["mid"]) == self.get("me", "") else r["member"]["uname"]
                rows.append(item(r["rpid"], who, self.when(r["ctime"]), r["content"]["message"], ""))
        elif "/search/type" in url:
            for v in data["result"]:
                if v["type"] == "video":
                    title = html.unescape(re.sub(r"<[^>]+>", "", v["title"]))
                    rows.append(item(v["bvid"], v["author"], "", title, f"https://www.bilibili.com/video/{v['bvid']}/"))
        elif "/feed/all" in url:
            for d in data["items"]:
                modules = d["modules"]
                author, dynamic = modules["module_author"], modules["module_dynamic"]
                text = dynamic["desc"]["text"] if dynamic.get("desc") else dynamic["major"]["archive"]["title"]
                rows.append(item(d["id_str"], author["name"], self.when(author["pub_ts"]), text,
                                 "https://t.bilibili.com/" + d["id_str"]))
        elif "/index/top/feed/rcmd" in url:
            for v in data["item"]:
                if v["goto"] == "av" and not v.get("business_info"):
                    rows.append(item(v["bvid"], v["owner"]["name"], "", v["title"], f"https://www.bilibili.com/video/{v['bvid']}/"))
        elif "/web-interface/popular" in url:
            for v in data["list"]:
                rows.append(item(v["bvid"], v["owner"]["name"], "", v["title"], f"https://www.bilibili.com/video/{v['bvid']}/"))
        elif "/web-interface/view" in url:
            rows.append(item(data["bvid"], data["owner"]["name"], self.when(data["pubdate"]),
                             data["title"] + "\n" + data["desc"], f"https://www.bilibili.com/video/{data['bvid']}/"))
        return rows

    async def letters(self, packets):
        """对话列表里对方最后发来、还没看的。只看列表，不点进去，对方那边不会显示已读。"""
        rows = []
        for packet in packets:
            if "/get_sessions" not in packet["url"]:
                continue
            for s in packet["body"]["data"]["session_list"] or ():
                last = s["last_msg"]
                if s["unread_count"] and not s["system_msg_type"] and last and last["sender_uid"] == s["talker_id"]:
                    rows.append({"id": f"dm{s['talker_id']}:{last['msg_seqno']}", "uid": s["talker_id"], "at": last["timestamp"]})
        if not self.get("letters", False):  # 头一回，以前的旧私信只记下来
            with self.db:
                self.db.executemany("INSERT OR IGNORE INTO seen VALUES (?)", [(r["id"],) for r in rows])
            self.put("letters", True)
        rows = self.unseen(rows)
        if not rows:
            return []
        cards, _ = await self.glance(CARDS + ",".join(str(r["uid"]) for r in rows))
        names = {c["mid"]: c["name"] for p in cards for c in p["body"]["data"]}
        return [item(r["id"], names[r["uid"]] + "的私信", self.when(r["at"]), "给我发了新私信，内容得去私信页看。",
                     f"https://message.bilibili.com/#/whisper/mid{r['uid']}") for r in rows]


if __name__ == "__main__":
    main(Bili, "bili")
