"""经 CDP 驾驶工作室里那个登着她账号的 chromium（studio/browser.py 开的，调试端口只监听本机）。

browser 插件只用一个标签页（她正看着的那一页）：每次调用连上它、做完就断开。别的标签页（网页自己弹出来的）一律关掉。
读完那一页就用不着它接着活了（正文已经交出去，点链接、读下一段都不靠它），所以每次做完把一张空白页换到前面：
藏在后面的页浏览器不画、动画不跑。服务器没有显卡，画面全靠 CPU 算，会动的页一直摆在前面就一直占着一两个核
（实测一张实时地图页 150% → 0%）。下一步开始时再把它换回前面，照常加载、照常读。
读页在一次连接里做完（_read）：X 的推是脚本后画出来的，先等推显示出来（最多 READY_SECONDS），等不到照读、标明
ready=False。读一般网页的 _READ_JS 在 X 上只读得到第一条推，所以 X 上另跑 x.READ_JS，一起交回（x 那一项）。
往下读到底时往下滚一屏（_scroll）：发真的滚轮、等新内容出来，再读一遍，也在同一次连接里做完；这一遍读的链接和图
先取没滚过去的（_SCROLLED_JS），名额不被上面看过的占掉。

只读看得见的：藏着的正文、链接、图都不交（有的网站把登录框和登录后的样子写在同一页里，没登录时后一块只是藏着）。
一页上能按、能填的（controls.py 的 LIST_JS）跟着正文一起交回；按、填（press、fill）做完等页面停下来，把新冒出来的字一起交回。
名单里认不出的（画布、地图、小游戏）照画面动鼠标、敲键盘（hand，一次可以交好几步），做完另带眼前这一屏的截图（shots.py）。
动手（点按钮、打字、传图）经 Driver：在她那一页上动手用 driving()，不碰她那一页的（X 发帖、删推，油管插件的动手）
用 scratch() 另开一页，做完就关。同一时刻只有一个插件在驾驶 chromium（_driving 的 fcntl 锁）：browser 插件每走一步
都会关掉别的标签页，不锁就会把油管插件另开的那一页关掉。
浏览器的下载一律拒绝（它想看的图由 pictures.py 另外下）。网页弹的对话框：离开页面时问"要离开吗"的放行
（写字框里留着没发的字时会弹，放行了下一步才打得开别的页），别的一律取消；按、填的那一步说了要确认（accept）才点确定。
下载另有 chromium 托管策略长期拒绝（deploy/studio.Dockerfile），不靠这里连着的时候才有效的设置。
每一步的超时都截在这次工具调用的总时限里（plugins/common.py 的 budget）。
"""

import base64
import json
import re
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote

try:
    import fcntl
except ImportError:  # Windows 上没有：不锁（本机只跑测试）
    fcntl = None

import httpx
from mcp.server.mcpserver.exceptions import ToolError
from websockets.exceptions import WebSocketException
from websockets.sync.client import connect

from plugins.common import TimeUp, Unsure, remaining

from . import controls, shots, x
from .keys import key as key_of

NAV_TIMEOUT_SECONDS = 20  # 一页最多等多久加载完
SETTLE_SECONDS = 1.0  # 加载完再等一下，让脚本把内容画出来
POLL_SECONDS = 0.3
CALL_TIMEOUT_SECONDS = 15
PARKED = "about:blank#parked"  # 不在读的时候摆在前面的那张空白页，靠这个地址认它
PARK_TIMEOUT_SECONDS = 5  # 换空白页到前面最多等多久：不算进总时限，超时的那一步也要换
MAX_MESSAGE_BYTES = 16 * 1024 * 1024
READY_SECONDS = 8  # X 的页加载完以后最多再等多久推显示出来（先拍的数，待真机量）
SCROLL_WAIT_SECONDS = 4  # 往下滚一屏以后最多等多久新内容出来、停下来（先拍的数，待真机量）
SCROLL_SCREEN = 0.9  # 一次滚多少屏：留一点和上一屏接得上
PRESS_SETTLE_SECONDS = 1.0  # 按完、填完至少等多久再看：回话多半要去服务器走一趟
PRESS_QUIET_SECONDS = 2.5  # 按完一点动静都没有，等这么久才算没动静（先拍的数，待真机量）
PRESS_WAIT_SECONDS = 5  # 按完、填完最多等多久页面停下来（先拍的数，待真机量）
COVER_WAIT_SECONDS = 2  # 要点的东西被挡着时最多等多久它露出来（X 的菜单展开约 0.15 秒）
TAP_SECONDS = 0.05  # 鼠标、按键按下到松开隔多久：一帧一帧看按键的小游戏，太快了会漏掉
LONG_PRESS_SECONDS = 1.0
DRAG_STEPS = 12  # 拖的路上分几步挪
STEP_GAP_SECONDS = 0.3  # 连着做时两步之间隔多久：给页面一点时间跟上
STEPS_RESERVE_SECONDS = 12  # 连着做时留给收尾（等页面停下来、重读、截图）的时间，不够了就停在那一步
# 几家共用的锁（都以同一个用户跑在工作室里）
LOCK_FILE = Path(tempfile.gettempdir()) / "dfy-chromium-driving.lock"
LOCK_WAIT_SECONDS = 30  # 别的插件正驾驶着时最多等多久（先拍的数，待真机量油管动手要多久）

