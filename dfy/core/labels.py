"""活动的说法里不是工具的那几样（监视器"在干什么"、断片"断之前在干嘛"、做过的事都按它说）。

只放常量、不带第三方依赖：监视器（dfy/monitor.py）也 import 它。
- 内核（dfy/core/life.py）自己的几样：歇、睡、整理、发呆。
- 旧档案里清醒期（v3，body=awake）、旧身体（v2 心跳）记下的活动名：旧档案照样要说得出是在干什么。
"""

# 她能做的那几样（rest / sleep / tidy 和工具名不撞：她手上的 rest 就是歇）
CORE = {"rest": "歇着", "sleep": "睡觉", "tidy": "整理", "idle": "发呆"}

# 清醒期的旧档案记下的：夜里整理、歇下来写今日已经发生、连轴转被迫歇（活动名 rest，和现在的歇同名）
NIGHT_ACTION, NIGHT_LABEL = "night", "整理"
REST_ACTION, REST_LABEL = "settle", "歇着"
BURST_ACTION = "rest"
# 旧身体（v2）的：发呆、找他聊
OLD = {NIGHT_ACTION: NIGHT_LABEL, REST_ACTION: REST_LABEL, BURST_ACTION: REST_LABEL, "idle": "发呆", "chat": "找他聊"}

# 她不在他那台时画成哪种样子（11-23）：屋里的那几张图（client/assets/ui/house/room_<样子>_<day 或 night>.webp），
# 监视器、手机的摘要页用同一套样子（画的是近景，图在 dfy/monitor_pet/）。只这一份：身体随 state 发给客户端（scene），客户端自己不留表。
# 一件事归哪种，按活动名（工具名，或歇、睡、整理）查；工作室的工具（连同她自己做的）先看它声明在名片的哪一块，再按前缀。
# 没有单独的图的借最近的一张。
SCENE_IDLE = "idle"  # 没在干什么、发呆；下棋、画画、换地方、做动作还没有单独的图，也是这张
SCENES = ("asleep", "rest", SCENE_IDLE, "phone", "desk", "scrapbook", "studio")
_SCENE_OF = {
    "sleep": "asleep",
    "rest": "rest", REST_ACTION: "rest",
    "idle": SCENE_IDLE, "wait": SCENE_IDLE, "game": SCENE_IDLE, "draw": SCENE_IDLE, "animate": SCENE_IDLE, "go_to": SCENE_IDLE, "pose": SCENE_IDLE,
    # 手机：聊天、群
    "chat": "phone", "look_at_phone": "phone", "message_him": "phone", "react_to_message": "phone", "send": "phone",
    "look_at_group": "phone", "scroll_group": "phone", "say_in": "phone", "react_in_group": "phone", "listen_group_voice": "phone",
    "look_group_image": "phone", "look_avatar": "phone",
    "unsend": "phone", "unsend_in_group": "phone", "poke": "phone", "poke_in_group": "phone", "mute_group": "phone",
    # 电脑前：上网、托帮手、往工作室放东西
    "web_search": "desk", "web_fetch": "desk", "ask_helper": "desk", "his_to_studio": "desk", "frame_to_studio": "desk",
    "collection_to_studio": "desk", "read_plan": "desk",
    # 本子：收藏、整理、翻以前的事、记东西
    "tidy": "scrapbook", NIGHT_ACTION: "scrapbook", "collect": "scrapbook", "collection_list": "scrapbook",
    "collection_look": "scrapbook", "uncollect": "scrapbook", "name_sticker": "scrapbook", "review_frames": "scrapbook", "recall": "scrapbook", "read_day": "scrapbook",
    "revise": "scrapbook", "write_diary": "scrapbook", "write_today": "scrapbook", "ledger": "scrapbook", "more": "scrapbook",
    # 声音：作曲、听音频
    "compose": "studio", "sound": "studio", "instrumental": "studio", "listen": "studio",
}
# 工作室的工具（"studio_工具"）都在电脑前；旧档案里的插件（"插件_工具"、更早的"插件.工具"）：新闻在手机上看，别的在电脑前
_SCENE_OF_PLUGIN = {"feeds": "phone", "surf": "desk", "bili": "desk", "youtube": "desk", "browser": "desk", "studio": "desk"}
# 名片上的块（工作室 tools.toml 里声明的 block，活动开始时记在 action_start 上）：新闻在手机上看
_SCENE_OF_BLOCK = {"新闻": "phone", "下棋": SCENE_IDLE}  # 下棋还没有单独的图


def scene_of(action: str | None, block: str = "") -> str:
    """这项活动（活动名，和它声明在名片的哪一块）画成屋里的哪种样子；没在干什么、不认识的是发呆那张。"""
    if not action:
        return SCENE_IDLE
    if action in _SCENE_OF:
        return _SCENE_OF[action]
    if block in _SCENE_OF_BLOCK:
        return _SCENE_OF_BLOCK[block]
    head = action.replace(".", "_").split("_", 1)[0]
    return _SCENE_OF_PLUGIN.get(head, SCENE_IDLE)
