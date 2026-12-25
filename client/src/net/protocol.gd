class_name Protocol
## 与身体的协议常量（第 2 版，11-19）。事实来源是 dfy 的 `docs/桌宠客户端交接.md`，那边改了这里在同一个提交里跟着改
## （tests/test_client_contract.py 核对：T_* 正好是身体收发的那一套，数和字符串两边一样）。
## 客户端只管面对面：三条线（文字、声音、图像）两头各管自己那一头，两头都开着才通（dfy 的 docs/新框架/客户端状态.html）。

const VERSION := 2

# 客户端 → 身体
const T_HELLO := "hello"
const T_PRESENCE := "presence"
const T_PRIVACY := "privacy"
const T_SAY := "say"
const T_KNOCK := "knock"
const T_GIVE := "give"  # 他那头给什么：画面（屏幕 / 摄像头 / 不给）、麦克风、放不放她的声音
const T_HISTORY := "history"  # 两个方向都用：客户端要、身体回 lines
const T_ASK := "ask"  # 要身体替客户端问一道判断、写一段字
const T_SCENE := "scene"  # 一份：通话里挑出来的，或者回身体的 look
const T_SPOKEN := "spoken"  # 一条气泡放完了
const T_DROPPED := "dropped"  # 插话后没放的那几条

# 身体 → 客户端
const T_ACK := "ack"
const T_HERE := "here"
const T_STATE := "state"
const T_TYPING := "typing"
const T_BUBBLE := "bubble"
const T_HUSH := "hush"  # 他插话了：还没开始放的先别放
const T_CALL := "call"  # 开 / 关通话：see / hear 是她那头收不收画面、声音
const T_LOOK := "look"  # 要一份当下的（心跳）
const T_SAW := "saw"  # 她看到了上一份（通话里挑出来送的）：可以送下一份了
const T_KNOCK_RESULT := "knock_result"
const T_POSE := "pose"
const T_POINT := "point"  # 框出一块
const T_ANSWER := "answer"  # 回 ask
const T_REJECTED := "rejected"

const VOICE_FORMAT := "wav"  # bubble 带的语音（voice）只认这一种格式

# 他那头给的画面（give 的 image；空串是不给）
const GIVE_SCREEN := "screen"
const GIVE_CAMERA := "camera"

# 一份（scene）为什么送（why）
const WHY_FIRST := "first"  # 通话刚开（或她那头刚改了收什么）、不问"重要吗"直接送的第一张
const WHY_CHANGED := "changed"  # 画面有了变化、判成重要的
const WHY_DUE := "due"  # 隔到了她那一档的上限、一直没送过：送一份当下的（画面没怎么变，或只有声音）

# 通话的节奏（call 的 min_gap / max_gap，秒）：她挑的专注度换成的两个数，身体带来；没带时用这两个（"跟着"那一档）
const CALL_MIN_GAP := 45  # 两份之间最少隔多久：变得再快，没到也先不送
const CALL_MAX_GAP := 300  # 最多隔多久：一直没送过，到了就送一份当下的

# ask 问什么（what）
const ASK_IMPORTANT := "important"  # 这张值不值得送给她（before 是她上次看到的，now 是这张）
const ASK_TO_HER := "to_her"  # 这段人声是不是在对她说
const ASK_WRITE_PICTURE := "write_picture"  # 把一张画面写成一两句
const ASK_WRITE_SOUND := "write_sound"  # 把一段声音写成听写和"听起来是什么"
const ASK_BUSY_MAX := 4  # 同时在问的最多几个；再来的身体回"太快了"
const ASK_PER_MINUTE := 60  # 一分钟里最多问几次

# 一份里的图和字（scene，交接文档 scene 一节）
const MAIN_MAX_PIXELS := 1920 * 1080  # 主图（也是 say 带的画面、ask 带的图）最多多少像素，超了等比缩
const MAIN_ASPECT_MIN := 0.3333  # 主图宽 / 高在这之间：手机竖着拍、带鱼屏都算
const MAIN_ASPECT_MAX := 4.0
const BOARD_MAX_PIXELS := 1690000  # 之前几张拼成的小图最多多少像素
const BOARD_ASPECT_MIN := 0.95  # 小图宽 / 高在方形到 16:9 之间
const BOARD_ASPECT_MAX := 1.8
const SCENE_LINES_MAX := 30  # 攒着的字、这段时间的声音写成的字各最多几条
const SCENE_AGO_MAX := 3600  # 一条字最早是几秒前的（再早的身体不收）
const SCENE_TEXT_MAX_CHARS := 600  # 一条字最多几个字
const SOUND_FROM_ROOM := "room"  # 一份里一段声音是哪一路录的（sound 的 from，11-26）：麦克风
const SOUND_FROM_COMPUTER := "computer"  # 电脑里放出来的
const LOOK_TIMEOUT_SECONDS := 10  # 身体要一份只等这么久，过了再回会收到 rejected
const SCREEN_MAX_BYTES := 8 * 1024 * 1024  # 一张图解码前最多多少字节

