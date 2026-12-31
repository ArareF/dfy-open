"""油管：找视频、看评论、订阅和分段观看。"""
import re
from urllib.parse import urljoin

from sandbox.tools.web import Web, item, main, objects


def words(value):
    if "simpleText" in value:
        return value["simpleText"]
    return "".join(run["text"] for run in value["runs"])


class YouTube(Web):
    search = "https://www.youtube.com/results?search_query={query}"
    destinations = {"home": "https://www.youtube.com/", "subscriptions": "https://www.youtube.com/feed/subscriptions"}
    notifications = ("https://www.youtube.com/",)

    def parse(self, packet):
        rows = []
        for node in objects(packet["body"]):
            if "videoDetails" in node:
                v = node["videoDetails"]
                rows.append(item(v["videoId"], v["author"], "", v["title"] + "\n" + v["shortDescription"],
                                 f"https://www.youtube.com/watch?v={v['videoId']}"))
            if "videoRenderer" in node:
                v = node["videoRenderer"]
                rows.append(item(v["videoId"], words(v["ownerText"]), words(v["publishedTimeText"]),
                                 words(v["title"]), f"https://www.youtube.com/watch?v={v['videoId']}"))
            if "commentEntityPayload" in node:
                c = node["commentEntityPayload"]
                p = c["properties"]
                rows.append(item(p["commentId"], c["author"]["displayName"], p["publishedTime"],
                                 p["content"]["content"], ""))
            if "notificationRenderer" in node:
                n = node["notificationRenderer"]
                text = words(n["shortMessage"])
                who = re.match(r"(.+?)(?:回复|提及|\s+replied|\s+mentioned|が返信|がメンション)", text, re.I)
                if not who:
                    continue
                url = urljoin("https://www.youtube.com/", n["navigationEndpoint"]["commandMetadata"]["webCommandMetadata"]["url"])
                rows.append(item(url + text, who[1].strip(), words(n["sentTimeText"]), text, url))
        return rows


if __name__ == "__main__":
    main(YouTube, "youtube")
