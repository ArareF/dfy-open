"""试号脚本：连它的 QQ（SnowLuma 的 OneBot 11 正向 WebSocket），把接号前
要验的几件事一样一样试出来。不碰档案、不调模型，只打印。在服务器上（compose 里的 qq_probe，连 ws://qq:3001）：

    docker compose --profile qq run --rm qq_probe python scripts/qq_probe.py info
        登的是哪个号、版本、在不在线、几个好友、进了哪些群。
    ... listen [--raw] [--voice-format wav]
        收到什么打什么：私信、群消息逐段说清（图片按链接试着下载，语音调 get_record 转格式、拿到内容就试着听写），
        撤回、戳一戳、正在输入、好友申请等通知照实打（申请不处理）。Ctrl+C 停。
    ... listen --forever
        挂着看稳不稳：断了自己重连，每次连上、断开、在线状态变了都打一行，每小时报一次收到几条（都带"连接"两个字，
        好 grep）；不打消息内容（日志只留 2MB，见 compose 的 short-logs）。收到的图片链接当场试一次，
        过 10 分钟、1 小时、6 小时再各试一次，看多久失效。后台挂几天：
        docker compose --profile qq run -d --name qq-watch qq_probe python scripts/qq_probe.py listen --forever
        之后 docker logs qq-watch 2>&1 | grep 连接
    ... send 他的QQ号 "文字"          /  send --group 群号 "文字"
    ... send-image 他的QQ号 图片路径 [--sticker] [--summary "[动画表情]"]  /  send-image --group 群号 ...
        从本地文件读图转 base64 发出去（绕过 raw 命令行参数长度限制）；加 --sticker 时带 subType=1 与 summary。
    ... history 他的QQ号 [--count 20] [--seq 某条的message_seq]   /  history --group 群号 ...
        历史能翻多远、每条带哪些字段、往前翻用哪个编号。
    ... raw 接口名 '{"参数": 1}'
        调任意接口，看它回什么（比如 set_input_status、set_msg_emoji_like 的参数到底叫什么）。
"""

import argparse
import base64
import json
import os
import sys
import tempfile
import time
import warnings
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo

import httpx
from websockets.exceptions import ConnectionClosed, InvalidStatus
from websockets.sync.client import connect

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
warnings.filterwarnings("ignore", r"connect\(\) must be used as a context manager", DeprecationWarning)
from dfy import config, hear, images, qq_im  # noqa: E402

TZ = ZoneInfo("Asia/Tokyo")
CALL_TIMEOUT = 30  # 等一个接口回话最多多久（秒）
RECV_TICK = 30  # listen 里多久醒一次，看有没有该复查的图片链接
IMAGE_MAX = 20 * 1024 * 1024  # 试下载图片最多读这么多
RECHECK = (600, 3600, 6 * 3600)  # 图片链接过这么久（秒）再试一次
RECHECK_KEEP = 20  # 最多盯这么多条链接
RETRY_MIN, RETRY_MAX = 5, 300  # --forever 断了以后的重连退避（秒）
REPORT_EVERY = 3600  # --forever 多久报一次"连接正常"和收到几条
# OneBot 11 标准里消息事件就有的字段；多出来的（比如 message_seq）打出来，好知道它还给了什么
STANDARD_KEYS = {"time", "self_id", "post_type", "message_type", "sub_type", "message_id", "user_id", "group_id",
                 "message", "raw_message", "font", "sender", "anonymous", "message_format"}


def log(msg: str) -> None:
    print(f"{datetime.now(TZ):%m-%d %H:%M:%S} {msg}", flush=True)


def cut(s, n: int = 60) -> str:
    s = str(s).replace("\n", "⏎")
    return s if len(s) <= n else s[:n] + f"…（共 {len(s)} 字）"


