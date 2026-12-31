"""走街：只操作出口的网页版街景，每一步亲眼看。"""
import asyncio
import base64
from io import BytesIO
import json
import os
import re
import sys
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import httpx
from PIL import Image

from archive import Archive

SETTLE, TRIES = .25, 32  # 等网页换到新地方：隔多久看一眼，最多看几眼
TURN = .6  # 转身要按住几秒，轻点一下不转
MOVES = {"前进": "ArrowUp", "后退": "ArrowDown", "左转": "ArrowLeft", "右转": "ArrowRight"}
POSITION = re.compile(r"/maps/@(-?\d+(?:\.\d+)?),(-?\d+(?:\.\d+)?),-?\d+a,")
PANO, HEADING = re.compile(r"!1s([^!]+)"), re.compile(r",([\d.]+)h,")


class PageStopped(Exception):
    def __init__(self, result):
        self.result = {"state": result["state"], "text": result["text"]}


class Street:
    def __init__(self, archive, browse, sleep=asyncio.sleep):
        """browse(operation, args) 是出口的 /browser；sleep 用来等网页自己的移动动画。"""
        self.archive, self.browse, self.sleep = archive, browse, sleep

    async def call(self, action, args):
        self.archive.clean()
        state = self.archive.state()
        if action == "clean":
            return {"state": "done", "text": ""}
        if action == "history":
            return self.archive.history(args.get("street", ""))
        if action == "look":
            return self.archive.show(args.get("visit", state["visit"]))
        if action == "note":
            return self.archive.edit(args["visit"], "note", args["text"])
        if action == "keep":
            return self.archive.edit(args["visit"], "kept", 1)
        if action == "route":
            if not args["steps"] or any(step not in MOVES for step in args["steps"]):
                raise ValueError("这条路线没认清。")
            state["route"], state["step"] = args["steps"], 0
            with self.archive.db:
                self.archive.save(state)
            return {"state": "done", "text": "路线记下了。"}
        if action == "next":
            if state["step"] == len(state["route"]):
                return {"state": "done", "text": "这条路线走完了。"}
            direction = state["route"][state["step"]]
        elif action == "move":
            direction = args["direction"]
            if direction not in MOVES:
                raise ValueError("没认清要往哪边走。")
        elif action not in ("open", "back"):
            raise ValueError("没有这个做法。")
        if action in ("open", "back"):
            url = args["url"] if action == "open" else self.archive.visit(args["visit"])["url"]
            state = {"visit": "", "trip": uuid4().hex, "route": [], "step": 0}
        else:
            url = self.archive.visit(state["visit"])["url"]
        address = urlsplit(url)
        query = parse_qs(address.query)
        viewpoint = (address.path == "/maps/@" and query.get("api") == ["1"]
                     and query.get("map_action") == ["pano"] and "viewpoint" in query)
        if address.scheme not in ("http", "https") or not (POSITION.search(url) or viewpoint):
            raise ValueError("这个网址不是街景。")
        opened = await self.browse("open", {"url": url})
        if "page" not in opened:
            raise PageStopped(opened)
        page = opened["page"]
        try:
            self.check(opened)
            seen = await self.read(page)
            for _ in range(TRIES):
                if POSITION.search(seen["cursor"]):
                    break
                await self.sleep(SETTLE)
                seen = await self.read(page)
            if not POSITION.search(seen["cursor"]):
                raise ValueError("没打开那里的街景。")
            if not PANO.search(seen["cursor"]):
                raise ValueError("那里没有街景，换个近一点的地方。")
            if viewpoint:  # 用坐标打开的，网址转好了画面也不出来，得照转好的再开一次
                self.check(await self.browse("navigate", {"page": page, "url": self.level(seen["cursor"])}))
            if action in ("move", "next"):
                turning = direction in ("左转", "右转")
                before = self.stand(seen["cursor"], turning)
                self.check(await self.browse("press", {
                    "page": page, "key": MOVES[direction], "canvas": 0, "hold": TURN if turning else 0}))
                for _ in range(TRIES):
                    await self.sleep(SETTLE)
                    seen = await self.read(page)
                    if self.stand(seen["cursor"], turning) != before:
                        break
                else:
                    raise ValueError("这一步没走成，街景还停在原处。")
            shot = self.check(await self.browse("screenshot", {"page": page, "still": True}))
            seen = await self.read(page)
            street, lat, lon = self.place(seen)
            output = BytesIO()
            try:
                Image.open(BytesIO(base64.b64decode(shot["images"][0], validate=True))).convert("RGB").save(
                    output, "WEBP", quality=90)
            except (ValueError, OSError) as error:
                raise ValueError("街景画面没截下来。") from error
            if action == "next":
                state["step"] += 1
            return self.archive.record(state, street, lat, lon, self.level(seen["cursor"]), output.getvalue())
        finally:
            await self.browse("release", {"page": page})

    @staticmethod
    def check(result):
        if result["state"] != "done":
            raise PageStopped(result)
        return result

    async def read(self, page):
        seen = self.check(await self.browse("read", {"page": page}))
        # 只点明确的非必要 cookie 拒绝按钮，不代替他同意条款或登录。
        dismiss = next((c for c in seen["controls"] if c["text"] in ("全部拒绝", "拒绝全部", "Reject all")), None)
        if dismiss:
            self.check(await self.browse("click", {"page": page, "control": dismiss["id"]}))
            seen = self.check(await self.browse("read", {"page": page}))
        return seen

    @staticmethod
    def level(url):
        """地下的高度是负的，照原样再开会低头看地。高度只是标个数，换成平地的。"""
        return re.sub(r",-\d+a,", ",3a,", url)

    @staticmethod
    def stand(url, turning):
        """站在哪张街景上；转身就看朝哪边。网址别的地方会自己变，不算走。"""
        found = (HEADING if turning else PANO).search(url)
        return found[1] if found else ""

    @staticmethod
    def place(seen):
        position = POSITION.search(seen["cursor"])
        street = re.sub(r" - Google (Maps|地图|マップ)$", "", seen["title"]).strip()
        if not position or street == seen["title"] or not street or len(street) > 120:
            raise ValueError("没认出眼前是哪条街，这次没记进走过的路。")
        lat, lon = map(float, position.groups())
        if not (-90 <= lat <= 90 and -180 <= lon <= 180) or re.search(r"https?://|[<>\n]", street):
            raise ValueError("街景上的地方没认清。")
        return street, lat, lon


async def main():
    request = json.load(sys.stdin)
    archive = Archive(os.environ["SANDBOX_ROOT"])
    async with httpx.AsyncClient(base_url=os.environ["EXIT_URL"],
                                headers={"Authorization": "Bearer " + os.environ["EXIT_TOKEN"]},
                                timeout=None) as http:
        async def browse(operation, args):
            response = await http.post("/browser", json={"operation": operation, "args": args})
            response.raise_for_status()
            return response.json()
        try:
            result = await Street(archive, browse).call(request["action"], request["args"])
        except PageStopped as error:
            result = error.result
        except httpx.HTTPError:
            result = {"state": "failed", "text": "街景连不上了。"}
        except ValueError as error:
            result = {"state": "failed", "text": str(error)}
        finally:
            archive.db.close()
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    asyncio.run(main())
