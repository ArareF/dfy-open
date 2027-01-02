"""所有数字和模型。"""
from pathlib import Path

# 模型。价格是每百万 token 的美元：命中缓存、没命中、输出。没写价格的，照对方报回来的算
DEEPSEEK = {"id": "deepseek-flash", "url": "https://api.deepseek.com/chat/completions", "key": "DEEPSEEK_API_KEY",
            "price": (0.006, 0.3, 1.2), "extra": {"thinking": {"type": "enabled"}, "reasoning_effort": "high"}}
# 用完就扔的单次调用，这里比官方便宜
DEEPSEEK_CHEAP = {"id": "deepseek/deepseek-v4.1-flash", "url": "https://openrouter.ai/api/v1/chat/completions",
                  "key": "OPENROUTER_API_KEY", "extra": {"reasoning": {"enabled": False}, "usage": {"include": True}}}
HELIUM = {"id": "gemini-helium", "url": "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
          "key": "GEMINI_API_KEY", "price": (0.075, 1.5, 7.5), "extra": {"reasoning_effort": "minimal"}}
EAR = {"id": "qwen/qwen3.8-omni-flash", "url": "https://openrouter.ai/api/v1/chat/completions",
       "key": "OPENROUTER_API_KEY", "extra": {"reasoning": {"effort": "none"}, "usage": {"include": True},
                                              "provider": {"data_collection": "deny"}}}
DECISION = {"id": "gemini-decision-2", "url": "https://generativelanguage.googleapis.com/v1beta/decisions",
            "key": "GEMINI_API_KEY", "price": (0.1, 0.1, 0)}
# DeepSeek 搜索 / 抓取（普通 HTTP 接口，按成功次数计费，与 token 无关）
DEEPSEEK_SEARCH_URL = "https://api.deepseek.com/v1/tools/search"
DEEPSEEK_FETCH_URL = "https://api.deepseek.com/v1/tools/fetch"
SEARCH_COUNT = 5  # 默认一次搜几条
SEARCH_MAX_COUNT = 10
SEARCH_QUERY_CHARS = 128
SEARCH_SUMMARY_CHARS = 200  # 每条结果给她看多长一段
SEARCH_SAME = 0.6  # 两条摘要重了这么多，就当同一篇只留前一条
SEARCH_IMAGES_SHOW = 4  # 搜图最多带回几张缩略图给她看
FETCH_URL_CHARS = 8192
FETCH_CONTENT_CHARS = 12_000  # 单页抓取正文上限
SEARCH_PRICE_USD = 0.00075  # 每成功调用一次的美元价格
SEARCH_TIMEOUT_SECONDS = 30
# DeepSeek 官方：这几个钟点以外、还有周末，半价
PEAK_HOURS_UTC = ((1, 4), (6, 10))
OFFPEAK = 0.5
MAX_TOKENS = 12000
MODEL_SECONDS = 150
MODEL_BYTES = 12_000_000  # 请求超过这些字节，旧图成批退成文字

# 没连上时隔多久再试
RETRY_FIRST = 2
RETRY_FACTOR = 2
RETRY_MAX = 60

RAW_SECONDS = 14 * 86400  # 看过的网页、旧会话留多久。聊天的字一直留
CALLS_SECONDS = 90 * 86400  # 调用明细和生活时间轴留多久；日账一直留

# 没人找她时，多久自己跳一次
IDLE_SECONDS = 1800

TIMEZONE_HOURS = 9