def brief(value) -> str:
    """接口返回的东西打出来时，长串（base64、链接）只给长度和开头。"""
    if isinstance(value, dict):
        return "{" + ", ".join(f"{k}: {brief(v)}" for k, v in value.items()) + "}"
    if isinstance(value, list):
        return f"[{len(value)} 项]" if len(value) > 5 else "[" + ", ".join(brief(v) for v in value) + "]"
    if isinstance(value, str) and len(value) > 80:
        return repr(value[:40] + f"…（{len(value)} 字符）")
    return repr(value)


class Bot:
    """一条 WebSocket：接口调用和事件推送走同一条（OneBot 11 正向 WS 的根路径）。调接口时顺带收到的事件先攒着。"""

    def __init__(self, url: str, token: str):
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        self.ws = connect(url, additional_headers=headers, open_timeout=15, max_size=64 * 1024 * 1024)
        self.queued: list[dict] = []
        self.n = 0

    def close(self) -> None:
        self.ws.close()

    def call(self, action: str, params: dict | None = None) -> dict:
        self.n += 1
        echo = f"probe-{self.n}"
        self.ws.send(json.dumps({"action": action, "params": params or {}, "echo": echo}, ensure_ascii=False))
        deadline = time.monotonic() + CALL_TIMEOUT
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                return {"status": "failed", "retcode": -1, "message": f"{CALL_TIMEOUT} 秒没回"}
            msg = json.loads(self.ws.recv(timeout=left))
            if msg.get("echo") == echo:
                return msg
            if "post_type" in msg:
                self.queued.append(msg)

    def next_event(self, timeout: float) -> dict | None:
        """下一个事件；timeout 秒内没有就 None。"""
        if self.queued:
            return self.queued.pop(0)
        try:
            msg = json.loads(self.ws.recv(timeout=timeout))
        except TimeoutError:
            return None
        return msg if "post_type" in msg else None


def result(r: dict) -> str:
    """一次调用的结果，一行。"""
    if r.get("status") == "ok" or r.get("retcode") == 0:
        return f"成了：{brief(r.get('data'))}"
    return f"没成（retcode {r.get('retcode')}）：{r.get('message') or ''} {r.get('wording') or ''}".strip()


# ---- 收 ----

def try_download(url: str) -> str:
    """按链接下载一张图（不跟重定向，同身体以后的做法），说清是哪个域名、带哪些参数、下没下下来、认出是什么格式。"""
    parts = urlsplit(url)
    keys = sorted(parse_qs(parts.query))
    where = f"{parts.scheme}://{parts.hostname}{parts.path[:30]}…  参数 {keys}"
    try:
        with httpx.Client(timeout=15, follow_redirects=False) as client, client.stream("GET", url) as r:
            data = bytearray()
            for chunk in r.iter_bytes():
                data.extend(chunk)
                if len(data) > IMAGE_MAX:
                    return f"{where} → {r.status_code}，超过 {IMAGE_MAX} 字节没读完"
            kind = r.headers.get("content-type", "")
            return f"{where} → {r.status_code} {kind} {len(data)} 字节，按字节认是 {images.sniff(bytes(data))}"
    except httpx.HTTPError as e:
        return f"{where} → 没下下来：{type(e).__name__}: {e}"


def try_voice(bot: Bot, data: dict, fmt: str) -> list[str]:
    """语音段：调 get_record 转成 fmt，看交回来的是内容还是路径；是内容就存进 /tmp 试着听写（身体那套 dfy/hear.py）。"""
    lines = [f"语音段：{brief(data)}"]
    if url := data.get("url"):
        lines.append(f"  段里带了链接：{try_download(url)}")
    r = bot.call("get_record", {"file": data.get("file"), "out_format": fmt})
    lines.append(f"  get_record(out_format={fmt}) {result(r)}")
    got = r.get("data") or {}
    if not isinstance(got, dict):
        return lines
    if b64 := got.get("base64"):
        audio = base64.b64decode(b64)
        with tempfile.NamedTemporaryFile(suffix=f".{fmt}", delete=False) as f:
            f.write(audio)
        try:
            heard = hear.transcribe(Path(f.name))
            lines.append(f"  拿到内容 {len(audio)} 字节，听写：{heard['seconds']:.1f} 秒「{cut(heard['text'], 80)}」")
        except hear.HearError as e:
            lines.append(f"  拿到内容 {len(audio)} 字节，没听成：{e}")
        finally:
            os.unlink(f.name)
    elif got.get("file"):
        lines.append(f"  只交回路径 {got['file']}：那是 qq 容器里的，身体读不到，要给身体只读挂一个共享目录")
    return lines