# 读页面：正文优先取搜索结果区 / article / main 里看得见的那一块，都没有就整页；链接先列正文里的再列别处的，同一个地址只列一次，
# 最多交 80 个链接、12 张图。ahead（往下滚以后读的那次）：链接和图先取没滚过去的（在窗口里、窗口下面的），
# 再取滚过去的；不然名额按页面顺序给，滚下去以后新出来的排在已经看过的后面，交不出来。
# X 通知页的关注等提醒在推文以外。读 main 里推文以外的正文、链接和图，推文本身仍交给 x.READ_JS。
_READ_TEMPLATE = """((ahead) => {
  const notices = X_NOTIFICATIONS, tweet = X_TWEET;
  const shown = (el) => el.getClientRects().length > 0 && getComputedStyle(el).visibility !== 'hidden';
  const first = (sel) => [...document.querySelectorAll(sel)].find(shown);
  const root = WHOLE ? document.body : notices ? first('main') || document.body
    : first('#links')  // 搜索结果页：只要结果，不要地区列表
    || first('article') || first('main') || document.body;
  const outsidePosts = (node) => {
    if (node.nodeType === Node.TEXT_NODE) return node.textContent;
    if (node.nodeType !== Node.ELEMENT_NODE || node.matches(tweet)) return '';
    if (!node.querySelector(tweet)) return node.getClientRects().length ? node.innerText : '';
    return [...node.childNodes].map(outsidePosts).filter(Boolean).join('\\n');
  };
  const passed = (el) => ahead && el.getBoundingClientRect().bottom < 0;
  const rounds = ahead ? [false, true] : [false];
  const seen = new Set(), links = [];
  const take = (scope, past) => {
    for (const a of scope.querySelectorAll('a[href]')) {
      if (links.length >= 80) return;
      if (passed(a) !== past || !shown(a) || (notices && a.closest(tweet))) continue;
      if (a.getAttribute('href') === '#') continue;  // 当按钮用的，在 controls 里
      const href = a.href, text = (a.innerText || a.title || '').replace(/\\s+/g, ' ').trim();
      if (!/^https?:/.test(href) || text.length < 2 || seen.has(href)) continue;
      seen.add(href);
      links.push({text: text.slice(0, 120), url: href});
    }
  };
  for (const past of rounds) {
    if (root) take(root, past);
    take(document, past);
  }
  // 图只列正文里够大的（图标、头像不列）
  const pics = [], seenPics = new Set();
  for (const past of rounds) {
    for (const img of (root || document).querySelectorAll('img')) {
      if (pics.length >= 12) break;
      if (passed(img) !== past || !shown(img) || (notices && img.closest(tweet))) continue;
      const src = img.currentSrc || img.src;
      if (!/^https?:/.test(src) || seenPics.has(src) || img.naturalWidth < 120 || img.naturalHeight < 120) continue;
      seenPics.add(src);
      pics.push({url: src, alt: (img.alt || img.title || '').replace(/\\s+/g, ' ').trim().slice(0, 120)});
    }
  }
  const text = !root ? '' : notices ? outsidePosts(root) : root.innerText;
  return {title: document.title || '', url: location.href, text, links, images: pics};
})(AHEAD)""".replace("X_NOTIFICATIONS", x.NOTIFICATIONS_JS).replace("X_TWEET", json.dumps(x.S["tweet"]))
_WHOLE_TEMPLATE = _READ_TEMPLATE.replace("WHOLE", "true")
_READ_TEMPLATE = _READ_TEMPLATE.replace("WHOLE", "false")
_READ_JS = _READ_TEMPLATE.replace("AHEAD", "false")
# 一次读回来的：一般网页那一份，加上 X 的推（不在 X 上是 null）和能按、能填的。往下滚以后读的那次（_SCROLLED_JS）只差 ahead，
# X 的推照同一段 x.READ_JS 读
_PAGE_JS = (f"(() => {{ const page = {_READ_JS}; page.x = {x.READ_JS}; "
            f"page.controls = {controls.LIST_JS}; return page; }})()")
_SCROLLED_JS = (f"(() => {{ const page = {_READ_TEMPLATE.replace('AHEAD', 'true')}; page.x = {x.READ_JS}; "
                f"page.controls = {controls.LIST_JS}; return page; }})()")
# 看一眼、按完、填完读的：整页看得见的字，不只正文那一块。页头的价格、弹出来的框都在正文外面
_WHOLE_JS = _PAGE_JS.replace(_READ_JS, _WHOLE_TEMPLATE.replace("AHEAD", "false"))

# 滚到哪了、页面变没变：整页滚了多少，加上窗口正中那个元素往上每一层滚动块滚了多少（有的页滚的不是整页），
# 页面有多高、有多少字；还有窗口多大
_WHERE_JS = """(() => {
  let top = scrollY;
  for (let el = document.elementFromPoint(innerWidth / 2, innerHeight / 2); el; el = el.parentElement) {
    if (el !== document.scrollingElement) top += el.scrollTop;
  }
  const b = document.body;
  return {top, sig: b ? `${b.scrollHeight}:${b.innerText.length}` : '', w: innerWidth, h: innerHeight};
})()"""