# 交给身体写字的声音（ask 的 write_sound）：16 位单声道裸 PCM
const SOUND_RATE := 16000
const SOUND_MAX_SECONDS := 30  # 一段最长多久；一直有声音就这么长切一段

# 她的话放完了回 spoken、插话后丢下的回 dropped
const DROPPED_MAX := 50  # 一条 dropped 最多报几段
const SPOKEN_GRACE_SECONDS := 10  # 身体给每条定的截止：排在前面的放完、它自己放完，再等这么久

# 框出一块（point）
const POINT_SECONDS := 6  # 身体没带 seconds 时停多久

# 敲门的结果（knock_result 的 result）
const KNOCK_CAME := "came"
const KNOCK_SAID := "said"
const KNOCK_STAYED := "stayed"
const KNOCK_ASLEEP := "asleep"
const KNOCK_RESTING := "resting"

# 四类动作；前三类每类最多 LIMIT_PER_CATEGORY 个
const CAT_EXPRESSION := "expression"
const CAT_MOTION := "motion"
const CAT_REACTION := "reaction"
const CAT_POSE := "pose"
const ACTION_CATEGORIES := [CAT_EXPRESSION, CAT_MOTION, CAT_REACTION, CAT_POSE]
const LIMITED_CATEGORIES := [CAT_EXPRESSION, CAT_MOTION, CAT_REACTION]
const LIMIT_PER_CATEGORY := 5
const EXPRESSION_DEFAULT := "平常"

# 设备与 say 的限制
const DEVICE_MAX_CHARS := 20
const SAY_MAX_CHARS := 2000
const SAY_AGO_MAX := 3600  # say 的 ago：他开口最早是几秒前（再早的身体按 3600 算）

# 一份没拍成的原因（scene 的 refused）
const REFUSED_OFF := "off"
const REFUSED_BLOCKED := "blocked"
const REFUSED_ABSENT := "absent"
const REFUSED_FAILED := "failed"

# 连接
const AUTH_HEADER_PREFIX := "Authorization: Bearer "
const RECONNECT_MIN_SECONDS := 1.0
const RECONNECT_MAX_SECONDS := 30.0
const SAY_ID_PREFIX := "c-"
const SAY_ID_BYTES := 16  # 随机部分，编码成 32 个十六进制字符
const SCENE_ID_PREFIX := "s-"
const SCENE_ID_MAX := 40  # scene 的 id 最长几个字符
const ASK_ID_PREFIX := "a-"
## 同一个设备名的新连接顶掉旧连接时，旧连接收到的关闭码和原因（身体 dfy/pet.py）
const CLOSE_REPLACED_CODE := 1000
const CLOSE_REPLACED_REASON := "同一台设备有了新连接"

# 检查更新（11-08，不走通道）：服务器监视器的发布目录，主机名同通道地址、默认的 HTTPS 端口
const UPDATE_ROUTE := "/client/"
const UPDATE_MANIFEST := "latest.json"
const UPDATE_MANIFEST_PHONE := "latest-phone.json"  # 手机端的那一份（11-21）
# 她的状态（11-21，手机端的摘要页，不走通道）：监视器网页用的同一份数据和她的几张静帧，同一个主机
const VITALS_ROUTE := "/api/vitals"
const PET_ROUTE := "/pet/"
const PET_EXT := ".webp"


## 通道地址 → 服务器监视器的网址：wss://机器名:10000/ → https://机器名（没填地址是空的）
static func site(body_url: String) -> String:
	var parts := body_url.strip_edges().split("://", true, 1)
	if parts.size() < 2:
		return ""
	var host := parts[1].get_slice("/", 0).get_slice(":", 0)
	return "https://" + host if host != "" else ""
