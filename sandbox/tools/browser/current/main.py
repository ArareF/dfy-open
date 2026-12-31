"""浏览器：一屏一屏看、操作网页、追网文和订阅。"""
import json

from sandbox.tools.web import Web, main, result


class Browser(Web):
    search = "https://www.bing.com/search?q={query}"
    destinations = {}

    def parse(self, packet):
        return []

    async def extra(self, action, args):
        if action == "bookmark":
            mark = await self.ask("position", page=self.page)
            self.put("book:" + args["name"], mark)
            return result("记住读到这里了。")
        if action == "resume":
            mark = self.get("book:" + args["name"], {})
            await self.open(mark["url"])
            return await self.screen(await self.ask("resume", page=self.page, offset=mark["offset"]))
        if action == "subscribe":
            subscriptions = self.get("subscriptions", {})
            subscriptions[args["name"]] = args["url"]
            self.put("subscriptions", subscriptions)
            return result("记下了，以后来看看。")
        if action == "unsubscribe":
            subscriptions = self.get("subscriptions", {})
            del subscriptions[args["name"]]
            self.put("subscriptions", subscriptions)
            return result("不再订着了。")
        raise ValueError("没有这个做法。")

    async def notices(self):
        news = {}
        for name, url in self.get("subscriptions", {}).items():
            opened = await self.ask("open", url=url)
            try:
                got = await self.ask("screen", page=opened["page"])
                links = [v for v in got["visible"] if not v["image"] and v["text"].strip()]
                for link in links:
                    key = link["url"] + link["text"]
                    if not self.db.execute("SELECT 1 FROM seen WHERE id=?", (key,)).fetchone():
                        news[key] = {"id": key, "who": name, "text": name + "\n" + link["text"], "url": link["url"]}
            finally:
                await self.browse("release", {"page": opened["page"]})
        return self.deliver(news)


if __name__ == "__main__":
    main(Browser, "browser")