# 要点的那个元素：滚到窗口正中，取中心点；那一点上最上面的不是它（也不在它里面）就是被挡住了，交回挡着的是什么
_SPOT_JS = """((el) => {
  if (!el || !el.isConnected) return null;
  el.scrollIntoView({block: 'center', inline: 'center', behavior: 'instant'});
  const r = el.getBoundingClientRect();
  if (r.width < 1 || r.height < 1) return null;
  const x = r.left + r.width / 2, y = r.top + r.height / 2, hit = document.elementFromPoint(x, y);
  if (!hit || el.contains(hit) || hit.contains(el)) return {x, y, cover: null};
  const said = (hit.getAttribute('aria-label') || hit.innerText || '').replace(/\\s+/g, ' ').trim().slice(0, 200);
  const id = hit.getAttribute('data-testid');
  return {x, y, cover: said || hit.tagName.toLowerCase() + (id ? `[data-testid="${id}"]` : '')};
})(THE_ELEMENT)"""
# 画面上的一点是什么：写着什么字（太长的是一整块，不算），是不是人机验证
_AT_JS = """((x, y) => {
  const el = document.elementFromPoint(x, y);
  if (!el) return {name: '', robot: false};
  const robot = el.closest('[class*="captcha" i], [id*="captcha" i], [class*="geetest" i], .cf-turnstile') ||
    (el.tagName === 'IFRAME' && /captcha|challenges\\.cloudflare|turnstile|geetest|arkoselabs|funcaptcha/i.test(el.src));
  const said = el.closest('button, a, [role=button], [aria-label], [title]') || el;
  const name = (said.getAttribute('aria-label') || said.title || said.innerText || el.alt || '').replace(/\\s+/g, ' ').trim();
  return {name: name.length <= 40 ? name : '', robot: !!robot};
})(AT_X, AT_Y)"""
_WINDOW_JS = "({w: innerWidth, h: innerHeight})"
_SCROLL_JS = "`${scrollX},${scrollY}`"
# 右键的菜单是浏览器自己弹的，不归网页：不让它出来，网页自己的右键菜单照常
_NO_MENU_JS = "addEventListener('contextmenu', (e) => e.preventDefault(), {once: true})"
# 整页看得见的字：按之前、按之后比的是这一份
_WORDS_JS = "document.body ? document.body.innerText : ''"
_LETTERS = re.compile(r"[^\W\d_]")


def _spot_js(sel: str) -> str:
    return _spot_of(f"document.querySelector({json.dumps(sel)})")


def _spot_of(element: str) -> str:
    """element：交回那个元素的一段脚本。"""
    return _SPOT_JS.replace("THE_ELEMENT", element)


def _on(sel: str, value: str) -> str:
    """一段脚本：找到 sel 的第一个元素 el，交回 value（找不到时 el 是 null）。"""
    return f"(() => {{ const el = document.querySelector({json.dumps(sel)}); return {value}; }})()"


class _Refused(ToolError):
    """动的那一下网页没收，什么都没变（下拉框里没有这一项）。"""