# ---- 身体和睡觉 ----
BODY_FULL = 100.0  # 体力、精力和混乱度的上限
BODY_HOUR = 3600.0  # 每小时的秒数
BODY_DAY = 24.0  # 一天的小时数
BODY_READ_COST = 0.00025  # 每个新读的字消耗的体力
BODY_WRITE_COST = 0.001  # 每个新写的字消耗的体力
BODY_HAND_SCALE = 0.2  # 手的读写按大脑的这个比例折算体力，避免网页快照等原始输出过度抽血
BODY_HAND_READ_CAP = 4000  # 手单步工具返回最多按这么多字计体力
BODY_REST_RAMP = 5 / 60  # 连续歇够多久才达到正常恢复速度，小时
BODY_REST_RATE = 0.4  # 每小时恢复速率按当前缺少的体力计算
BODY_SLEEP_RATE = 0.6  # 睡着不需要预热，恢复更快
BODY_AWAKE_COST = 2.2  # 刚睡足时每小时消耗的精力
BODY_AWAKE_RAMP = 10.0  # 每清醒这么多小时，时耗再加一份初始值
BODY_FATIGUE_COST = 1.5  # 体力耗尽时每小时额外掉的精力，按缺口折算
BODY_LOW_ENERGY = 40.0  # 低于这条线，读写更累
BODY_LOW_SURCHARGE = 0.5  # 精力见底时读写最多多耗一半体力
BODY_ENERGY_GAIN = 5.0  # 刚睡下时每小时恢复的精力
BODY_SLEEP_RAMP = 3.0  # 每连续睡这么多小时，恢复速度再加一份初始值
BODY_EXERTION_COST = 0.08  # 每消耗一点体力追加消耗的精力
BODY_CONTEXT_FULL = 200_000  # 大脑一轮连读带写到这么多 token，混乱度满，先停下来理一理
BODY_NIGHT_START = 22.0  # 初始生物钟的入夜时刻（此后再睡算大睡，醒前写日记整理）
BODY_WAKE_HOUR = 8.0  # 初始生物钟的清醒时刻
BODY_SLEEP_TARGET = 23.5  # 调整生物钟时参考的入睡时刻
BODY_DAWN = 6.0  # 每天日光拉回生物钟的时刻
BODY_DAWN_PULL = 0.06  # 每次天亮向初始时刻拉回的小时数
BODY_SHIFT_RATE = 0.12  # 一次长觉向实际作息靠拢的比例
BODY_SHIFT_MAX = 0.5  # 一次长觉最多挪动的小时数
BODY_LONG_SLEEP = 3.0  # 至少睡这些小时才参与每天的作息调整
BODY_NIGHT_CURVE = ((0, .75), (1.5, 1), (6, 1), (8.3, 0), (21, 0), (23, .35), (24, .75))  # 生物钟的困意曲线
BODY_CLOCK_WEIGHT = 0.35  # 困意中时辰的比重，其余来自缺觉
BODY_FEEL = (0.9, 0.7, 0.5, 0.35)  # 累、困、乱分四档，每档从多少算起
BODY_FEEL_CHANGE = 0.15  # 两次告诉她的感受相差这么多才提变化
BODY_IDLE_LOW = 0.25  # 精神好时闲事的门槛
BODY_IDLE_HIGH = 0.85  # 又累又困时闲事的门槛
BODY_INTERVAL_LONG = 1800.0  # 精神好时多久自己跳一次，秒
BODY_INTERVAL_SHORT = 120.0  # 又累又困时多久自己跳一次，秒
BODY_COLLAPSE_RATE = 4.0  # 体力或精力归零后，硬撑每小时昏睡的危险率
BODY_COLLAPSE_SPAN = 1800.0  # 一次心跳最多累计半小时的昏睡机会
BODY_SLEEP_CHECK = 300.0  # 睡着后隔多久检查自然醒，秒
BODY_WAKE_BELOW = 0.32  # 白天补觉，困意低于这条线就醒
BODY_NIGHT_WAKE_BELOW = 0.10  # 生物钟的夜里要更清醒才起床，避免凌晨反复睡醒
BODY_CALL_WINDOW = 300.0  # 连着找她的计数窗口，秒
BODY_CALL_COUNT = 3  # 同一个人连着找几次会叫醒她
BODY_TOUCH_SCALE = 30.0  # 摸头恢复开始明显变慢的时长，秒
BODY_TOUCH_STAMINA = 6.0  # 一阵摸头最多恢复的体力
BODY_TOUCH_ENERGY = 1.5  # 一阵摸头最多恢复的精力

