"""会话：事件表的视图。

最近一条 session_start 以后的 stimulus / turn / tool_result 折叠成 API 格式的 messages。
tool_result 带图的（images：身体图片目录里的引用），tool 消息多一个 images 字段，调模型前由身体换成 content parts
（dfy/tools/external.py 的 api_message）；视图里只有引用，没有字节。
forget 只有旧档案里有：早先"满了就遗忘最早的工具结果"，现在由强制休息取代（设计文档第 7 节），照旧折叠。
重启后从状态快照接上或从头折叠；视图不可变，每条事件生成一份新的，旧的不受影响（逐条 apply 和从头 fold 一致）。
前后几版共用同一份 messages，各自只看得见自己那段前缀，接一条不用整份复制（_Shared）。
"""

from collections.abc import Mapping
from types import MappingProxyType

from . import events as ev

FORGOTTEN = "（这段细节记不清了）"  # 被遗忘的工具结果换成这句
FORGOTTEN_IMAGE = "\n（这张图看过了，细节记不清了）"  # 分批卸掉的旧图换成这句（与 external.api_message 同一写法）
BLOCKED_CONTENT = "（刚才那段画面或文字过不了审核，没留在脑子里。）"  # 触发模型内容审核的 user/tool 消息换成这句


class _Shared:
    """前后几版视图共用的一份 messages：只往后加，每版只看得见自己那段前缀（SessionView._n）。
    每条事件都整份复制 messages / calls，从头折叠一段长会话就是平方的；在旧的一版上再加（分了叉：回滚过、
    拿旧状态接着折）、改前面的（forget）才复制。旧的那版照样不变，apply 仍是纯函数（同 state.SeenKeys）。"""

    __slots__ = ("messages", "calls")

    def __init__(self, messages: list[dict] | None = None, calls: dict[str, list[int]] | None = None):
        self.messages = messages if messages is not None else []
        self.calls = calls if calls is not None else {}  # call_id → 结果在 messages 里的下标（同一个编号来过几次都记着）

    def prefix(self, n: int) -> "_Shared":
        """前 n 条的一份自己的拷贝。"""
        calls = {k: kept for k, ix in self.calls.items() if (kept := [i for i in ix if i < n])}
        return _Shared(self.messages[:n], calls)


class SessionView:
    """会话视图：seq 是 session_start 的 seq，system 是开始时冻结的系统提示全文；messages 是 API 格式
    （每条 dict 生成后不再改，遗忘时换一条新的），calls 是 call_id → 结果在 messages 里的下标。不可变。"""

    __slots__ = ("seq", "system", "_shared", "_n", "_messages")

    def __init__(self, seq: int, system: str, _shared: _Shared | None = None, _n: int = 0):
        self.seq = seq
        self.system = system
        self._shared = _shared if _shared is not None else _Shared()
        self._n = _n
        self._messages: tuple[dict, ...] | None = None  # messages 第一次用到时才拼成 tuple

    @classmethod
    def from_messages(cls, seq: int, system: str, messages: list[dict]) -> "SessionView":
        """快照只存这一版可见的消息，重建工具结果索引，不带回滚过的后缀。"""
        view = cls(seq, system)
        for message in messages:
            view = _push(view, message, message["tool_call_id"] if message["role"] == "tool" else None)
        return view

    @property
    def messages(self) -> tuple[dict, ...]:
        if self._messages is None:
            self._messages = tuple(self._shared.messages[:self._n])
        return self._messages

    @property
    def calls(self) -> Mapping[str, int]:
        return MappingProxyType({k: i for k in self._shared.calls if (i := self._call(k)) is not None})

    def _call(self, call_id: str) -> int | None:
        """这一版里这个调用的结果在第几条（同一个编号来过几次取最后一次）；还没有结果为 None。"""
        seen = [i for i in self._shared.calls.get(call_id, ()) if i < self._n]
        return seen[-1] if seen else None

    def __eq__(self, other) -> bool:
        if not isinstance(other, SessionView):
            return NotImplemented
        return (self.seq, self.system, self.messages, dict(self.calls)) == \
            (other.seq, other.system, other.messages, dict(other.calls))

    __hash__ = None  # 和原来的 dataclass 一样：里面是 dict，不可哈希

    def __repr__(self) -> str:
        return f"SessionView(seq={self.seq!r}, messages={len(self.messages)} 条)"