class Chromium:
    def __init__(self, endpoint: str = "http://127.0.0.1:9223"):
        self._endpoint = endpoint
        self._http = httpx.Client(timeout=CALL_TIMEOUT_SECONDS)
        self._tab: str | None = None
        self._park: str | None = None
        self._accept = False  # 这一步里网页弹的确认框点不点确定
        self._asked: list[str] = []  # 这一步里网页弹过的对话框写了什么
        self._carried: dict | None = None  # 正拖着的东西（网页自己的拖放，浏览器交过来的）

    def goto(self, url: str) -> None:
        with self._session() as send:
            Driver(send).goto(url)

    def back(self) -> None:
        with self._session() as send:
            h = send("Page.getNavigationHistory", {})
            i = h["currentIndex"]
            if i <= 0:
                raise ToolError("已经退到头了")
            send("Page.navigateToHistoryEntry", {"entryId": h["entries"][i - 1]["id"]})
            # 这一步发完就回来，页面还是回退前那页、readyState 已经是 complete：先等真的退回去了再等加载，
            # 不然慢一点就读到回退前那一页（11-13 复盘第 36 条）
            deadline = time.monotonic() + remaining(NAV_TIMEOUT_SECONDS)
            while time.monotonic() < deadline:
                if send("Page.getNavigationHistory", {}).get("currentIndex") == i - 1:
                    break
                time.sleep(POLL_SECONDS)
            _wait_loaded(send)

    def read(self) -> dict[str, Any]:
        with self._session() as send:
            return _read(send)

    def scroll(self) -> dict[str, Any]:
        """往下滚一屏，等新内容出来、停下来，再读一遍；读到的这一页另带 moved（真的往下滚了没有）。"""
        with self._session() as send:
            return _scroll(send)

    def glance(self, mouse: shots.Spot | None = None, area: shots.Area = shots.WHOLE) -> tuple[dict[str, Any], bytes]:
        """把正看着的那一页照现在的样子重读一遍，连同眼前这一屏的截图（JPEG）。mouse 是鼠标在哪，area 是只看哪一块。"""
        with self._session() as send:
            return _read(send, _WHOLE_JS), _shot(send, mouse, area)

    def press(self, k: int, name: str, accept: bool = False) -> dict[str, Any]:
        """按正看着的那一页上记着的第 k 个（controls.LIST_JS 编的），name 是她看到它时写的什么：变了就不按。
        交回按完以后的这一页，另带 news（新冒出来的字）、asked（网页弹的对话框写了什么）和 accepted（点的是不是确定）。"""
        with self._session() as send:
            d = Driver(send)
            return self._acted(d, f"按下「{name}」", self._pressing(d, k, name), accept)

    def fill(self, k: int, name: str, text: str, enter: bool = False, accept: bool = False) -> dict[str, Any]:
        """往第 k 个里填 text（原来的换掉），enter 填完再按回车。交回同 press，另带 value（框里现在是什么）。"""
        with self._session() as send:
            d = Driver(send)
            write = self._filling(d, k, name, text)
            before = d.js(_WORDS_JS)
            write()
            value = str(d.js(controls.value_js(k)) or "")
            page = self._acted(d, f"在「{name}」里按下回车" if enter else f"填「{name}」",
                               (lambda: d.key("Enter")) if enter else (lambda: None), accept, before,
                               PRESS_QUIET_SECONDS if enter else PRESS_SETTLE_SECONDS)
            return page | {"value": value}

    def _pressing(self, d: "Driver", k: int, name: str) -> Callable[[], None]:
        """看好第 k 个按得了，交回按下去的那一下。"""
        if _held(d, k, name).get("off"):
            raise ToolError(f"「{name}」现在按不了，没按。")
        at = d.spot(_spot_of(controls.held(k)), f"「{name}」")
        return lambda: d.click_at(at)

    def _filling(self, d: "Driver", k: int, name: str, text: str) -> Callable[[], None]:
        """看好第 k 个填得了，交回填进去的那一下。"""
        item = _held(d, k, name)
        kind = item.get("kind")
        if kind == "secret":
            raise ToolError("密码和银行卡的框填不了，没填。")
        if kind not in ("fill", "pick", "slide", "set"):
            raise ToolError(f"「{name}」不是能填的框，没填。")
        if item.get("off"):
            raise ToolError(f"「{name}」现在填不了，没填。")
        if kind != "fill":
            def choose():
                got = d.js(controls.set_js(k, text))
                if isinstance(got, dict) and got.get("options"):
                    raise _Refused(f"「{name}」里没有「{text}」这一项，没填；能选的是 {'、'.join(got['options'])}。")
            return choose
        at = d.spot(_spot_of(controls.held(k)), f"「{name}」")

        def write():
            d.click_at(at)
            d.js(controls.select_js(k))
            if not text:
                d.key("Backspace")
            elif item.get("lines"):
                d.type(text)
            else:
                d.type(" ".join(text.split("\n")))  # 一行的框里换行就是提交
        return write

    # ---- 照画面动鼠标、敲键盘：位置都是占这一屏的几分之几（shots.py） ----

    def hand(self, steps: list[tuple], accept: bool = False, mouse: shots.Spot | None = None) -> dict[str, Any]:
        """照顺序做完 steps，最后等页面停下来。一步是：
        ("point", 哪一点, 怎么动)、("drag", 从哪, 到哪)、("wheel", 哪一点, 几屏)、("keys", 键, 字, 每个按住几秒)、
        ("press", k, name)、("fill", k, name, 字)、("wait", 几秒)。mouse：鼠标现在在哪。
        第一步做不了就报错，什么都没动；后面的做不了、换了页、弹了确认框，停在那里。
        交回同 press，另带 shot（现在的截图）、mouse、names（点到的地方写着什么）、did（做完几步）、stopped（为什么停下）。"""
        with self._session() as send:
            d = Driver(send)
            end = {"mouse": mouse, "names": [], "did": 0, "stopped": ""}
            url, tabs, top = d.url(), self._others(), d.js(_SCROLL_JS)
            first = self._ready(d, steps[0], end)

            def run():
                act = first
                for i, step in enumerate(steps):
                    if i:
                        time.sleep(remaining(STEP_GAP_SECONDS))
                        try:
                            end["stopped"] = self._halted(d, url, tabs)
                            if not end["stopped"] and step[0] in ("point", "drag", "wheel") and d.js(_SCROLL_JS) != top:
                                end["stopped"] = "页面滚动过，画面上的位置对不上了。"
                            if not end["stopped"]:
                                act = self._ready(d, step, end)
                        except TimeUp:
                            raise
                        except ToolError as e:
                            end["stopped"] = str(e)
                        if end["stopped"]:
                            return
                    try:
                        act()
                    except _Refused as e:
                        end["stopped"] = str(e)
                        return
                    end["did"] = i + 1
            last = steps[-1]
            still = last[0] == "wheel" or last[0] == "point" and last[2] == "移上去"
            page = self._acted(d, "在这一页上动手", run, accept, quiet=PRESS_SETTLE_SECONDS if still else PRESS_QUIET_SECONDS,
                               picture=lambda: end["mouse"])
            return page | end

    def _halted(self, d: "Driver", url: str, tabs: dict) -> str:
        """接着做下一步之前：出了什么事要停下（没有是空的）。"""
        if remaining(STEPS_RESERVE_SECONDS) < STEPS_RESERVE_SECONDS:
            return "时间不够了。"
        if self._asked and not self._accept:
            return "网页弹了确认框。"
        if d.url() != url or set(self._others()) - set(tabs):
            return "换了一页。"
        return ""

    def _ready(self, d: "Driver", step: tuple, end: dict) -> Callable[[], Any]:
        """看好这一步做得了，交回动的那一下；鼠标会到哪、点到的地方写着什么记进 end。"""
        kind, *rest = step
        if kind == "press":
            return self._pressing(d, *rest)
        if kind == "fill":
            return self._filling(d, *rest)
        if kind == "wait":
            return lambda: time.sleep(remaining(rest[0]))
        if kind == "keys":
            return self._striking(d, *rest)
        spot, name = self._aim(d, rest[0])
        if kind == "drag":
            to, _ = self._aim(d, rest[1])
            end["mouse"] = rest[1]
            return lambda: self._carry(d, spot, to)
        end["mouse"] = rest[0]
        if kind == "wheel":
            down = round(d.js(_WINDOW_JS)["h"] * rest[1])

            def roll():
                d.move_to(spot)
                d._send("Input.dispatchMouseEvent", {"type": "mouseWheel", "deltaX": 0, "deltaY": down} | spot)
            return roll
        if name:
            end["names"].append(name)
        return {"单击": lambda: d.click_at(spot, hold=TAP_SECONDS),
                "双击": lambda: d.click_at(spot, hold=TAP_SECONDS, times=2),
                "右键": lambda: (d.js(_NO_MENU_JS), d.click_at(spot, "right", TAP_SECONDS)),
                "长按": lambda: d.click_at(spot, hold=LONG_PRESS_SECONDS), "移上去": lambda: d.move_to(spot)}[rest[1]]

    def _striking(self, d: "Driver", keys: list[dict], text: str, hold: float) -> Callable[[], None]:
        """往光标所在的地方打 text，再照顺序按 keys（keys.key 写好的），每个按住 hold 秒。"""
        self._not_x(d)
        focus = d.js(controls.FOCUS_JS)
        if focus == "secret" and (text or any("text" in k and k["key"] != "Enter" for k in keys)):
            raise ToolError("光标在密码或银行卡的框里，不能打字，没敲。")
        if text and focus == "frame":
            raise ToolError("光标在嵌进来的另一个网页里，看不出是什么框，没打字；按键可以。")
        if text and focus != "field":
            raise ToolError("光标没在能写字的地方，没打字；要先点一下那个框。")

        def strike():
            d.type(text)
            for k in keys:
                d.strike(k, max(hold, TAP_SECONDS))
        return strike

    def _not_x(self, d: "Driver") -> None:
        if x.is_x(d.url()):
            raise ToolError("X 上动手只走「点赞」「评论」这几样专门的，没动。")

    def _aim(self, d: "Driver", at: shots.Spot) -> tuple[dict, str]:
        """那一点在窗口里的像素位置，和那里写着什么。X 上不动，人机验证不碰。"""
        self._not_x(d)
        size = d.js(_WINDOW_JS)
        spot = {"x": round(min(at[0] * size["w"], size["w"] - 1), 1), "y": round(min(at[1] * size["h"], size["h"] - 1), 1)}
        found = d.js(_AT_JS.replace("AT_X", str(spot["x"])).replace("AT_Y", str(spot["y"]))) or {}
        if found.get("robot"):
            raise ToolError("那里是人机验证，不点。")
        return spot, str(found.get("name") or "")

    def _carry(self, d: "Driver", a: dict, b: dict) -> None:
        """按住拖过去再松开。网页自己的拖放（draggable）浏览器会当成拖文件那样交给桌面，这里截下来直接送到终点。"""
        self._carried = None
        d._send("Input.setInterceptDrags", {"enabled": True})
        try:
            d.move_to(a)
            d.button("mousePressed", a)
            try:
                for i in range(1, DRAG_STEPS + 1):
                    time.sleep(remaining(TAP_SECONDS / 2))
                    d.move_to({axis: a[axis] + (b[axis] - a[axis]) * i / DRAG_STEPS for axis in a}, holding=True)
                    if self._carried is not None:
                        break
                time.sleep(remaining(TAP_SECONDS * 2))  # 停一下再松手，不然有的页会当成甩出去
                if self._carried is not None:
                    for kind in ("dragEnter", "dragOver", "drop"):
                        d._send("Input.dispatchDragEvent", {"type": kind, "data": self._carried} | b)
            finally:
                d.button("mouseReleased", b)
        finally:
            d._send("Input.setInterceptDrags", {"enabled": False})

    def _acted(self, d: "Driver", doing: str, act: Callable[[], Any], accept: bool, before: str | None = None,
               quiet: float = PRESS_QUIET_SECONDS,
               picture: Callable[[], shots.Spot | None] | None = None) -> dict[str, Any]:
        """动一下，等页面停下来，再读一遍；picture（交回鼠标在哪）：另带现在的截图（shot）。动了以后才出的错说不准做没做成（Unsure）。
        弹出新标签页的，搬到她那一页上打开（下一步开始时别的标签页都会关掉）。"""
        old = set(_lines(d.js(_WORDS_JS) if before is None else before))
        url, tabs = d.url(), self._others()
        self._accept, self._asked = accept, []
        try:
            act()
            news = _watch(d, old, url, quiet)
            opened = {i: u for i, u in self._others().items() if i not in tabs}
            for tab_id in opened:
                self._close(tab_id)
            if opened:
                d.goto(list(opened.values())[-1])
            page = _read(d._send, _WHOLE_JS)
            if picture:
                page["shot"] = _shot(d._send, picture() if page.get("url") == url else None)
        except ToolError as e:
            raise Unsure(f"{doing}后没等到页面的回音，原因：{e}；可能已经做了，需要先「看一眼」再看要不要重来。") from e
        finally:
            self._accept = False
        return page | {"news": news if page.get("url") == url else [], "asked": list(self._asked),
                       "accepted": accept}

    def _others(self) -> dict[str, str]:
        """除了她那一页和空白页，还开着哪些页（编号 → 网址）。"""
        try:
            tabs = self._http.get(f"{self._endpoint}/json/list", timeout=remaining(CALL_TIMEOUT_SECONDS)).json()
        except (httpx.HTTPError, ValueError) as e:
            raise ToolError(f"浏览器没响应：{type(e).__name__} {e}") from e
        return {t["id"]: t["url"] for t in tabs
                if t.get("type") == "page" and t.get("id") not in (self._tab, self._park)
                and str(t.get("url") or "").startswith("http")}

    @contextmanager
    def driving(self):
        """在自己正看着的那一页上动手：交出它的 Driver（也拿锁），做完照旧把空白页换到前面。"""
        with self._session() as send:
            yield Driver(send)

    @contextmanager
    def scratch(self):
        """另开一页动手：拿锁，开一张新页，交出它的 Driver；做完关掉这一页，把空白页换回前面。
        正看着的那一页不动（X 发帖、删推在这上面做，油管插件的动手也在这上面做）。"""
        with _driving():
            try:
                tab = self._new("about:blank")
                url = tab["webSocketDebuggerUrl"]
            except (httpx.HTTPError, ValueError, KeyError) as e:
                raise ToolError(f"浏览器没响应：{type(e).__name__} {e}") from e
            try:
                with self._connected(url) as send:
                    yield Driver(send)
            finally:
                self._close(tab.get("id"))
                self._park_front()

    # ---- 连接 ----

    def _target(self) -> str:
        """找到自己那个标签页的调试地址，把它换到前面；它和占位的空白页没有就各开一个，别的标签页关掉。"""
        try:
            tabs = [t for t in self._http.get(f"{self._endpoint}/json/list",
                                              timeout=remaining(CALL_TIMEOUT_SECONDS)).json()
                    if t.get("type") == "page"]
            park = next((t for t in tabs if t.get("url") == PARKED and t["id"] != self._tab), None)
            mine = (next((t for t in tabs if t["id"] == self._tab), None)
                    or next((t for t in tabs if t is not park), None) or self._new("about:blank"))
            park = park or self._new(PARKED)
            for t in tabs:
                if t["id"] not in (mine["id"], park["id"]):
                    self._http.get(f"{self._endpoint}/json/close/{t['id']}", timeout=remaining(CALL_TIMEOUT_SECONDS))
            self._http.get(f"{self._endpoint}/json/activate/{mine['id']}", timeout=remaining(CALL_TIMEOUT_SECONDS))
        except (httpx.HTTPError, ValueError, KeyError) as e:
            raise ToolError(f"浏览器没响应：{type(e).__name__} {e}") from e
        self._tab, self._park = mine["id"], park["id"]
        return mine["webSocketDebuggerUrl"]

    def _new(self, url: str) -> dict:
        return self._http.put(f"{self._endpoint}/json/new?{quote(url, safe=':')}",
                              timeout=remaining(CALL_TIMEOUT_SECONDS)).json()

    def _step_aside(self) -> None:
        """把空白页换到前面，它那一页藏到后面歇着。换不成就算了，下一步做完还会再换。"""
        try:
            self._http.get(f"{self._endpoint}/json/activate/{self._park}", timeout=PARK_TIMEOUT_SECONDS)
        except httpx.HTTPError:
            pass

    def _close(self, tab_id: str | None) -> None:
        """关掉另开的那一页。和换空白页一样不算进总时限：超时的那一步也要关。"""
        try:
            self._http.get(f"{self._endpoint}/json/close/{tab_id}", timeout=PARK_TIMEOUT_SECONDS)
        except httpx.HTTPError:
            pass

    def _park_front(self) -> None:
        """另开的页关掉以后把空白页换回前面。别的插件的 Chromium 不认得哪张是空白页：按地址找，没有就开一张。"""
        try:
            tabs = self._http.get(f"{self._endpoint}/json/list", timeout=PARK_TIMEOUT_SECONDS).json()
            park = next((t for t in tabs if t.get("type") == "page" and t.get("url") == PARKED), None)
            if park is None:
                self._http.put(f"{self._endpoint}/json/new?{quote(PARKED, safe=':')}", timeout=PARK_TIMEOUT_SECONDS)
            else:
                self._http.get(f"{self._endpoint}/json/activate/{park['id']}", timeout=PARK_TIMEOUT_SECONDS)
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            pass

    @contextmanager
    def _session(self):
        with _driving():
            url = self._target()
            try:
                with self._connected(url) as send:
                    yield send
            finally:
                self._step_aside()

    @contextmanager
    def _connected(self, url: str):
        try:
            ws = connect(url, max_size=MAX_MESSAGE_BYTES, open_timeout=remaining(CALL_TIMEOUT_SECONDS))
        except (OSError, WebSocketException) as e:
            raise ToolError(f"连不上浏览器：{type(e).__name__} {e}") from e
        with ws:
            counter = iter(range(1, 1 << 30))

            def send(method: str, params: dict) -> dict:
                n = next(counter)
                deadline = time.monotonic() + remaining(CALL_TIMEOUT_SECONDS)
                try:
                    ws.send(json.dumps({"id": n, "method": method, "params": params}))
                except (OSError, WebSocketException) as e:
                    raise ToolError(f"浏览器断开了（{method}）：{type(e).__name__}") from e
                while True:
                    left = deadline - time.monotonic()
                    if left <= 0:
                        raise ToolError(f"浏览器卡住了（{method}）")
                    try:
                        msg = json.loads(ws.recv(timeout=left))
                        if msg.get("method") == "Page.javascriptDialogOpening":
                            # 网页弹的对话框会卡住页面：马上答掉
                            if (msg.get("params") or {}).get("type") != "beforeunload":
                                self._asked.append(str((msg.get("params") or {}).get("message") or ""))
                            ws.send(json.dumps({"id": next(counter), "method": "Page.handleJavaScriptDialog",
                                                "params": {"accept": _dialog_answer(msg, self._accept)}}))
                        elif msg.get("method") == "Input.dragIntercepted":
                            self._carried = (msg.get("params") or {}).get("data")
                    except TimeoutError as e:
                        raise ToolError(f"浏览器卡住了（{method}）") from e
                    except (OSError, ValueError, WebSocketException) as e:
                        raise ToolError(f"浏览器断开了（{method}）：{type(e).__name__}") from e
                    if msg.get("id") == n:
                        if "error" in msg:
                            raise ToolError(f"浏览器拒绝了 {method}：{msg['error'].get('message')}")
                        return msg.get("result", {})

            send("Page.enable", {})
            send("Page.setDownloadBehavior", {"behavior": "deny"})
            yield send