# ---- 手 ----
HAND_MODEL = DEEPSEEK | {"extra": {"thinking": {"type": "enabled"}, "reasoning_effort": "low"}}
HAND_CONTEXT_CHARS = 160000  # 手的会话长过这些字，就换新的一段
HAND_KEEP = 200  # 清单上做完的留多少行
HAND_STEPS = 24  # 一件事最多想几步
HAND_PEEK = 20  # 在网上办事时，要写的原话给它看开头几个
HAND_WORKS = 300  # 翻作品最多翻几件
HAND_LEAK = 0.6  # 像带出私事的把握过了这条线，再复核一遍
HAND_LEAK_BEFORE = 6  # 复核时带上那个窗口的前几条
HAND_LEAK_SURE = 0.85  # 过了这条线不用复核，直接不发
HAND_GROUP_DRAW = (300, 10)  # 往回数几秒，最多接几张
HAND_GROUP_MUSIC = (3600, 2)  # 音效不算

# ---- 看消息 ----
FOCUS_SECONDS = 300  # 专注的钟
PAUSE_SECONDS = 3  # 停这么久没有新的，就问说完没有
BURST_SECONDS = 12  # 没说完最多等这么久；群里一直不停的，也是这么久问一次
GROUP_SECONDS = 600  # 没专注的群，隔这么久才问一次
UNREAD_SECONDS = 12 * 3600  # 群里再早的不算没看过
UNREAD_COUNT = 100  # 群里没看过的最多算这么多条
JUDGE_ITEMS = 30  # 单次判断群消息或查指令最多带最近多少条未读，避免积压滚雪球
CHAT_PAGE = 20  # 点开、往上翻，一次给几条
PICTURES_AT_ONCE = 8  # 一次最多给几张原图
PICTURE_QUALITY = 85
PICTURE_SECONDS = 7 * 86400  # 图留多久
PICTURES_BYTES = 1 * 1024 ** 3  # 图一共最多占多少
TYPE_SECONDS = 0.3  # 打一个字多久
TYPE_LETTER_SECONDS = 0.1  # 英文字母、数字、半角标点一个多久
PASTE_SECONDS = 0.5  # 网址是粘贴的，不管多长都这么久
SENTENCE_CHARS = 40  # 说话时一句长过这个，再按标点拆；聊天时一条凑到这么长

# ---- 记忆 ----
FADE_DAYS = {"随手": (7, 30), "一般": (30, 180)}  # 这么多天没想起来就压短、就去掉。很深的一直在
SHORT_CHARS = 40  # 比这短的不用压
DIARY_DAYS = 3  # 一开始带最近几天的日记
RECALL_CHARS = 200  # 一条消息拿前面多少字去想旧事
RECALL_COMMON = 5  # 一个词在这么多条以上都有，就不算数。记得多了，按百分之一算
RECALL_WORDS = 2  # 至少对上几处才算想起来
FIND_COUNT = 5  # 她自己找，一次给几条
LINK_LOOK = 6  # 潜意识一次拿几条旧事来比
TIDY_TRIES = 3  # 整理时一步写错了格式，最多写几遍
LAST_LINES = 6  # 理完带上最后几句原话

# ---- 面对面 ----
FACE_PORT = 8082
FACE_BYTES = 8 * 1024 * 1024  # 一帧最大
FACE_CHUNK = 512 * 1024
FACE_UPLOAD_TIMEOUT = 60
FACE_PHOTO_PIXELS = 50_000_000
FACE_TEXT_CHARS = 4000
FACE_TEXT_SUFFIXES = {".txt", ".md", ".csv", ".json", ".log", ".srt", ".vtt", ".xml", ".yaml", ".yml", ".py", ".js", ".kt"}
# 她选的：隔几秒看一眼；隔几秒听一次设备里的声音、听多久，0 是一直听
KNOCK_WINDOW = 60
KNOCK_COUNT = 3
FACE_GAPS = {"盯着": (15, 120), "跟着": (45, 300), "瞄一眼": (180, 900)}
FACE_PACE = (1, 1.35, 1.8)
FACE_HOLD = 30  # 主动姿势最长保持秒数
FACE_JUDGE_PIXELS = 640 * 360
FACE_WRITE_PIXELS = 1280 * 720
FACE_WRITE = DEEPSEEK | {"extra": {"thinking": {"type": "disabled"}, "max_tokens": 1500}}
FACE_ASKS = 30  # 重要性和摘要共用滚动一分钟，分别只允许一个在途
FACE_WINDOW = 60
FACE_WAIT = 90
FACE_NOTES = 30
FACE_NOTE_LENGTH = 600
FACE_NOTE_TOTAL = 1200
FACE_CELLS = 6  # 来不及看的变化，随下一张图拼成时间条
FACE_LOOK = {"desktop": 3, "phone": 2}
CADENCE = {"盯着": {"look": 1, "every": 0, "listen": 0}, "跟着": {"look": 5, "every": 30, "listen": 5},
           "瞄一眼": {"look": 20, "every": 90, "listen": 5}}
