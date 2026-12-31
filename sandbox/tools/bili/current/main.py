"""B 站：视频、弹幕、动态和回复通知。"""
from datetime import datetime
import html
import re

from sandbox.tools.web import COOLDOWN, ZONE, Stopped, Web, item, main, result

BLOCKED = (-352, -412)


class Bili(Web):
    search = "https://search.bilibili.com/all?keyword={query}"
    destinations = {"home": "https://www.bilibili.com/", "following": "https://t.bilibili.com/",
                    "popular": "https://www.bilibili.com/v/popular/all/", "messages": "https://message.bilibili.com/"}
    notifications = ("https://api.bilibili.com/x/msgfeed/reply", "https://api.bilibili.com/x/msgfeed/at")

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


if __name__ == "__main__":
    main(Bili, "bili")