def _dialog_answer(event: dict, accept: bool = False) -> bool:
    """网页弹的对话框怎么答：离开页面时问"要离开吗"的（beforeunload）放行，别的（alert、confirm、prompt）
    照 accept：她这一步说了要确认才点确定，不然取消。"""
    return accept or (event.get("params") or {}).get("type") == "beforeunload"


@contextmanager
def _driving():
    """同一时刻只有一个插件在驾驶 chromium：拿 LOCK_FILE 上的 fcntl 锁（跨进程）。别的插件占着就等，
    最多等 LOCK_WAIT_SECONDS（不超过总时限），等不到照实说、什么都不碰。Windows 上没有 fcntl，不锁。"""
    if fcntl is None:
        yield
        return
    with open(LOCK_FILE, "a") as f:
        deadline = time.monotonic() + remaining(LOCK_WAIT_SECONDS)
        while True:
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise ToolError("浏览器正被另一个插件用着，等了一会儿还没轮到，这一步没做") from None
                time.sleep(max(0.0, min(POLL_SECONDS, deadline - time.monotonic())))
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


class Driver:
    """在一次连接里驾驶那一页：读、等、点、打字、按键、传图。点和打字都是真的鼠标、键盘事件。"""

    def __init__(self, send):
        self._send = send

    def js(self, expression: str, failed: str = "页面上的脚本出错了") -> Any:
        """跑一段脚本，交回它的值。脚本抛错就报错，开头是 failed。"""
        r = self._send("Runtime.evaluate", {"expression": expression, "returnByValue": True})
        if r.get("exceptionDetails"):
            raise ToolError(f"{failed}：{str(r['exceptionDetails'].get('text') or '')[:200]}")
        return r.get("result", {}).get("value")

    def url(self) -> str:
        return str(self.js("location.href") or "")

    def exists(self, sel: str) -> bool:
        return bool(self.js(_on(sel, "!!el")))

    def text(self, sel: str) -> str:
        """第一个 sel 上的字（输入框是它的值）；没有交回空。"""
        return str(self.js(_on(sel, "el ? (typeof el.value === 'string' ? el.value : el.innerText) || '' : ''"))
                   or "")

    def href(self, sel: str) -> str:
        return str(self.js(_on(sel, "el ? el.href || el.getAttribute('href') || '' : ''")) or "")

    def poll(self, check: str | Callable[[], Any], seconds: float) -> bool:
        """隔一会儿看一次 check（一段脚本，或者一个函数），成立了交回 True；
        等满 seconds（不超过总时限）还不成立，交回 False。"""
        test = check if callable(check) else (lambda: self.js(check))
        deadline = time.monotonic() + remaining(seconds)
        while True:
            if test():
                return True
            if time.monotonic() >= deadline:
                return False
            time.sleep(max(0.0, min(POLL_SECONDS, deadline - time.monotonic())))

    def goto(self, url: str) -> None:
        """在这一页上打开一个网址，等它加载完。"""
        r = self._send("Page.navigate", {"url": url})
        if r.get("errorText"):
            raise ToolError(f"打不开 {url}：{r['errorText']}")
        _wait_loaded(self._send)

    def click(self, sel: str) -> None:
        """点第一个 sel：滚到窗口正中，看中心那一点上有没有别的东西挡着，再在那一点上真的按下、松开鼠标。
        一直被挡住就照实说挡住它的是什么，不点。"""
        self.click_at(self.spot(_spot_js(sel), f"要点的那一个（{sel}）"))

    def spot(self, script: str, what: str) -> dict:
        """要点的那一点在哪（script 是 _spot_js / _spot_of 写的）。菜单、弹窗是一点点展开的，里面的东西先在页面里、
        后露出来，所以被挡住时等一会儿再看。找不到、一直挡着照实说。"""
        spot = None

        def settled() -> bool:
            nonlocal spot
            spot = self.js(script)
            return not (isinstance(spot, dict) and spot.get("cover"))

        self.poll(settled, COVER_WAIT_SECONDS)
        if not isinstance(spot, dict):
            raise ToolError(f"页面上找不到{what}")
        if spot.get("cover"):
            raise ToolError(f"{what}被挡住了，挡在上面的是：{spot['cover']}")
        return {"x": spot["x"], "y": spot["y"]}

    def click_at(self, at: dict, button: str = "left", hold: float = 0, times: int = 1) -> None:
        self.move_to(at)
        for count in range(1, times + 1):
            self.button("mousePressed", at, button, count)
            time.sleep(hold)
            self.button("mouseReleased", at, button, count)

    def move_to(self, at: dict, holding: bool = False) -> None:
        """鼠标挪到 at；holding：左键正按着。"""
        self._send("Input.dispatchMouseEvent",
                   {"type": "mouseMoved"} | ({"button": "left", "buttons": 1} if holding else {}) | at)

    def button(self, kind: str, at: dict, button: str = "left", count: int = 1) -> None:
        self._send("Input.dispatchMouseEvent", {"type": kind, "button": button, "clickCount": count} | at)

    def type(self, text: str) -> None:
        """往有焦点的地方打字：一行一行插进去，行与行之间按回车。"""
        for i, line in enumerate(text.split("\n")):
            if i:
                self.key("Enter")
            if line:
                self._send("Input.insertText", {"text": line})

    def key(self, name: str) -> None:
        """按一下键（Enter、Escape……，见 keys.py）。"""
        self.strike(key_of(name))

    def strike(self, k: dict, hold: float = 0) -> None:
        """按下一个键（keys.key 写好的），按住 hold 秒再松开。Enter 带着字才换得了行，没有字的是 rawKeyDown。"""
        self._send("Input.dispatchKeyEvent", {"type": "keyDown" if "text" in k else "rawKeyDown"} | k)
        time.sleep(hold)
        self._send("Input.dispatchKeyEvent", {"type": "keyUp"} | {f: v for f, v in k.items() if f != "text"})

    def upload(self, sel: str, path) -> None:
        """把这边的一个文件交给第一个 sel（选文件的那个 input）。"""
        root = self._send("DOM.getDocument", {"depth": 0})["root"]["nodeId"]
        node = self._send("DOM.querySelector", {"nodeId": root, "selector": sel}).get("nodeId")
        if not node:
            raise ToolError(f"页面上找不到传文件的地方（{sel}）")
        self._send("DOM.setFileInputFiles", {"files": [str(path)], "nodeId": node})