def apply_session(v: SessionView | None, e: ev.Event) -> SessionView | None:
    """session_start 开新一段（上一段没结束也丢掉）；stimulus → user；turn → assistant（带 reasoning_content、
    tool_calls）；tool_result → tool；forget 把指定结果换成 FORGOTTEN；session_end → None。别的事件不动。"""
    p = e.payload
    if e.kind == ev.SESSION_START:
        return SessionView(e.seq, p["system"])
    if v is None:
        return None  # 会话外的刺激、结果（比如旧档案里没有会话）不折
    match e.kind:
        case ev.STIMULUS:
            m = {"role": "user", "content": p["text"]}
            if p.get("images"):  # 窥屏攒下的截图（11-07），和带图的工具结果同样按引用拼
                m["images"] = [dict(x) for x in p["images"]]
            return _push(v, m)
        case ev.TURN:
            m = {"role": "assistant", "content": p.get("content", ""), "reasoning_content": p.get("reasoning", "")}
            if p.get("tool_calls"):
                # 深拷贝一层：tool_calls 里的 dict 来自事件 payload，不跟着别人改
                m["tool_calls"] = [_copy_call(c) for c in p["tool_calls"]]
            return _push(v, m)
        case ev.TOOL_RESULT:
            m = {"role": "tool", "tool_call_id": p["call_id"], "content": p["content"]}
            if p.get("images"):
                m["images"] = [dict(x) for x in p["images"]]
            return _push(v, m, p["call_id"])
        case ev.FORGET:
            shared = v._shared.prefix(v._n)  # 改的是前面的：抄一份自己的
            for call_id in p.get("call_ids", ()):
                i = v._call(call_id)
                if i is not None:
                    # 记不清了：图也一起忘掉
                    shared.messages[i] = {k: x for k, x in shared.messages[i].items() if k != "images"} \
                        | {"content": FORGOTTEN}
            before = p.get("images_before")
            if isinstance(before, int) and before > 0:
                for i in range(min(before, v._n)):
                    m = shared.messages[i]
                    if "images" in m:
                        note = "".join(FORGOTTEN_IMAGE for _ in m["images"])
                        shared.messages[i] = {k: x for k, x in m.items() if k != "images"} | {"content": m["content"] + note}
            indices = p.get("indices")
            if isinstance(indices, list) and indices:
                for i in indices:
                    if isinstance(i, int) and 0 <= i < v._n:
                        m = shared.messages[i]
                        if m.get("role") in ("user", "tool"):
                            shared.messages[i] = {k: x for k, x in m.items() if k != "images"} | {"content": BLOCKED_CONTENT}
            return SessionView(v.seq, v.system, shared, v._n)
        case ev.SESSION_END:
            return None
    return v


def dangling(v: SessionView) -> list[dict]:
    """最后一条 assistant 里还没结果的工具调用（重启时补"断片了，没做完"）。"""
    last = next((m for m in reversed(v.messages) if m["role"] == "assistant"), None)
    if last is None:
        return []
    return [c for c in last.get("tool_calls", ()) if v._call(c["id"]) is None]


def _push(v: SessionView, m: dict, call_id: str | None = None) -> SessionView:
    """接上一条。这一版是最新的就接着往共用的那份里加，不然（分了叉）先抄一份前缀。"""
    shared = v._shared if len(v._shared.messages) == v._n else v._shared.prefix(v._n)
    if call_id is not None:
        shared.calls.setdefault(call_id, []).append(v._n)
    shared.messages.append(m)
    return SessionView(v.seq, v.system, shared, v._n + 1)


def _copy_call(c: dict) -> dict:
    c = dict(c)
    if isinstance(c.get("function"), dict):
        c["function"] = dict(c["function"])
    return c