def describe(bot: Bot, e: dict, fmt: str, raw: bool, watch: list) -> None:
    """一条消息逐段说清。"""
    sender = e.get("sender") or {}
    name = sender.get("card") or sender.get("nickname") or ""
    where = "私信" if e.get("message_type") == "private" else f"群 {e.get('group_id')}"
    when = datetime.fromtimestamp(e.get("time", 0), TZ).strftime("%H:%M:%S")
    extra = {k: e[k] for k in e if k not in STANDARD_KEYS}
    log(f"[{where}] {e.get('user_id')}（{name}）发于 {when} message_id={e.get('message_id')}"
        + (f" 另有 {brief(extra)}" if extra else ""))
    if raw:
        print("  原样：" + brief(e), flush=True)
    segments = e.get("message")
    if isinstance(segments, str):
        print(f"  消息是字符串（配置里 messagePostFormat 不是 array？）：{cut(segments)}", flush=True)
        return
    for seg in segments or []:
        t, d = seg.get("type"), seg.get("data") or {}
        if t == "text":
            line = f"文字：{cut(d.get('text', ''))}"
        elif t == "image":
            line = f"图：{brief({k: v for k, v in d.items() if k != 'url'})}"
            if url := d.get("url"):
                line += f"\n    下载：{try_download(url)}"
                watch.append((time.monotonic(), url, set()))
                del watch[:-RECHECK_KEEP]
        elif t == "record":
            line = "\n  ".join(try_voice(bot, d, fmt))
        elif t == "video":
            line = f"短视频：{brief({k: v for k, v in d.items() if k != 'url'})}"
            if url := d.get("url"):
                line += f"\n    下载：{try_download(url)}"
            elif d.get("file"):
                r = bot.call("get_file", {"file": d["file"]})
                line += f"\n    get_file：{result(r)}"
        elif t in ("json", "xml"):
            line = f"{t} 卡片：{qq_im.card_text(t, d)}"
        else:  # at、reply、face、mface、file、forward……字段照原样给
            line = f"{t}：{brief(d)}"
        print(f"  {line}", flush=True)


def notice(e: dict) -> None:
    keys = ("notice_type", "sub_type", "user_id", "group_id", "operator_id", "target_id", "message_id",
            "status_text", "event_type")
    log("通知：" + " ".join(f"{k}={e[k]}" for k in keys if k in e))


def keep_images(e: dict, watch: list) -> None:
    """挂机时（--forever）不打消息内容，只把图片链接记下来：当场试一次，之后按 RECHECK 复查。"""
    segments = e.get("message")
    for seg in segments if isinstance(segments, list) else []:
        if seg.get("type") == "image" and (url := (seg.get("data") or {}).get("url")):
            log(f"图片链接刚收到：{try_download(url)}")
            watch.append((time.monotonic(), url, set()))
            del watch[:-RECHECK_KEEP]


def recheck(watch: list) -> None:
    """收到过的图片链接过一阵再下载一次，看多久失效。"""
    now = time.monotonic()
    for t0, url, done in watch:
        for after in RECHECK:
            if after not in done and now - t0 >= after:
                done.add(after)
                log(f"图片链接 {after // 60} 分钟后再试：{try_download(url)}")


