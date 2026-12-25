"""去哪台设备、做个动作（设计文档第 17 节）：它只有一个身体，一次只在一台上，去哪台、什么时候去由它自己定（11-19）。

只在接了桌宠通道时进工具表（dfy/core/life.py）；接了就一直在，去不了、做不了的照实说。她手上是「面对面」的"在哪"
（go_to）和「做动作」（pose），看、听、说话用什么是「面对面」的另外几样，在主循环里接（dfy/core/life.py 的 _face）。

有意的动作（pose）：能做哪些由每台客户端声明，这一段会话里不变（会话开始时定）；到了那台时告诉它。
框出一块（pose 的 box，11-19）：照她刚看到的那张画面写左、上、右、下边各在百分之几，那台在他眼前画一个框；
要她开着看、这次看到过那台的画面（dfy/organs/eyes.py 的 can_point）。动作和框都要面对面（他在那台前）。
"""

from .. import config
from .. import events as ev
from ..devices import quoted
from ..outbox import SendError
from . import Tool


def go_to(hands, args: dict) -> str:
    """去一台设备，或者（device 不填 / 空）回自己这边：记 move，再让通道告诉两边的客户端。"""
    s = hands.state
    device = str(args.get("device") or "").strip() or None
    if device is None:
        if s.at is None:
            return "go_to 没做：本来就在自己这边。"
        hands.rec(ev.MOVE, {"to": None, "why": "go_to"})
        hands.face.place(None)
        return f"从「{s.at}」回到了自己这边。"
    if device == s.at:
        return f"go_to 没做：已经在「{device}」上了。"
    if device not in s.devices:
        can = f"现在能去的：{quoted(s.devices)}" if s.devices else "现在没有能去的设备"
        return f"go_to 没做：没有能去的「{device}」。{can}。"
    hands.rec(ev.MOVE, {"to": device, "why": "go_to"})
    hands.face.place(device)
    him = "他在这台前。" if device in s.present_at else "他不在这台前，当面说的话这会儿说不出去。"
    return f"到了「{device}」上。{him}{_poses(hands.face.poses(device))}"


def _poses(poses: list[dict] | None) -> str:
    if poses is None:
        return "这台能做哪些动作，下一段会话才认得。"
    if not poses:
        return "这台没有能做的动作。"
    return "这台能做的动作（move 填 action）：" + "；".join(f"「{x['name']}」{x['about']}" for x in poses) + "。"


def _box(raw) -> list[float] | str:
    """框哪：四个 0～100 的数（左、上、右、下），左比右小、上比下小；合规返回保留一位小数的四个数，不合返回原因。"""
    if not isinstance(raw, list) or len(raw) != 4 or not all(
            isinstance(x, int | float) and not isinstance(x, bool) for x in raw):
        return "box 要是四个数：左、上、右、下"
    box = [round(float(x), 1) for x in raw]
    if not all(0 <= x <= 100 for x in box):
        return "box 的四个数都在 0～100 之间（画面的百分之几）"
    if box[0] >= box[2] or box[1] >= box[3]:
        return "box 的左要比右小、上要比下小"
    return box


def pose(hands, args: dict) -> str:
    """在它所在的那台做一个有意的动作、或者框出一块：记 pose。要面对面（他在那台前）。"""
    s = hands.state
    action = str(args.get("action") or "").strip()
    raw = args.get("box")
    if not action and raw is None:
        return "pose 没做：action（做什么动作）、box（框哪）至少填一样。"
    seconds = args.get("seconds", config.PET_POSE_SECONDS if action else config.PET_POINT_SECONDS)
    if not 1 <= seconds <= config.PET_POSE_MAX_SECONDS:  # 参数检查只查类型，范围在这里管
        return f"pose 没做：seconds 要在 1～{config.PET_POSE_MAX_SECONDS} 秒之间。"
    if s.at is None:
        return "pose 没做：客户端上这会儿没有我。"
    if s.at not in s.present_at:
        return f"pose 没做：他不在「{s.at}」前，没人看得到。"
    box = None
    if raw is not None:
        box = _box(raw)
        if isinstance(box, str):
            return f"pose 没做：{box}。"
        why = hands.sight.can_point()
        if why:
            return f"pose 没做：{why}，框不了。"
    if action:
        poses = hands.face.poses(s.at)
        if poses is None:
            return f"pose 没做：「{s.at}」能做哪些动作，下一段会话才认得。"
        if action not in [x["name"] for x in poses]:
            return f"pose 没做：「{s.at}」上没有「{action}」这个动作。{_poses(poses)}"
    record = {"device": s.at, "seconds": seconds} | ({"action": action} if action else {}) | (
        {"box": box} if box else {})
    try:
        if action:
            hands.face.pose(action, seconds)
        if box:
            hands.face.point(box, seconds)
    except SendError as e:
        hands.rec(ev.POSE, record | {"error": str(e)})
        return f"pose 没做成：{e}。"
    hands.rec(ev.POSE, record)
    did = "、".join(x for x in (f"「{action}」" if action else "", "框出了那一块" if box else "") if x)
    return f"在「{s.at}」上{did}，{seconds} 秒。"


GO_TO = Tool(
    "go_to",
    "我能去他的某一台设备上（他的电脑、手机，那里会出现我的样子），也能回自己这边。我一次只在一台上；"
    "他在哪台跟我说话我都听得见，但当面回他、看他给的画面都只在我在的那台，他还得在那台前。不填设备名就是回自己这边。",
    {"type": "object", "properties": {
        "device": {"type": "string", "description": "设备名，照「在哪」里写的；不填就是回自己这边"},
    }}, "换地方", run=go_to)

POSE = Tool(
    "pose",
    "我能在我在的那台设备上故意做个动作、摆个样子（能做哪些，到那台时会知道），或者在他眼前框出一块。他得在那台前。",
    {"type": "object", "properties": {
        "action": {"type": "string", "description": "动作名，照到那台时列的写"},
        "box": {"type": "array", "items": {"type": "number"}, "minItems": 4, "maxItems": 4,
                "description": "框哪：照我刚看到的那张画面，这一块的左、上、右、下边各在画面宽、高的百分之几（0～100）"},
        "seconds": {"type": "integer", "minimum": 1, "maximum": config.PET_POSE_MAX_SECONDS,
                    "description": f"做多久（秒），不填动作是 {config.PET_POSE_SECONDS} 秒、框是 {config.PET_POINT_SECONDS} 秒"},
    }}, "做动作", run=pose)

TOOLS = (GO_TO, POSE)
FACE_TOOLS = (GO_TO, POSE)  # 当面那个器官交的（dfy/organs/face.py）