TO_HER = 0.35  # 像是对她说的，过了这条线就算
HEAR_FINISHED = 0.8  # 停顿时，超过这个把握才提前接话
SOUND_SECONDS = 7 * 86400  # 他说话的声音留多久。周围的当晚就删
PUSH_SECONDS = 60  # 没别的事，隔多久把她的样子告诉客户端一次
GONE_SECONDS = 30  # 那边断开这么久，没说完的就不说了
VOICE_SECONDS = 60  # 念一句最多等多久
RECENT_LINES = 6  # 画面变化和语音投递判断用，听写不读历史
HEAR_SHORTEST = 0.1  # 录音短过这个，是碰了一下，不送去听
HEAR_UNITS_PER_SECOND = 15  # 汉字、假名按字计，英文按单词计
HEAR_EXTRA_UNITS = 8  # 给短句和数字留余量
HISTORY_PAGE = 40  # 翻以前聊的，一页几条

# ---- 监视器 ----
MONITOR_PORT = 8083
MONITOR_STALE_SECONDS = 180  # 这么久没有新记录，就算停住了
MONITOR_MODEL_FAIL_SECONDS = 2 * 3600  # 只把最近这段时间内最后一次失败的模型标成没叫通
MONITOR_CHART_SECONDS = 6 * 3600  # 身体的起伏画多久
MONITOR_COOKIE_SECONDS = 30 * 86400  # 登一次记多久
MONITOR_FORM_BYTES = 4096
MONITOR_SOCKET_SECONDS = 10
BALANCE_SECONDS = 3600  # 多久问一次各家还剩多少钱
SCENE_MAKING = {"drawing": "draw", "music": "studio", "coding": "desk"}  # 在做哪样东西，屋里画哪张
SCENE_LOOKING = {"chess": "chess", "street": "desk", "web:browser": "desk"}  # 在看哪儿画哪张，没写的都是玩手机
SCENE_TIRED = 40  # 体力比这低，歇着就画窝在沙发里的
TROUBLE_SECONDS = 86400  # 没发出去的，在监视器上挂多久
# ---- QQ 和 Discord ----
CHAT_TIMEOUT = 30
CHAT_WAIT = 60  # 没连着的时候，最多等这么久再发
CHAT_TYPING_SECONDS = 5
CHAT_STATUS_SECONDS = 15
CHAT_DOWN_DELAY = 16  # 重连等到这么久还没连上，才算真掉线
CHAT_CATCHUP = 100
CHAT_FORWARD_DEPTH = 8
CHAT_FILE_BYTES = 32 * 1024 * 1024
CHAT_POLL_HOURS = 24
CHAT_RATE_STATUS = 429
CHAT_NONCE_CHARS = 20
CHAT_SENT_PREVIEW = 40
CHAT_QQ_STICKER = 1
CHAT_QQ_SPACE_PAGE = 10
CHAT_QQ_STATUS = {"在线": {"status": 10, "ext_status": 0, "battery_status": 100}, "睡觉": {"status": 10, "ext_status": 1016, "battery_status": 100}}
CHAT_QQ_AVATAR = "https://q1.qlogo.cn/g?b=qq&nk={user}&s=640"
CHAT_MEDIA_HOSTS = ("qq.com", "qq.com.cn", "qpic.cn", "qlogo.cn", "gtimg.cn", "discordapp.com", "discordapp.net")