def listen(args, url: str, token: str) -> None:
    watch: list = []
    delay = RETRY_MIN
    while True:
        try:
            bot = Bot(url, token)
        except InvalidStatus as e:
            log(f"连接被拒：{e.response.status_code}（401 / 403 多半是 DFY_QQ_TOKEN 和 qq 那边的不一样）")
            if not args.forever:
                sys.exit(1)
        except (OSError, TimeoutError) as e:
            log(f"连接没连上：{type(e).__name__}: {e}")
            if not args.forever:
                sys.exit(1)
        else:
            since, online, delay = time.monotonic(), None, RETRY_MIN
            hour, counts = time.monotonic(), {"消息": 0, "通知": 0}
            try:
                log(f"连接上了：{result(bot.call('get_login_info'))}；状态 {result(bot.call('get_status'))}")
                while True:
                    e = bot.next_event(RECV_TICK)
                    recheck(watch)
                    if args.forever and time.monotonic() - hour >= REPORT_EVERY:
                        log(f"连接正常：过去一小时收到 {counts['消息']} 条消息、{counts['通知']} 个通知")
                        hour, counts = time.monotonic(), {"消息": 0, "通知": 0}
                    if e is None:
                        continue
                    post = e.get("post_type")
                    if post == "meta_event":
                        if e.get("meta_event_type") == "lifecycle":
                            log(f"连接生命周期：{e.get('sub_type')}")
                        elif (now := (e.get("status") or {}).get("online")) != online:
                            log(f"连接状态：{'在线' if now else '不在线'}（心跳里报的）")
                            online = now
                    elif post in ("message", "message_sent") and args.forever:
                        counts["消息"] += 1
                        keep_images(e, watch)
                    elif post in ("message", "message_sent"):
                        describe(bot, e, args.voice_format, args.raw, watch)
                    elif post == "notice" and args.forever:
                        counts["通知"] += 1
                    elif post == "notice":
                        notice(e)
                    elif post == "request":
                        log(f"申请（不处理，在手机上登这个号去处理）：{brief(e)}")
            except ConnectionClosed as e:
                log(f"连接断了（连了 {(time.monotonic() - since) / 60:.0f} 分钟）：{e}")
            except KeyboardInterrupt:
                bot.close()
                return
        if not args.forever:
            sys.exit(1)
        log(f"连接 {delay} 秒后重连")
        time.sleep(delay)
        delay = min(delay * 2, RETRY_MAX)


# ---- 其余几样 ----

def info(bot: Bot) -> None:
    for action in ("get_login_info", "get_version_info", "get_status"):
        print(f"{action}：{result(bot.call(action))}")
    faces = bot.call("fetch_sys_faces")
    packs = (faces.get("data") or {}).get("packs") if isinstance(faces.get("data"), dict) else None
    print(f"小黄脸目录：协议端实时目录（{len(packs)} 组）" if packs else "小黄脸目录：协议端无 fetch_sys_faces，身体会自动用内置静态表")
    friends = bot.call("get_friend_list")
    print(f"好友：{len(friends.get('data') or [])} 个" if friends.get("data") is not None else f"好友：{result(friends)}")
    groups = bot.call("get_group_list")
    if groups.get("data") is None:
        print(f"群：{result(groups)}")
        return
    print(f"群：{len(groups['data'])} 个")
    for g in groups["data"]:
        print(f"  {g.get('group_id')}  {g.get('group_name')}  {g.get('member_count')} 人")


def send(bot: Bot, args) -> None:
    message = [{"type": "text", "data": {"text": args.text}}]
    if args.group:
        r = bot.call("send_group_msg", {"group_id": args.to, "message": message})
    else:
        r = bot.call("send_private_msg", {"user_id": args.to, "message": message})
    print(result(r))


def send_image(bot: Bot, args) -> None:
    raw = Path(args.file).read_bytes()
    data: dict = {"file": "base64://" + base64.b64encode(raw).decode()}
    if args.sticker:
        data["subType"] = config.QQ_STICKER_SUB_TYPE
        data["summary"] = args.summary
    message = [{"type": "image", "data": data}]
    if args.group:
        r = bot.call("send_group_msg", {"group_id": args.to, "message": message})
    else:
        r = bot.call("send_private_msg", {"user_id": args.to, "message": message})
    print(result(r))