def _held(d: Driver, k: int, name: str) -> dict:
    """记着的第 k 个现在的样子。页面换了、它没了，或者写的字变了（数字不算），都不动手。"""
    now = next((c for c in d.js(controls.LIST_JS) or [] if c.get("k") == k), None)
    if now is None:
        raise ToolError(f"「{name}」已经不在这一页上了，什么都没动，需要先「看一眼」现在的样子。")
    said = controls.name(now)
    if re.sub(r"\d+", "", said) != re.sub(r"\d+", "", name):
        raise ToolError(f"「{name}」现在写的变成了「{said}」，什么都没动，需要先「看一眼」现在的样子。")
    return now


def _lines(text: Any) -> list[str]:
    return [line for line in (" ".join(x.split()) for x in str(text or "").splitlines()) if line]


def _watch(d: Driver, old: set[str], url: str, quiet: float) -> list[str]:
    """动了一下以后等页面停下来，交回这期间冒出来的字。至少等 PRESS_SETTLE_SECONDS，一直没有新的字等满 quiet，
    最多等 PRESS_WAIT_SECONDS。边等边记：有的提示闪一下就没了。停没停只看字、不看数字，只有数字的行也不记：
    价格、倒计时一直在跳；只差数字的留最后一次的。
    换了一页就等它加载完。"""
    news: dict[str, str] = {}
    start, last = time.monotonic(), None
    while True:
        time.sleep(remaining(POLL_SECONDS))
        waited = time.monotonic() - start
        try:
            if d.url() != url:
                _wait_loaded(d._send)
                return []
            words = _lines(d.js(_WORDS_JS))
        except TimeUp:
            raise
        except ToolError:  # 正在换页，脚本没处跑：接着等，等到头还这样就照实报
            if waited >= PRESS_WAIT_SECONDS:
                raise
            continue
        for line in words:
            if line not in old and _LETTERS.search(line):
                key = re.sub(r"\d+", "0", line)
                news.pop(key, None)
                news[key] = line
        now = [re.sub(r"\d+", "0", line) for line in words]
        if waited >= PRESS_WAIT_SECONDS or (now == last and waited >= (PRESS_SETTLE_SECONDS if news else quiet)):
            return list(news.values())
        last = now


