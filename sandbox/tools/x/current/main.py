"""推特：刷推、回复、发推和私信。"""
from datetime import datetime

from sandbox.tools.web import ZONE, Web, item, main, objects


class Twitter(Web):
    search = "https://x.com/search?q={query}&f=live"
    destinations = {"home": "https://x.com/home", "mentions": "https://x.com/notifications/mentions",
                    "messages": "https://x.com/messages", "compose": "https://x.com/compose/post"}
    notifications = ("https://x.com/notifications/mentions",)

    def parse(self, packet):
        rows = []
        for node in objects(packet["body"]):
            # 回包里还会夹着没有正文和作者的推文引用。
            if node.get("__typename") != "Tweet" or ("legacy" not in node and "core" not in node):
                continue
            post = node["legacy"]
            author = node["core"]["user_results"]["result"]
            user = author["core"] if "core" in author else author["legacy"]
            when = datetime.strptime(post["created_at"], "%a %b %d %H:%M:%S %z %Y")
            when = when.astimezone(ZONE)
            url = f"https://x.com/{user['screen_name']}/status/{post['id_str']}"
            who = "我" if user["screen_name"] == self.get("me", "") else user["name"]
            note = node.get("note_tweet", {}).get("note_tweet_results", {}).get("result", {}).get("text")
            rows.append(item(post["id_str"], who, when.strftime("%m月%d日 %H:%M"), note or post["full_text"], url))
        return rows

    async def letters(self, packets):
        """私信页要先设 PIN 才进得去，网页上的未读数不用，涨了就是来了新的。"""
        rows = []
        for packet in packets:
            if "/ViewerBadgeCounts" not in packet["url"]:
                continue
            counts = packet["body"]["data"]["viewer_v2"]["user_results"]["result"]["badge_counts"]
            unread = counts["dm_unread_count"] + counts["xchat_unread_count"]
            if unread > self.get("unread", unread):  # 头一回只记下有几条
                now = self.now()
                rows = [item(f"dm{now}", "私信", datetime.fromtimestamp(now, ZONE).strftime("%m月%d日 %H:%M"),
                             "推特有新私信，看不出是谁，去私信页看。", self.destinations["messages"])]
            self.put("unread", unread)
        return rows


if __name__ == "__main__":
    main(Twitter, "x")