def history(bot: Bot, args) -> None:
    params = {"group_id" if args.group else "user_id": args.of, "count": args.count}
    if args.seq:
        params["message_seq"] = args.seq
    r = bot.call("get_group_msg_history" if args.group else "get_friend_msg_history", params)
    data = r.get("data")
    messages = data.get("messages") if isinstance(data, dict) else data
    if not isinstance(messages, list):
        print(result(r))
        return
    print(f"拿到 {len(messages)} 条")
    if messages:
        print(f"每条的字段：{sorted(messages[0])}")
    for m in messages:
        sender = m.get("sender") or {}
        when = datetime.fromtimestamp(m.get("time", 0), TZ).strftime("%m-%d %H:%M:%S")
        text = "".join(s.get("data", {}).get("text", f"[{s.get('type')}]") for s in m.get("message") or []
                       if isinstance(s, dict))
        print(f"  {when} id={m.get('message_id')} seq={m.get('message_seq')} real_id={m.get('real_id')} "
              f"{m.get('user_id')}（{sender.get('card') or sender.get('nickname') or ''}）：{cut(text, 40)}")
    if messages:
        oldest = min(messages, key=lambda m: m.get("time", 0))
        print(f"往前翻：--seq {oldest.get('message_seq')}（看看翻回来的是不是更早的那批）")


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--url", default=os.environ.get("DFY_QQ_URL", "ws://127.0.0.1:3001"))
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("info")
    lp = sub.add_parser("listen")
    lp.add_argument("--forever", action="store_true", help="断了自己重连，挂几天用")
    lp.add_argument("--raw", action="store_true", help="每条消息另外原样打一遍（长串缩短）")
    lp.add_argument("--voice-format", default="wav", help="get_record 转成什么格式（默认 wav）")
    sp = sub.add_parser("send")
    sp.add_argument("to", type=int)
    sp.add_argument("text")
    sp.add_argument("--group", action="store_true")
    sip = sub.add_parser("send-image")
    sip.add_argument("to", type=int)
    sip.add_argument("file")
    sip.add_argument("--group", action="store_true")
    sip.add_argument("--sticker", action="store_true", help="按动画表情样式发送（subType=1 + summary）")
    sip.add_argument("--summary", default=config.QQ_STICKER_SUMMARY, help="加 --sticker 时的摘要文本")
    hp = sub.add_parser("history")
    hp.add_argument("of", type=int)
    hp.add_argument("--group", action="store_true")
    hp.add_argument("--count", type=int, default=20)
    hp.add_argument("--seq", type=int)
    rp = sub.add_parser("raw")
    rp.add_argument("action")
    rp.add_argument("params", nargs="?", default="{}")
    args = p.parse_args()

    token = os.environ.get("DFY_QQ_TOKEN", "")
    if not token:
        print("提醒：没有 DFY_QQ_TOKEN，不带令牌连", file=sys.stderr)
    if args.cmd == "listen":
        try:
            listen(args, args.url, token)
        except KeyboardInterrupt:
            pass
        return
    try:
        bot = Bot(args.url, token)
    except InvalidStatus as e:
        sys.exit(f"连接被拒：{e.response.status_code}（401 / 403 多半是 DFY_QQ_TOKEN 和 qq 那边的不一样）")
    except (OSError, TimeoutError) as e:
        sys.exit(f"没连上 {args.url}：{type(e).__name__}: {e}")
    try:
        if args.cmd == "info":
            info(bot)
        elif args.cmd == "send":
            send(bot, args)
        elif args.cmd == "send-image":
            send_image(bot, args)
        elif args.cmd == "history":
            history(bot, args)
        else:
            print(result(bot.call(args.action, json.loads(args.params))))
    except ConnectionClosed as e:
        sys.exit(f"连接断了：{e}")
    finally:
        bot.close()


if __name__ == "__main__":
    main()