def _read(send, script: str = _PAGE_JS) -> dict[str, Any]:
    """读当前这一页。X 上先等推显示出来，等不到照读，标上 ready=False。script：往下滚以后读用 _SCROLLED_JS，要整页用 _WHOLE_JS。"""
    d = Driver(send)
    ready = d.poll(x.READY_JS, READY_SECONDS)
    page = d.js(script, failed="这一页读不出来")
    if not isinstance(page, dict):
        raise ToolError("这一页读不出来")
    if not ready:
        page["ready"] = False
    return page


def _shot(send, mouse: shots.Spot | None, area: shots.Area = shots.WHOLE) -> bytes:
    """眼前这一屏的截图，画上鼠标在哪；area 不是整屏的放大那一块。"""
    return shots.picture(base64.b64decode(send("Page.captureScreenshot", {"format": "png"})["data"]), mouse, area)


def _scroll(send) -> dict[str, Any]:
    """在窗口正中发一下真的滚轮（一屏的 SCROLL_SCREEN），等页面变了、又停下来（最多 SCROLL_WAIT_SECONDS），
    再读一遍。都在这一次连接里做完：做完这一步那一页就藏到后面，藏着的页不加载新内容。"""
    d = Driver(send)
    before = d.js(_WHERE_JS) or {}
    w, h = before.get("w") or 800, before.get("h") or 600
    send("Input.dispatchMouseEvent", {"type": "mouseWheel", "x": round(w / 2), "y": round(h / 2),
                                      "deltaX": 0, "deltaY": round(h * SCROLL_SCREEN)})
    deadline = time.monotonic() + remaining(SCROLL_WAIT_SECONDS)
    last, changed = before, False
    while time.monotonic() < deadline:
        time.sleep(max(0.0, min(POLL_SECONDS, deadline - time.monotonic())))
        now = d.js(_WHERE_JS) or {}
        settled = changed and now.get("sig") == last.get("sig")
        changed = changed or now.get("sig") != before.get("sig")
        last = now
        if settled:
            break
    page = _read(send, _SCROLLED_JS)  # 链接和图先取没滚过去的
    page["moved"] = last.get("top") != before.get("top")
    return page


def _wait_loaded(send) -> None:
    deadline = time.monotonic() + remaining(NAV_TIMEOUT_SECONDS)
    while time.monotonic() < deadline:
        r = send("Runtime.evaluate", {"expression": "document.readyState", "returnByValue": True})
        if r.get("result", {}).get("value") == "complete":
            break
        time.sleep(POLL_SECONDS)
    # 加载超时也照样往下读：读到多少算多少（总时限到了就由 remaining 报错）
    time.sleep(remaining(SETTLE_SECONDS))