# ---- 沙盒和出口 ----
EXIT_PORT = 8084
EXIT_SECONDS = 60  # 网页上做一步最多等多久
STILL_SECONDS, STILL_GAP = 15, .4  # 等画面停下来：最多等多久，隔多久比一眼
SANDBOX_POLL_SECONDS = 60  # 隔多久看一眼工具有没有换
MOUSE_STEPS = 24  # 动键鼠最多点几下
WORK_QUALITY = 90

# ---- 推特、油管、B 站、浏览器 ----
WEB_SETTLE_SECONDS = 0.8  # 这么久没再收到目标回包，就当网页停下了
WEB_SETTLE_TRIES = 7
WEB_ACCOUNT_SECONDS = 10  # 推特的头像最多等多久，还不出来就是掉登录了
WEB_SECONDS = 240  # 截一段视频最多等多久
WEB_VIDEO_SECONDS = 30  # 一段最长几秒
WEB_VIDEO_CHUNK_BYTES = 4 * 1024 * 1024  # 网站只接受有首尾的小范围文件请求
WEB_DANMAKU = 30  # 一段最多带几条弹幕
WEB_VIDEO_FRAMES = 6  # 一段给几张画面
WEB_FRAME_WIDTH = 480
WEB_FRAME_HEIGHT = 270
WEB_FRAME_COLUMNS = 3

# ---- 画画、音乐、写代码 ----
CREATIVE_SECONDS = 1800
CREATIVE_POLL = 3
CREATIVE_SELF_REFS = {p.stem: p for p in (Path(__file__).with_name("assets") / "她").glob("*.webp")}  # 画她自己时照着的，一身衣服一张
CREATIVE_IMAGE_SIZE = "1024x1024"
CREATIVE_RATIO = "1:1"
CREATIVE_VIDEO_SECONDS = 4
CREATIVE_SOUND_SECONDS = 30
CREATIVE_MAX_SOUND_SECONDS = 180
CREATIVE_VIDEO_MAX_SECONDS = 6
CREATIVE_API_SECONDS = 300
CREATIVE_TICKS = 10 ** 10
CREATIVE_MILLION = 10 ** 6
CREATIVE_IMAGE_MODELS = {
    "openai": {"key": "OPENAI_API_KEY", "model": "gpt-image-2.6-sunburst", "price": (5, 8, 30)},
    "gemini": {"key": "GEMINI_API_KEY", "model": "gemini-nano-banana-3", "price": (1.5, 7.5, 30)},
    "xai": {"key": "XAI_API_KEY", "model": "grok-imagine-image-2.0"},
}
CREATIVE_OPENAI = "https://api.openai.com/v1/images/"
CREATIVE_GEMINI = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
CREATIVE_XAI = "https://api.x.ai/v1/"
CREATIVE_VIDEO_MODEL = "grok-imagine-video-1.5-lite"
CREATIVE_VIDEO_PRICE = .0325
CREATIVE_MUSIC_URL = "https://generativelanguage.googleapis.com/v1beta/interactions"
CREATIVE_MUSIC_REVISION = "2026-05-20"
CREATIVE_MUSIC_MODELS = ("lyria-4", "lyria-3.5")
CREATIVE_MUSIC_PRICES = (.10, .08)
CODER_MODELS = {"middle": "gpt-6.1-terra", "light": "gpt-6.2-sol", "strong": "gpt-6.3-astra"}
CODER_PORT = 8086
CODER_BYTES = 64 * 1024 * 1024
CODER_SOUND_BYTES = 36 * 1024 * 1024
CODER_VIEWPORT = {"width": 1280, "height": 800}
CODER_HTTP_PORT = 8181

# ---- 走街、下棋 ----
PLAY_PORT = 8085
SITES_PORT = 8086
PLAY_POLL_SECONDS = 2
PLAY_REQUEST_BYTES = 4096
