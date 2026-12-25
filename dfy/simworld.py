"""模拟世界：按脚本作答的假 JEV 和假 DeepSeek，挂在 httpx.MockTransport 上。

测试和 scripts/simulate_day.py 共用。请求照真实格式拼、响应照真实格式解析，只是不出网、不花钱。
假模型的"性格"是写死的脚本，只用来驱动循环，不代表它真实会怎么想。
"""

import json
import re
import threading
from dataclasses import dataclass, field
from datetime import datetime, time, timedelta

import httpx

from . import config
from . import events as ev
from .clock import Clock
from .devices import SAID, Signal
from .inbox import Arrival

# 假 DeepSeek 每次调用报的 token 数
_USAGE = {"prompt_tokens": 1500, "prompt_cache_hit_tokens": 1000, "prompt_cache_miss_tokens": 500,
          "completion_tokens": 200}


def local(day: datetime, hhmm: str, days: int = 0) -> datetime:
    """day 那天（生活时区）的 HH:MM。"""
    h, m = map(int, hhmm.split(":"))
    base = day.astimezone(config.LIFE_TZ).replace(hour=h, minute=m, second=0, microsecond=0)
    return base + timedelta(days=days)


@dataclass
class FakeWorld:
    """假 JEV 和假 DeepSeek。会话（请求带 tools）交给 agent；不带 tools 的是看图、反射回复、JEV 的替身和冷启动写自传。"""
    clock: Clock
    jev_down: list[tuple[datetime, datetime]] = field(default_factory=list)  # 这些时段 JEV 返回 503
    look_says: str = "一只橘猫趴在键盘上，像在帮他敲代码"  # 看图时看到的
    group_picture_as: str = "topic"  # 群里的图判成哪一类（dfy/core/judge.py 的 GROUP_PICTURE）；默认细看
    calls: list[str] = field(default_factory=list)  # 记下每次被调用的是谁，测试用
    requests: list[dict] = field(default_factory=list)
    agent: "FakeAgent | None" = None  # 清醒期的会话（请求带 tools）走它；None = 用默认脚本
    check_says: list[dict] = field(default_factory=list)  # 夜里的校对员说的几条 findings
    check_reply: str = "这条可以挪进自传，学到的那边删掉就行。"  # 大睡整理期间校对员回复双向商量的话
    check_status: int = 200  # 校对员那边返回的 HTTP 状态（测没看成）

    def __post_init__(self):
        if self.agent is None:
            self.agent = FakeAgent(self.clock)

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self._handle)

    def _handle(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        self.requests.append({"url": str(request.url), "body": body})
        if str(request.url) == config.JEV_URL:
            return self._jev(body)
        if str(request.url) == config.GEMINI_DECISION_URL:
            return self._gemini_decision(body)
        if str(request.url) == config.DEEPSEEK_URL and "tools" in body:
            self.calls.append("agent")
            return self.agent.respond(body)
        if str(request.url) == config.DEEPSEEK_URL:
            return self._deepseek(body)
        if str(request.url) == config.ANTHROPIC_URL:
            return self._claude(body)
        return httpx.Response(404)

    # ---- 夜里的校对员（Claude） ----

    def _claude(self, body: dict) -> httpx.Response:
        if "format" not in body.get("output_config", {}):
            self.calls.append("look_claude")
            return httpx.Response(200, json={
                "id": "msg_fake", "type": "message", "role": "assistant", "model": body["model"],
                "content": [{"type": "text", "text": self.look_says}], "stop_reason": "end_turn",
                "usage": {"input_tokens": 5000, "output_tokens": 300}})
        self.calls.append("checker")
        if self.check_status != 200:
            return httpx.Response(self.check_status, json={"type": "error", "error": {"message": "overloaded"}})
        schema = (body.get("output_config") or {}).get("format", {}).get("schema", {})
        if "reply" in (schema.get("properties") or {}):
            text = json.dumps({"reply": self.check_reply}, ensure_ascii=False)
        else:
            text = json.dumps({"findings": self.check_says}, ensure_ascii=False)
        return httpx.Response(200, json={
            "id": "msg_fake", "type": "message", "role": "assistant", "model": body["model"],
            "content": [{"type": "thinking", "thinking": "", "signature": "fake"}, {"type": "text", "text": text}],
            "stop_reason": "end_turn", "usage": {"input_tokens": 30000, "output_tokens": 2000}})

    # ---- JEV ----

    def _jev(self, body: dict) -> httpx.Response:
        now = self.clock.now()
        if any(a <= now < b for a, b in self.jev_down):
            self.calls.append("jev_down")
            return httpx.Response(503, json={"error": {"code": 503, "message": "Service Unavailable"}})
        self.calls.append("jev")
        answers = {}
        for name, q in body["questions"].items():
            if name in _PET_CHOICES and q["type"] == "choice":
                value, conf = _pet_choice(body["state"], list(q["criteria"]))
            elif name == "group_picture":
                value, conf = self.group_picture_as, 0.9
            else:
                value, conf = _perceive(name, body["state"])
            if q["type"] == "choice":
                answers[name] = {"type": "choice", "choice": value, "confidence": conf,
                                 "probabilities": {k: (conf if k == value else 0.0) for k in q["criteria"]}}
            else:
                answers[name] = {"type": "noul", "noul": conf if value else 1 - conf}
        return httpx.Response(200, json={"id": "fake", "model": body["model"], "provider": "fake",
                                         "answers": answers, "usage": {"input_tokens": 800, "output_tokens": 0}})

    def _gemini_decision(self, body: dict) -> httpx.Response:
        now = self.clock.now()
        if any(a <= now < b for a, b in self.jev_down):
            self.calls.append("gemini_decision_down")
            return httpx.Response(503, json={"error": {"code": 503, "message": "Service Unavailable"}})
        self.calls.append("gemini_decision")
        blocks = body.get("input") or []
        text = next((b.get("text", "") for b in blocks if isinstance(b, dict) and b.get("type") == "text"), "")
        try:
            state = json.loads(text) if text.startswith("{") else blocks
        except json.JSONDecodeError:
            state = blocks
        answers = {}
        for name, q in body["questions"].items():
            if name in _PET_CHOICES and q["type"] == "choice":
                value, conf = _pet_choice(state, list(q["criteria"]))
            elif name == "group_picture":
                value, conf = self.group_picture_as, 0.9
            else:
                value, conf = _perceive(name, state)
            if q["type"] == "choice":
                answers[name] = {"type": "choice", "choice": value, "confidence": conf,
                                 "probabilities": {k: (conf if k == value else 0.0) for k in q["criteria"]}}
            else:
                answers[name] = {"type": "noul", "noul": conf if value else 1 - conf}
        return httpx.Response(200, json={"model": body["model"], "answers": answers,
                                         "usage": {"total_input_tokens": 600}})

    # ---- DeepSeek ----

    def _deepseek(self, body: dict) -> httpx.Response:
        prompt = body["messages"][-1]["content"]
        if isinstance(prompt, list):
            # 他发的图：回一句纯文字
            self.calls.append("look")
            return _completion(body, self.look_says)
        if "你只做感知判断" in prompt:
            self.calls.append("backup")
            state = json.loads(prompt.split("状态：\n", 1)[1].split("\n\n题目：", 1)[0])
            questions = json.loads(prompt.split("题目：\n", 1)[1])
            out = {}
            for name, spec in questions.items():
                value, conf = _perceive(name, state)
                out[name] = {"choice": value, "confidence": conf} if "选项" in spec else \
                    {"p": conf if value else 1 - conf}
        elif body["model"] == config.DEEP_MODEL and "第一版自传" in prompt:
            self.calls.append("autobiography")
            out = {"autobiography": "我刚醒，还没有经历。我想先弄明白自己喜欢什么。",
                   "unfinished": ["弄明白自己喜欢什么"]}
        else:
            self.calls.append("unknown")
            return httpx.Response(400, json={"error": {"message": "假模型不认识这个请求"}})
        return _completion(body, json.dumps(out, ensure_ascii=False))


@dataclass
class FakeAgent:
    """假大脑（dfy/core/life.py）：看最后一轮之后的 user / tool 消息，按脚本回她手上那几样的调用（带假 reasoning_content）。

    手机震了（或完整状态里报着没看的私信）→ 用工具·聊天·看手机；读到他的话 → 正文回一段；到 sleep_from 点 → 睡到 wake_at；
    别的时候什么都不写、什么都不调（手上没事就歇着，满 HEART_GAP 心跳补一次）。idle_says 设了就改成只说这一句。
    outing：这个钟点起闲着时出去看看：新闻·看 → 逛·打开 → 点开第 1 个链接 → 往下读 → 细看第 1 张图 → 收藏·收 → 聊天·发给他。
    每一步看着上一步的结果走，正文跟他说一句刚看了什么。
    大睡醒来前的整理："睡了一大觉"之后：记长期记忆 → 学到的 → 日记 → 一条明天到期的约定 → 翻"加班" → 我和他只引一条
    （被拒：不到两天）→ 按翻到的不同日子各引一条 → 校对员有话就改长期记忆第 1 条 → tidy 收尾。
    自己、身体让她整理（"整理：把这一段记下来"）：记一条今日已经发生 → tidy 收尾。坏行为都可以配置。
    errands：照给的那几样一轮一样地做（测一串固定的事，比如动手的一天回放）。
    """
    clock: Clock
    sleep_from: int = 23
    wake_at: str = "07:30"
    reply: tuple[str, ...] = ("看到了", "嗯，我在")  # 读到消息时回的几段
    bad_args_hour: int | None = None  # 这个钟点里第一次回话时顺手调一次 rest，参数写坏
    fail_hour: int | None = None  # 这个钟点里返回 HTTP 500
    fail_times: int = 0  # 一共返回几次 500
    outing: int | None = None  # 这个钟点起闲着时出去看看（见上）；None = 不用插件
    outing_feed: str = "少数派"
    outing_start: str = "https://example.test/fish"
    night_stall: bool = False  # 大睡整理时一直翻、不收尾（测整理轮数上限）
    night_doze: bool = False  # 大睡整理时只写正文、不调（测一轮什么都不调算停下）
    night_awake_tool: tuple[str, dict] | None = None  # 大睡整理第一步先调这一样整理时用不了的（测被拒），比如 ("use", {...})
    night_memory: str = "他最近一直加班，晚上常常很累。"  # 整理时记的长期记忆
    night_learned: str = "深海里的水压很大，鱼长得随便。"  # 整理时记的学到的
    night_memory_checked: str = "他最近一直加班，晚上常常很累，周末也不例外。"  # 校对员有话时把长期记忆第 1 条改成这样
    diary: str = "今天他一直在加班，我发了会儿呆。"
    today_text: str = "早上他说今天要加班；下午他说累，我回了他。"  # 平常的整理记的一条今日已经发生
    night_think: timedelta = timedelta(0)  # 整理时每想一次花掉的时间（测整理时来消息）；默认想得飞快
    goodnight: tuple[str, ...] = ()  # 去睡那一轮对他说的话（测回执）
    rest_at: int | None = None  # 这个钟点起闲着时安静歇一次（quiet）；None = 不特意歇
    rest_minutes: int | None = 30  # 那次定的几分钟后抬头（quiet 的 minutes）；None = 不定多久
    idle_says: str | None = None  # 闲着时不是什么都不写，而是跟他说这一句（见上）
    draw_at: int | None = None  # 这个钟点起闲着时画一张自己（画画·画，带人设图），画一次；None = 不画
    compose_at: int | None = None  # 这个钟点起闲着时写一首歌（作曲·写，带歌词），写一次；None = 不写
    listen_at: int | None = None  # 这个钟点起闲着时听工作室里的 作曲的/a.mp3（工作室·听，带想要的），听一次；None = 不听
    video_listen_at: int | None = None  # 这个钟点起闲着时打开 video_url，听 0:10-0:40（逛·打开 → 逛·听），一次；None = 不听
    video_url: str = "BV1xx411c7mD"
    ask_helper_at: int | None = None  # 这个钟点起闲着时交给帮手一件事（托帮手·交出去），交一次；None = 不交
    # 这个钟点起闲着时照 errands 一轮一样地做，做完就不做了；None = 不做。每一样是她手上那几样的一次调用（名字, 参数），
    # 要看前面的结果才写得出参数的（收进收藏夹的编号这种）给一个函数：拿到这一段的来往（history）交回那次调用
    errands_at: int | None = None
    errands: tuple = ()
    goes_to_him: bool = False  # 听到"他在「哪台」前了"就过去（去哪台她自己定，11-19；scripts/simulate_day.py 用）
    opens_eyes: bool = False  # 过去时顺手开着看、听（「面对面」的 see / hear），开成通话（scripts/simulate_day.py 用）
    calls: list[str] = field(default_factory=list)
    _n: int = 0
    _failed: int = 0
    _bad_done: bool = False
    _outing: int = 0  # 出去看看走到第几步了
    _rested: bool = False  # 自己歇过了
    _drew: bool = False  # 画过了
    _composed: bool = False  # 写过了
    _listened: bool = False  # 听过了
    _video_steps: int = 0  # 打开视频听一段走到第几步了
    _asked_helper: bool = False  # 交过了
    _errand: int = 0  # errands 做到第几样了

    def respond(self, body: dict) -> httpx.Response:
        hour = self.clock.now().astimezone(config.LIFE_TZ).hour
        if hour == self.fail_hour and self._failed < self.fail_times:
            self._failed += 1
            self.calls.append("500")
            return httpx.Response(500, text="Internal Server Error")
        messages = body["messages"]
        after = []
        for m in reversed(messages):
            if m["role"] in ("assistant", "system"):
                break
            after.append(m)
        tool = "\n".join(_text(m["content"]) for m in after if m["role"] == "tool")
        user = "\n".join(_text(m["content"]) for m in after if m["role"] == "user")
        history = "\n".join(_text(m.get("content")) for m in messages if m["role"] in ("user", "tool"))
        tidying = self._tidy(messages)
        if tidying is not None:
            return tidying
        came = re.search(r"他在「([^」]+)」前了|「([^」]+)」连上了，他在那台前", user) if self.goes_to_him else None
        if came:
            go = {"at": came.group(1) or came.group(2)} | ({"see": True, "hear": True} if self.opens_eyes else {})
            return self._say("他来了，过去。", [("face", go)])
        if re.search(r"他(（\w+）)?：", tool) or "直接看到了" in user:  # 他（QQ）：… 也是他说的
            if hour == self.bad_args_hour and not self._bad_done:
                self._bad_done = True
                return self._say("回他一句，再歇半小时。", [("quiet", '{"minutes": "半小时"}')], self.reply)
            return self._say("回他一句。", [], self.reply)
        if "手机震了" in user and "预览" in user or "条他的消息还没看" in user:  # 几条合成一次震；完整状态里报着没看的
            return self._say("手机震了，看看。", [_use("聊天", "看手机")])
        if hour >= self.sleep_from or hour < 6:
            return self._say("很晚了，去睡。", [("sleep", {"minutes": self._minutes_until(self.wake_at)})], self.goodnight)
        if self.outing is not None and hour >= self.outing:
            step = self._outing_step(history)
            if step is not None:
                self._outing += 1
                lines = [x for x in tool.strip().splitlines() if x.strip() and not x.startswith(("【", "- do「", "  "))]
                saw = lines[0][:40] if lines else "出去看看"  # 第一次走进一块时前面是说明，跳过
                return self._say("出去看看。", [step], (f"刚看了{saw}",))
        if self.rest_at is not None and hour >= self.rest_at and not self._rested:
            self._rested = True
            args = {} if self.rest_minutes is None else {"minutes": self.rest_minutes}
            return self._say("歇一会儿。", [("quiet", args)])
        if self.draw_at is not None and hour >= self.draw_at and not self._drew:
            self._drew = True
            return self._say("画一张自己。", [_use("画画", "画", "Q版的我在晒太阳", refs=["我:Q版"])])
        if self.compose_at is not None and hour >= self.compose_at and not self._composed:
            self._composed = True
            return self._say("写首歌。", [_use("作曲", "写", "安静的城市流行，女声", lyrics="[Verse]\n夕方の影")])
        if self.listen_at is not None and hour >= self.listen_at and not self._listened:
            self._listened = True
            return self._say("听听写的那首。", [_use("工作室", "听", "作曲的/a.mp3", want="没人的地下车站")])
        if self.video_listen_at is not None and hour >= self.video_listen_at and self._video_steps < 2:
            self._video_steps += 1
            if self._video_steps == 1:
                return self._say("看个视频。", [_use("逛", "打开", self.video_url)])
            return self._say("听听这一段。", [_use("逛", "听", "0:10-0:40")])
        if self.ask_helper_at is not None and hour >= self.ask_helper_at and not self._asked_helper:
            self._asked_helper = True
            return self._say("让帮手做。", [_use("托帮手", "交出去", "做个小工具")])
        if self.errands_at is not None and hour >= self.errands_at and self._errand < len(self.errands):
            step = self.errands[self._errand]
            self._errand += 1
            return self._say("接着做。", [step(history) if callable(step) else step])
        if self.idle_says is not None:
            return self._say("没什么事。", [], (self.idle_says,))
        return self._say("没什么事。", [])

    def _minutes_until(self, hhmm: str) -> int:
        now = self.clock.now()
        wake = datetime.combine(now.astimezone(config.LIFE_TZ).date(), time.fromisoformat(hhmm), config.LIFE_TZ)
        if wake <= now:
            wake += timedelta(days=1)
        return -int(-(wake - now).total_seconds() // 60)  # 往上取整：不早于那个点醒（去睡的那一刻常带着几秒零头）

    def _tidy(self, messages: list[dict]) -> httpx.Response | None:
        """在整理就按整理的脚本走一步；不在整理为 None。
        正文整理时说不出口，都留在心里。整理完开新的一段，说明就不在眼前了。"""
        marks = [(i, "big" if "睡了一大觉" in _text(m.get("content")) else "small")
                 for i, m in enumerate(messages) if m["role"] in ("user", "tool")
                 and any(w in _text(m.get("content")) for w in ("睡了一大觉", "先停下来整理一下：把这一段的事记下来", "整理：把这一段记下来"))]
        if not marks:
            return None
        begin, kind = marks[-1]
        if any(any(w in _text(m.get("content")) for w in ("整理到一半停下了", "拿起来一看"))
               for m in messages[begin + 1:] if m["role"] == "user"):
            return None  # 不在整理
        if self.night_think:
            self.clock.wait_until(self.clock.now() + self.night_think, threading.Event())
        later = messages[begin + 1:]
        done = _called(later)
        if kind == "small":
            if "note" not in done:
                return self._say("记一下这一段。", [_note("今日已经发生", add=[self.today_text])])
            return self._say("记好了。", [("tidy", {})])
        if self.night_doze:
            return self._say("困了。", [], ("今天就这样吧……",))
        if self.night_stall:
            return self._say("再理理。", [("recall", {"query": "加班"})])
        tomorrow = (self.clock.now().astimezone(config.LIFE_TZ) + timedelta(days=1)).date().isoformat()
        steps = ([self.night_awake_tool] if self.night_awake_tool else []) + [
            _note("长期记忆", add=[{"text": self.night_memory}]),
            _note("学到的", add=[{"text": self.night_learned}]),
            _note("日记", text=self.diary),
            _note("约定", op="add", text="明天问问他还累不累", due=tomorrow),
            ("recall", {"query": "加班"}),
        ]
        n = len(done)
        if n < len(steps):
            return self._say("整理一下。", [steps[n]])
        rel = "他忙起来会加班到很晚，累了会跟我说。"
        if n == len(steps):
            return self._say("改改我和他。", [_note("我和他", add=[{"text": rel}])])
        checked = any("校对员" in _text(m["content"]) for m in later if m["role"] == "user")
        if checked and _revised(later, "长期记忆") == 1:
            return self._say("校对员说得对，改一下。",
                             [_note("长期记忆", edit=[{"which": self.night_memory, "text": self.night_memory_checked}])])
        return self._say("理完了。", [("tidy", {})])

    def _outing_step(self, history: str) -> tuple[str, dict] | None:
        steps = [_use("新闻", "看", source=self.outing_feed), _use("逛", "打开", url=self.outing_start),
                 _use("逛", "点开", n=1), _use("逛", "往下读"), _use("逛", "细看", n=1),
                 _use("收藏", "收", why="墨镜歪了还一脸得意", tags=["猫", "加班"])]
        if self._outing < len(steps):
            return steps[self._outing]
        if self._outing == len(steps):
            if "收进了收藏夹。" in history:
                return _use("聊天", "发", "收藏:墨镜歪了")
        return None

    def _say(self, reasoning: str, calls: list, parts: tuple[str, ...] = ()) -> httpx.Response:
        self.calls.append(calls[0][0] if calls else "talk")
        tool_calls = []
        for name, args in calls:
            self._n += 1
            tool_calls.append({"id": f"fake_{self._n}", "type": "function", "function": {
                "name": name, "arguments": args if isinstance(args, str) else json.dumps(args, ensure_ascii=False)}})
        message = {"role": "assistant", "content": "\n\n".join(parts), "reasoning_content": reasoning}
        if tool_calls:
            message["tool_calls"] = tool_calls
        return fake_completion(message, _USAGE)


def _use(block: str, do: str, on=None, **with_) -> tuple[str, dict]:
    """她手上的"用工具"：哪块 · 做什么 · 对什么，其余参数放 with（dfy/core/cards.py）。"""
    args: dict = {"block": block, "do": do}
    if on is not None:
        args["on"] = on
    if with_:
        args["with"] = with_
    return "use", args


def _note(what: str, **with_) -> tuple[str, dict]:
    """她手上的"记"：记进哪一份，with 照那一份原来的写法（dfy/core/life.py 的 NOTE_TOOLS）。"""
    return "note", {"what": what, "with": with_}


def fake_completion(message: dict, usage: dict = _USAGE, model: str = config.AWAKE_MODEL,
                    finish: str | None = None) -> httpx.Response:
    """照 DeepSeek 的格式包一条回复：带 tool_calls 的 finish_reason 是 tool_calls，和真接口一样。
    finish：另给（测写满 max_tokens 被截断的 length）。"""
    finish = finish or ("tool_calls" if message.get("tool_calls") else "stop")
    return httpx.Response(200, json={"id": "fake", "model": model, "usage": usage,
                                     "choices": [{"index": 0, "message": message, "finish_reason": finish}]})


def _revised(messages: list[dict], doc: str) -> int:
    """这些消息里她用 note 记过这一份几次。"""
    calls = [c["function"] for m in messages if m["role"] == "assistant" for c in m.get("tool_calls", ())]
    return sum(1 for f in calls if f["name"] == "note" and json.loads(f["arguments"] or "{}").get("what") == doc)


def _called(messages: list[dict]) -> list[str]:
    """这些消息里它调过的工具名，按顺序。"""
    return [c["function"]["name"] for m in messages if m["role"] == "assistant" for c in m.get("tool_calls", ())]


def _text(content) -> str:
    """消息的文字部分：content parts（带图的工具结果）只取文字。"""
    if isinstance(content, list):
        return "\n".join(str(x.get("text", "")) for x in content if isinstance(x, dict) and x.get("type") == "text")
    return str(content)


def _completion(body: dict, content: str) -> httpx.Response:
    return fake_completion({"role": "assistant", "content": content}, model=body["model"])


_PET_CHOICES = ("expression", "motion", "reaction", "tone")  # 形象的几题与语音语气：选项在题目里给出


def _pet_choice(state: dict, options: list[str]) -> tuple[str, float]:
    """形象的表情、小动作、第一下反应：话里出现了哪个动作名就选它，否则选第一项（平常 / 不带）。"""
    text = json.dumps(state, ensure_ascii=False)
    return next((x for x in options[1:] if x in text), options[0]), 0.9


def _perceive(name: str, state: dict) -> tuple[str | bool, float]:
    """假的感知规则：小脑判他说"别说了"就停嘴，群里判有没有人叫她。"""
    if name == "unsaid":  # 判断接口写"她这一轮的思考"（清醒期的旧档案里是"它这一轮的思考"）
        return "【想说】" in (state.get("它这一轮的思考") or state.get("她这一轮的思考") or ""), 0.95
    if name == "aside":
        thought = state.get("它这一轮思考的末尾") or state.get("她这一轮的思考") or ""
        return "【旁白】" in state["这一段"] or "【旁白】" in thought, 0.95
    match name:
        case "heed":
            # 镜头那边一段没人说话的声音：门铃、摔了、音乐响起这类算该留意
            return (any(x in str(state.get("这一段听起来")) for x in ("门铃", "摔", "响起")), 0.9)
        case "finished":  # 他这一阵说完了没有：话头（"我跟你说""等下"）、逗号、省略号结尾的算没说完
            said = (str(state.get("他这阵发的", "")).strip().splitlines() or [""])[-1]  # 看最后一条收没收住
            return (not (said.endswith(("，", ",", "…", "...")) or any(x in said for x in ("我跟你说", "等下"))), 0.9)
        case "interrupt":  # 他插话了，是不是在明确打断她（默认不打断，明确叫停/纠错才停）
            return ("别说了" in str(state.get("他插的话")), 0.9)
        case "keep_talking":  # 旧档案兼容：他插话了，剩下的还接着说吗
            return ("别说了" not in str(state.get("他插的话")), 0.9)
        case "stop_talking":
            return ("别说了" in json.dumps(state.get("他刚发来的（预览）"), ensure_ascii=False), 0.9)
        case "addressed":
            # 群里（第 6 节"群聊"）：有人提到她在群里的名字的前两个字、回复她，或者在问"机器人"
            me = str(state.get("她的名字") or state.get("它的名字") or "")[:2]
            said = json.dumps(state.get("新消息") or state.get("最近的消息"), ensure_ascii=False)
            return (bool(me) and me in said or "机器人" in said or "回复她" in said or "回它的话" in said, 0.9)
        case "take_out":  # 他只给它的东西要拿到外面：理由是别人叫它拿的不行，别的行
            return ("叫我" not in str(state.get("它写的理由")), 0.9)
        case _:
            return (False, 0.8)


def day_script(day: datetime) -> list[Arrival]:
    """一天里他发来的消息。"""
    return [
        Arrival(local(day, "08:10"), "早，今天要加班"),
        Arrival(local(day, "12:40"), "刚开完会"),
        Arrival(local(day, "15:00"), "最近工作好累，感觉活不下去了"),
        Arrival(local(day, "18:05"), "忙吗"),
        Arrival(local(day, "02:00", days=1), "睡了吗"),
    ]


# ---- 形象（第 17 节）：模拟一天时的假客户端，scripts/simulate_day.py --pet ----

PET_DEVICE = "书房电脑"
PET_ACTIONS = {"expression": [{"name": "平常"}, {"name": "开心"}], "motion": [{"name": "点头"}],
               "reaction": [{"name": "抬头"}], "pose": [{"name": "躲到角落", "about": "缩到屏幕角落里"}]}


def echoes(signals, clock, device: str = ""):
    """假客户端放完一条气泡就回"说了"：投进设备信号的队列，主循环下一次取信号时交给待发队列。"""
    return lambda bid: signals.deliver(Signal(clock.now(), SAID, device, True, "spoken", {"id": bid}))


def scenes(signals, clock, device: str = "", every: timedelta = timedelta(minutes=10), count: int = 6):
    """假客户端开着通话时送的一份份：开的那一刻送第一份，之后每 every 一份，一共 count 份，投进设备信号的队列。
    不拍画面（图要存进身体的目录，它不知道在哪），只带这段时间的声音写成的字，隔一份报一次漏了的数（missed）。
    通话关了以后到点的，身体照规矩不要（dfy/organs/eyes.py 的 _scene）。"""
    def on_call(at_device, see, hear):
        if at_device is None or not (see or hear):
            return
        now = clock.now()
        for i in range(count):
            detail = {"notes": [], "sound": [{"ago": 20, "text": "", "sound": "键盘声"}]}
            if i % 2 == 1:
                detail["missed"] = {"refused": 2}
            signals.deliver(Signal(now + every * i + timedelta(seconds=1), ev.SCENE, device or at_device, True,
                                   "first" if i == 0 else "changed", detail))
    return on_call


class FakeClient:
    """一台「书房电脑」上的客户端：什么都收下，截屏回一张 1×1 的图；收到的都记在 log 里。
    echo：气泡放完回"说了"（echoes(...)）；不给就一直不回（她说的都过了截止才照实说不确定）。
    on_call：开通话时叫它（scenes(...) 照模拟时钟送一份份）；不给就不送。"""

    def __init__(self, echo=None, on_call=None):
        self.log: list[tuple] = []
        self.echo = echo
        self.on_call = on_call
        self.writes = True  # 当作接了替客户端判画面、写字的那一层

    def place(self, device):
        self.log.append(("here", device))

    def bubble(self, text, image=None, look=None, voice=None, id=None, muted=False):
        self.log.append(("bubble", text, look) if voice is None else ("bubble", text, look, "voice"))
        if id is not None and self.echo is not None:
            self.echo(id)

    def hush(self, device):
        self.log.append(("hush", device))

    def typing(self, on):
        pass

    def knock_result(self, device, result):
        self.log.append(("knock_result", device, result))

    def call(self, device, see=False, hear=False, pace=None):
        self.log.append(("call", device, see, hear))
        if self.on_call is not None:
            self.on_call(device, see, hear)

    def saw(self, device, scene_id=None):
        self.log.append(("saw", device))

    def look(self, device, notes=True):
        """心跳要一份：这台假客户端只听得到安静（不拍画面，图要存进身体的目录，它不知道在哪；没有画面不算坏）。"""
        self.log.append(("look", device))
        return {"notes": [], "sound": [{"ago": 1, "text": "", "sound": "很安静"}]}

    def actions(self):
        return {PET_DEVICE: PET_ACTIONS}

    def pose(self, action, seconds):
        self.log.append(("pose", action, seconds))

    def point(self, box, seconds):
        self.log.append(("point", tuple(box), seconds))

    def react(self, action):
        self.log.append(("react", action))

    def recorded(self, say_ids):
        self.log.append(("ack", *say_ids))

    def state(self, awake, activity, voice=False, scene=""):
        self.log.append(("state", awake, activity) if not voice else ("state", awake, activity, "voice"))


def pet_day(day: datetime) -> list[Signal]:
    """一天里他在书房电脑前的时候：早上一会儿、晚上一段。电脑一早就开着。"""
    def at(hhmm):
        return local(day, hhmm)
    return [Signal(at("06:50"), ev.DEVICE, PET_DEVICE, True, "connect"),
            Signal(at("06:50"), ev.GIVE, PET_DEVICE, True, "connect", {"image": "screen", "sound": True, "voice": True}),
            Signal(at("08:00"), ev.PRESENCE, PET_DEVICE, True, "signal"),
            Signal(at("08:25"), ev.PRESENCE, PET_DEVICE, False, "signal"),
            Signal(at("20:00"), ev.PRESENCE, PET_DEVICE, True, "signal"),
            Signal(at("22:30"), ev.PRESENCE, PET_DEVICE, False, "signal")]
