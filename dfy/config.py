"""所有常量的唯一出处：模型、价格、阈值、时区、硬规则。业务代码不写死这些值。"""

from datetime import timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

# 它的生活时钟（快照里的"现在几点"、每日保险丝的日界线）。
LIFE_TZ = ZoneInfo("Asia/Tokyo")
# 生活日的日界线（dfy/tools/time.py 的 life_day）：过了零点还没睡不算第二天，到这个钟点才算。
# 和每天备份（BACKUP_AT）同一刻
DAY_STARTS = timedelta(hours=4, minutes=30)

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
DB_PATH = DATA_DIR / "events.db"
CHECKPOINT_EVENTS = 2000  # 常驻身体每折叠这么多条，保存一次可丢弃的状态，供下次启动补读
# 冷启动的种子（第 11 节）：他写的两份原文。镜像里不带，服务器上从检出目录只读挂进去
SEEDS_DIR = ROOT / "种子"
PROMPTS_DIR = Path(__file__).resolve().parent / "prompts"

# ---- JEV（经 OpenRouter）----
JEV_URL = "https://openrouter.ai/api/alpha/decisions"
JEV_MODEL = "typesafe/jev-1.14"  # 钉死版本号，不用别名
# 回答的置信度到这个值才算"很确定"（Answer.sure）：直觉有没有说法（第 8 节）；泄露、遮挡看 GUARD_BLOCK_P
JEV_CONFIDENCE_FLOOR = 0.7
# 泄露、遮挡：判"有"的概率到这个才拦，没判成照旧拦。原来"拿不准也拦"，实际过 0.3 就拦，11-03 误拦多（往群里说街景、
# 群里有人请它画画都被拦），用户定放到 0.5
GUARD_BLOCK_P = 0.5
# 每百万输入 token 的美元价，输出不计费（附录 A）。OpenRouter 返回 usage.cost 时以它为准。
JEV_PRICE_PER_M_INPUT = 0.042
# 判断接口（dfy/core/judge.py）：每样材料最多给这么多字，不给整段会话
JUDGE_CLIP = 800

# ---- Claude（夜里的校对员，dfy/nightcheck.py）----
# .env 里有这个 key 才接校对员；没有就照旧 done 直接睡
ANTHROPIC_KEY_ENV = "ANTHROPIC_API_KEY"
ANTHROPIC_URL = "https://api.anthropic.com/v1/messages"
CLAUDE_MODEL = "claude-opus-5-5"
CLAUDE_API_VERSION = "2026-10-21"  # anthropic-version 请求头
CLAUDE_FALLBACK_BETA = "server-side-fallback-2026-07-01"  # 拒答时服务端换模型重跑（请求体 fallbacks: "default"）
# 没有服务端换模型重跑的：请求里不带 fallbacks 和上面那个 beta 头（官方：Haiku 5.5 拒答没有服务端兜底）
CLAUDE_NO_FALLBACK_MODELS = frozenset({"claude-haiku-5-5"})
# 思考挡（11-04 用户定：额度用不完，从 medium 提到 high）。high 读几万字要久一些，时限按 LLM_DEADLINE_SECONDS，等的时候刷存活信号
CLAUDE_EFFORT = "high"
CLAUDE_MAX_TOKENS = 16000  # 思考也算在里面
# 每百万 token 的美元价（Anthropic 定价，2026-10）。read 读缓存，write 写缓存（5 分钟那种，输入价的 1.25 倍）
CLAUDE_PRICES = {
    "claude-opus-5-5": {"in": 4.0, "out": 20.0, "read": 0.2, "write": 5.0},
    "claude-sonnet-5-5": {"in": 2.0, "out": 10.0, "read": 0.2, "write": 2.5},
    # 官方定价页 2026-11：提示在 10 万 token 以内的价（缓存读 0.1 倍、5 分钟缓存写 1.25 倍）。超过 10 万 token 的提示价更高
    # （0.50 / 2.50）。替客户端把画面写成一句用它（dfy/relay.py，WRITE_PICTURE_CLAUDE_MODEL）
    "claude-haiku-5-5": {"in": 0.10, "out": 0.50, "read": 0.01, "write": 0.125},
}
CLAUDE_SEARCH_PRICE_USD = 0.01  # Claude 的网页搜索每次 1 美分（每 1000 次 10 美元），抓取只算 token
NIGHT_CHECK_MAX_FINDINGS = 8  # 校对员一次最多说几条
NIGHT_CHECK_MAX_CHATS = 2  # 大睡整理期间最多向校对员追问/商量几轮（方案 A 硬上限）
NIGHT_CHECK_BEAT_SECONDS = 30  # 等校对员时隔多久刷一次存活信号（dfy/nightcheck.py）
NIGHT_CHECK_ENABLED = False  # 大睡整理默认不接外部校对员（12-03 定：去外部审视、日记归她自己；回放看启动清单，旧档案看段内事件）

# ---- 帮手：看图、校对员、子代理交给谁（11-04 用户定）----
# .env 的 DFY_ASSIST：不填时有 ANTHROPIC_API_KEY 就是 claude；deepseek 或 ASSIST_PROVIDERS 里别的名字就换过去；
# off 全关（看图回到 flash）。改了 docker compose up -d body。
ASSIST_ENV = "DFY_ASSIST"
ASSIST_CLAUDE, ASSIST_OFF = "claude", "off"
# 兼容 OpenAI 接口的几家：校对员和子代理走它。接别家就在这儿加一行（url、key_env、model、
# prices 是每个模型每百万 token 的 hit / miss / out，extra 是这家要多带的请求字段）。
# look 填了就由这家细看图（那个模型、思考挡），没填看图回到 flash。
# 用 gemini：校对员、子代理 Neon，看图 Helium（拿 20 张线上真图和上一代 Hydrogen 比过：minimal 挡抄字、数数不比它差，
# 一张便宜三分之一多；比法在 scripts/look_compare.py）。Gemini 的这个接口里 completion_tokens 不含思考，思考按总数减输入算（dfy/llm.py）。
# 价照谷歌定价页；Neon 的提示超过 20 万 token 另有更贵的一档，这里没算。
# bill 是钱付给哪家，监视器的花费按它和别的调用合成一行（dfy/monitor.html 的 PROVIDERS）；调用记录里记的是这儿的名字
ASSIST_PROVIDERS = {
    "deepseek": {"bill": "deepseek", "url": "https://api.deepseek.com/chat/completions", "key_env": "DEEPSEEK_API_KEY",
                 "model": "deepseek-flash", "prices": None,  # prices 是 None：按 DeepSeek 的峰谷价算
                 "extra": {"thinking": {"type": "enabled"}, "reasoning_effort": "high"}},
    "gemini": {"bill": "google", "url":"https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
               "key_env": "DFY_GEMINI_KEY", "model": "gemini-4-neon",
               "prices": {"gemini-4-neon": {"hit": 0.15, "miss": 3.0, "out": 15.0},
                          "gemini-helium": {"hit": 0.075, "miss": 1.5, "out": 7.5}},
               "extra": {"reasoning_effort": "high"},
               "look": ("gemini-helium", "minimal")},
}
CLAUDE_MONTH_BUDGET_USD = 95.0  # 用户一个月 100 美元，当月过期；留 5 美元余量。当天能花多少 = 本月剩下的 ÷ 剩下的天数
LOOK_CLAUDE_MODEL = "claude-sonnet-5-5"  # 看图（11-04 用户定 Sonnet 5.5）；额度不够、调用没成就退回 flash
LOOK_CLAUDE_EFFORT = "low"
# 替客户端把判成不重要的画面写成一句（dfy/relay.py）：先 Haiku，Claude 额度用完、没成就 DeepSeek flash（LOOK_MODEL）。
# 11-20 拿试跑的 8 对真画面比过：Haiku 1280×720 每次约 0.00037 美元、要紧的变化都写到；640×360 更便宜但漏了睁眼闭眼；
# Gemini 最细档每次 0.00186。low 也会想一两百 token，上限要留出来
WRITE_PICTURE_CLAUDE_MODEL = "claude-haiku-5-5"
WRITE_PICTURE_CLAUDE_EFFORT = "low"
WRITE_PICTURE_MAX_TOKENS = 1500  # 含思考
HELPER_MODEL = "claude-opus-5-5"
CODEX_TIMEOUT = 120  # 帮手每轮的秒数；画图沿用 DRAW_DEADLINE_SECONDS
HELPER_EFFORT = "high"
HELPER_MAX_TOKENS = 16000
HELPER_TASK_USD = 2.0  # 一件事最多花多少
HELPER_MIN_USD = 0.3  # 当天剩的不到这么多就不接新的事
HELPER_RESERVE_USD = 0.8  # 当天留给夜里校对员的，子代理不动
HELPER_MAX_STEPS = 40  # 一件事最多想多少轮
HELPER_MAX_MINUTES = 60  # 一件事最多做多久
HELPER_TASK_CHARS = 8000  # 交代一件事最长多少字
HELPER_REPORT_CHARS = 40000  # 计划书最长多少字：存进工作室的文件，她自己去读，不整份推给她
HELPER_PLAN_HEAD_CHARS = 600  # 告诉她计划书写好了时，带上开头这么多字
HELPER_PLAN_DIR = "帮手的计划"  # 计划书放进工作室的哪个目录
STUDIO_TEXT_BYTES = 100_000  # 「工作室·读」能打开的文字文件上限，与 studio.workspace.MAX_TEXT_BYTES 对账
# 帮手在工作室里只看不动手：列文件、读文件、看图、读手册、查自制工具的声明。写文件、跑程序、开任务都不给
HELPER_STUDIO_TOOLS = frozenset({"files", "read", "view", "manual", "tools_check"})
HELPER_RESULT_CHARS = 20000  # 给子代理的单条工具结果最长多少字
HELPER_LOG_CHARS = 2000  # 事件表里每轮的正文、参数、结果留多长
HELPER_IMAGE_BYTES = 3_500_000  # 给子代理看的图最大多少（Claude 单张上限 5MB，base64 之后）
HELPER_RETRIES = 2  # 429 / 5xx 再试几次
HELPER_RETRY_SECONDS = 5
HELPER_NUDGE_AT = 0.85  # 用到上限的这个比例，提醒它收尾

# ---- DeepSeek ----
DEEPSEEK_URL = "https://api.deepseek.com/chat/completions"
# 搜索 / 抓取（10-27 核实：普通 HTTP 接口，不是会话里的内置工具；按成功次数计费，和 token 无关）
DEEPSEEK_SEARCH_URL = "https://api.deepseek.com/v1/tools/search"
DEEPSEEK_FETCH_URL = "https://api.deepseek.com/v1/tools/fetch"
SEARCH_COUNT = 3  # 一次要几条（API 允许 1–50；进会话的结果有上限，默认少要点）
SEARCH_MAX_COUNT = 10
SEARCH_QUERY_CHARS = 128  # 查询最长多少字（API 限制）
FETCH_URL_CHARS = 8192  # 网址最长多少字符（API 限制）
FETCH_CONTENT_CHARS = 20_000  # 取回来的一页最多存这么多字进档案（进会话的还会再截）
SEARCH_PRICE_USD = 0.00075  # 每 1000 次 0.75 美元；现在免到 2026-11-01，先按标价记，宁可多算
MIN_REASONING_EFFORT = "low"  # 最低思考挡：看图、JEV 替身（10-25 从不思考拉到 low）
REASONING_TOKENS = 1500  # 思考算在 max_tokens 里，最低挡各上限另加这些；low 档实测 90–890（10-25 服务器）
PERCEIVER_BACKUP_MODEL = "deepseek-flash"  # JEV 替身：最低思考挡 + JSON
BACKUP_MAX_TOKENS = 600
# 深度档（第 3 节）：≥ DeepSeek 高思考。冷启动写自传用它
DEEP_MODEL = "deepseek-flash"  # 不用 v4-pro；和会话同一个模型，靠思考档位分开
DEEP_REASONING_EFFORT = "high"
DEEP_MAX_TOKENS = 8000
DEEP_ATTEMPTS = 2  # 输出坏了最多试几次
PERSONA_MIN_DAYS = 2  # 改人格引用的来源至少跨几天（更新阻力的硬规则）
DEEP_LINE_CHARS = 500  # 翻档案（recall / read_day）、看群时一句最多看多少字，超出的只看开头（群里 99.9% 的消息不到 350 字）
AGREEMENT_AHEAD_DAYS = 2  # 约定到期前几天起，开新一段的第一条里提一句；更远的不提，要看自己翻约定（11-13 用户定：
#   长远的约定天天摆在眼前，分量会看错；完全不提，三天后的事中间两天又没影）
NIGHT_FACTS_LINES = 80  # 大睡那次整理的材料里"上次整理以后做了什么"最多列多少行
NIGHT_DIALOGUE_LINES = 1000  # 大睡那次整理回看今天：和他的对话最多列多少句（多了只列最近的，更早的照实说有几句）
RECENT_CHECKED = 5  # 最近有结果的约定留几条（旧身体：最近核对过的预测）
SHARE_TTL = timedelta(days=3)  # （旧身体）待说池里的放多久没说就过期：迁移照它算
# 翻档案（第 9 节，dfy/recall.py）：按词重合初筛
RECALL_HITS = 8  # 挑几句最像的
RECALL_CONTEXT = 2  # 每句带前后几句
RECALL_LINES = 40  # 一共最多交回多少句
# 搜索 / 抓取（dfy/web.py）一次最多等多久（秒，墙钟总时长，同 llm._post）。调用期间同样不写事件：最坏约两倍，
# 加上节流也要短于 ALIVE_STALE（tests/test_alive.py）
WEB_DEADLINE_SECONDS = 60
# 一次模型调用最多等多久（秒，墙钟总时长，见 llm._post）。按角色分：感知、反射要快，慢了就退替身或照实说；
# 会话的一轮给得长些。一次调用期间不写事件，存活信号也就不刷新：最坏约两倍时限（llm._post 快到点时又卡一次读超时），
# 加上存活信号的节流，要短于 ALIVE_STALE，免得一次慢调用就被健康检查杀掉（tests/test_alive.py 守着这条）。
# 没列的角色用 LLM_DEADLINE_SECONDS：冷启动的深度档不在常驻主循环里；校对员等的时候自己刷存活信号（dfy/nightcheck.py），
# 时限在下面的 LLM_BEATING_DEADLINES。
# relay：替客户端写画面（Haiku，没成再 flash，dfy/relay.py）。一次最坏约两倍，两次加起来要在客户端放弃（ask 等 90 秒，
# client/src/net/body_link.gd 的 ASK_GIVE_UP_MS）之前了结，不然身体这边的问话名额（PET_ASK_BUSY_MAX）被白占着
LLM_DEADLINES = {"awake": 150, "hand": 20, "perceive": 30, "reflex": 20, "look": 60, "glance": 60, "relay": 20, "picks": 15}
LLM_DEADLINE_SECONDS = 300
# 等的时候自己刷存活信号的调用，时限不受 ALIVE_STALE 约束。校对员：Neon 高思考挡读整理前后的全部材料，
# 11-29 收尾那次 300 秒没等到，放宽到 10 分钟
LLM_BEATING_DEADLINES = {"night_check": 600, "night_check_chat": 600}
JEV_DEADLINE_SECONDS = 15  # JEV 一次判断最多等多久；挂了退替身
LLM_CONNECT_SECONDS = 10  # 建连接最多等多久（算在总时限里；搜索 / 抓取也按它）
LLM_RETRIES = {"hand": 1, "look": 1, "glance": 1, "perceive": 1}  # 短调用遇到 429 / 5xx 再试几次（每次单独记一笔）
LLM_RETRY_SECONDS = 2  # 再试之前歇多久
# JEV 熔断（第 8、13 节）：连着失败这么多次，就这么久不问它（反射直接走替身，直觉没有，不出网）；替身同样
JEV_BREAKER_FAILURES = 2
JEV_BREAKER_COOLDOWN = timedelta(minutes=5)

# 每百万 token 的美元价（高峰价；低峰减半）。来源：DeepSeek 官方定价页，2026-10-24。
DEEPSEEK_PRICES_PEAK = {
    "deepseek-flash": {"hit": 0.006, "miss": 0.3, "out": 1.2},
    "deepseek-v4-pro": {"hit": 0.044, "miss": 1.32, "out": 3.96},
}
DEEPSEEK_OFFPEAK_FACTOR = 0.5
# 高峰：工作日 UTC 01:00–04:00、06:00–10:00。中国法定节假日也是低峰，
# 这里没接节假日表，按高峰算，只会高估花费。
DEEPSEEK_PEAK_HOURS_UTC = ((1, 4), (6, 10))

# ---- 身体 ----
TYPING_SECONDS_PER_CHAR = 0.5  # 打字延迟（11-05 用户定，从 0.25 放慢）
TYPING_SECONDS_PER_LETTER = 0.1  # 英文字母、数字、半角符号和空格：一个字母就敲一下，网址也按这个算
TYPING_PAUSE_SECONDS = 1.5  # 两条之间的停顿
RECENT_DIALOGUE_TURNS = 100  # 状态里留最近几句对话；（旧身体）一段聊天超过它，身体信号说"这段聊得很长了"
CHAT_GAP = timedelta(minutes=30)  # 相邻两句隔得比这久，就不算同一段聊天（身体信号"上下文占用"，第 7 节）

# ---- 会话（dfy/core/）：她自己调工具；程序只守物理定律 ----
AWAKE_MODEL = "deepseek-flash"
AWAKE_EFFORT = "high"  # 平时的思考挡（10-31 用户定：low 挡记错事、抬杠太多，提到 high）
AWAKE_MAX_TOKENS = 12000  # 思考算在 max_tokens 里；11-28 放宽到 12000，给大睡整理和长思考留足余量
HAND_MODEL = AWAKE_MODEL  # 同步手脚执行层（dfy/core/executor.py）：不思考 deepseek-flash，只把自然语言意图译成精准参数
HAND_MAX_TOKENS = 800
HAND_RETRIES = 1  # 参数校验被拒时，手脚层静默自纠重试上限
HAND_TEXT_TOKEN = "$TEXT"  # 原文透传占位符（程序层机械替换，手脚层不改字）
HAND_PREVIEW_CHARS = 32  # 提示手脚层原文开头时的极短预览长度（仅辨识类型，避免模型照抄截断预览；画画给全文）
HAND_RECENT_MESSAGES = 15  # 手脚层翻译「群 / 聊天」块时，在 user prompt 里附带最近看过的消息条数
HAND_RECENT_PICTURES = 12  # 手脚层翻译「画画 / 收藏」和「聊天」里说到图的意图时，附带最近看过的多少张图
HAND_RECENT_CHARS = 80  # 手脚层附带的近期消息里，每条正文截断到多少字
TURN_ATTEMPTS = 2  # 一轮没想成（调模型出错），同一条刺激最多调几次；之后等下一件事，不死循环
# DeepSeek HTTP 400 Content Exists Risk 自动剥离脱困（dfy/core/model_turn.py 的 Request）：
# 上一轮 assistant 之后未遮蔽的 user/tool 消息不超过这么多条时，从最新往前逐条遮蔽重试；
# 超过这么多条（如积压多条失败刺激）时，先整批遮蔽除最新一条外的积压、保住最新消息，再按需遮蔽最后一条
CONTENT_RISK_SINGLE_LIMIT = 3
IDLE_DRIFT = timedelta(hours=1)  # 清醒期（awake）旧档案里的走神上限：只有监视器看那时的档案时算"最迟"（现在补位的是心跳 HEART_GAP）
TOOL_RESULT_CHARS = 4000  # 一眼能看多少：单条工具结果一屏给这么多，剩下的用 more 接着看（dfy/kernel/results.py）
RESULT_TAIL_TOOLS = ("studio_run", "studio_my_")  # 结尾比中间要紧的（跑程序：退出状态、报错在最后）：一屏留头尾
CHATTING_WITHIN = timedelta(minutes=2)  # 醒着且这么久以内说过话或读过他的消息：新消息直接读完并看图。群也按它：这么久以内在这个群
# 说过话或自己看过。11-27 从 5 分钟改成 2 分钟（他定，私信和群一样）
DM_SETTLE = timedelta(seconds=30)  # 他在聊天软件上连着发：判断接口说没说完（或挂了）就等他停这么久没新消息，再交给她（11-18 他定）
JUDGE_EARLIER_LINES = 6  # 判断接口判"他说完了没有"、替客户端判画面重要吗时，给它看新来的之前几句

# ---- 记忆与夜里（设计文档第 9 节）----
# 笔记本是第一步之前的记忆层（旧档案）：身体不再写它，只在迁移里用到这几个常数。
PINNED_CHARS = 4000
NOTE_CHARS = 3000  # 一页纸就这么大：比单条工具结果上限小，note_read 一眼能看完一整页
NOTE_WEB = "网上"  # 来源是网上的页：不能随身，不能拿来改人格（防注入）
# 记忆分成几层（设计文档第 9 节）：笔记本和长期愿望换成下面四样。
# 长期记忆和学到的都是整段替换的一份文档；日记一天一篇；约定一张带日期的单子。
RECALL_LAYER_HITS = 3  # recall 时在长期记忆、学到的、日记里挑几份最像的
# 仿生记忆分层与既视感被动召回（dfy/memview.py、dfy/dejavu.py）
MEMORY_SURFACE_DAYS = 7  # 普通（care=常）条目留在表层 system 的近因天数
MEMORY_LIGHT_DAYS = 2  # 浅印象（care=轻）留在表层的近因天数
MEMORY_CLUSTER_MIN = 4  # 同一小节超过多少条旧条目时，在表层折叠为 1 行主题索引
MEMORY_MAX_SURFACE_IN_SECTION = 4  # 单个密集老旧小节在表层最多展开几条近因/重条（其余折叠提示）
DEJAVU_MIN_SCORE = 5.2  # 普通（care=常）深海记忆触发既视感浮现的最低共振分（每处最多 1 分，不乘时间衰减）
DEJAVU_LIGHT_MIN_SCORE = 8.0  # 浅印象（care=轻）需更高共振才浮现，防垃圾噪音刷屏
DEJAVU_HEAVY_MIN_SCORE = 4.0  # 高在意（care=重）跨年唤醒更敏感
DEJAVU_MIN_OVERLAP = 4  # 至少命中几个不重复词/二字片段才算既视感
DEJAVU_MAX_ITEMS = 2  # 单轮 stimulus 最多顺带浮现几条旧记忆
DEJAVU_MIN_QUERY_CHARS = 6  # 太短的刺激（如“嗯”“好”）不触发既视感扫描
# ---- 内核（dfy/core/）----
CORE_BODY = "core"  # boot 记的 body；清醒期的旧档案记 "awake"
# 感受的三根指针（dfy/core/feel.py）。11-22 拿线上头两天的真轨迹整套调过一轮，只动现成的率（他定的目标：睡一觉能回到
# 睡觉的上限、又不要太快到；体力、精力要跟着变晚往下走）。照 11-21 那样的一天（做事 5 小时、歇 13 小时）：
# 精力早上 75，中午 60，傍晚 48，睡前 33；体力早上歇到 90，下午最高 40，睡前 35 以下；睡 8 小时两根都回到 75 上下。
# 11-24、11-27 她一天花的钱比那时多了，每美元跟着降（见 FEEL_ENERGY_PER_USD），要的还是这条走势
# 这一组率改了只往后算：每次启动把当时的记进 boot，以前的日子照当时的率，不重算（feel.Rates）。加一个新的率，那边也要加一项
FEEL_VIGOR_PER_KTOKEN = 0.35  # 体力：她自己每新读、新写一千 token 掉多少（身体替她看图、听声音用的别家模型的 token 不算，dfy/core/feel.py）。
# 11-21 他定乘 3（原来 0.12）：和她的体感对不上，她自己估干 18 分钟掉 20 来点，那时实际只掉 6 点。
# 11-27 从 0.36 涨到 0.47、图降到 0：看群、去工作室一次只掉 0.2 到 0.8 点，歇一小时回的够看二十来次群；面对面每小时掉 26，
# 照 11-23 那次通话图约占四分之一，图不算以后字涨三成，面对面掉得差不多不变；12-13 降回 0.35 缓解平时工作室/看群消耗，配合图率 0.08 让面对面 30 体力撑满 3 小时
FEEL_VIGOR_PER_KTOKEN_IMAGE = 0.08  # 体力：新读的里面图占的那部分，每千 token 掉多少（11-23 他定图单独打折；11-24 从 0.09 降到 0.03，11-27 降到 0，12-13 结合双向联动的夜间曲线校准）。
# 图不管她看得多细，在模型那边都是固定的数：一张主图约 970 个，和读一千五百字一个价。通话里每一轮都带图，
# 面对面掉得多一大块是图；图降下来，字的率才能涨、又不把面对面一起拉快
FEEL_SENSED_TOKENS_PER_CHAR = 0.65  # 面对面时替她写的画面和声音的字，照图的率算体力（11-28 他定）：字数折成 token 用这个。
# 11-21 到 11-27 通话里推给她的字一共 41 万字、读了约 26 万 token（DeepSeek 一个汉字约 0.64 个）。
# 那几段读字掉的体力约一半是这些字；照图算以后 11-27 晚上那段一小时从 30 掉到 20 上下
FEEL_VIGOR_REST_PER_HOUR = 26.0  # 体力：歇着时体力为 0 的快充速率（按当前体力线性降到 HIGH，12-07 改为快充：
# 低体力时前半段迅速缓过来，过 50 后放缓，体力 50 时仍为 15/h、不轻易冲上 80；旧 boot 没记 HIGH 时照原恒定 15/h 算）
FEEL_VIGOR_REST_HIGH_PER_HOUR = 4.0  # 体力：歇着时体力趋近 100 的涓流速率（平衡点 118.2 > 100，连续歇仍可触及 100 叫起）
FEEL_VIGOR_REST_RAMP_MINUTES = 10.0  # 体力：自主歇着，回的速度从 0 匀速提到最快要连续安静这么多分钟；中途被叫起来就从头提。
# 对话、面对面里几十秒的停顿几乎不回，歇几分钟回一点，满了以后等于少算一半的提速时间；强制歇一上来就是最快
FEEL_VIGOR_REST_WARMUP_MINUTES = 0.0  # 体力：自主歇着头这么多分钟一点不回（提速之前的死区），现在不用；以前的启动记着 3 或 10
FEEL_VIGOR_SLEEP_PER_HOUR = 34.0  # 体力：睡着时体力为 0 的快充速率（12-07 调到比歇着快一档，符合彻底闭眼睡觉更解乏的直觉；
# 仍受 FEEL_SLEEP_CAP 封顶，大睡时长仍由精力决定；旧 boot 没记 HIGH 时照原恒定 9/h 算）
FEEL_VIGOR_SLEEP_HIGH_PER_HOUR = 6.0  # 体力：睡着时体力趋近 100 的涓流速率（体力 50 时为 20/h）
FEEL_SLEEP_CAP = 75.0  # 睡觉最多把体力、精力送回这里，到了就不再涨（11-22 他定要上限；睡前已经高过它的不往回拉）。
# 定 75 不定 60：一天要从它走到"困"，75 时上午有点多、下午舒服、晚上困；60 时下午三四点就开始困
FEEL_ENERGY_PER_USD = 55.0  # 精力：每花一美元掉多少（睡着时花的不算，只算大脑 awake 账单）。醒着自己掉的只在做事时走、歇着不走，一天实际只有 2 到 6 点，
# 所以主要靠这一项：平常一天 0.6 到 0.75 美元，睡前落到 30 上下，花到 1 美元还剩十几点。试过 38，傍晚还有五十来点，太慢
# 11-27 照全量三美元/天定 12；11-28 摘掉 Claude 后升到 21；12-19 新模型方案后外部降本，改为只算大脑模型（保留 DeepSeek 周末/夜间半价更耐耗）并按他拍板调到 55
FEEL_ENERGY_BRAIN_ONLY = True  # 精力只按大脑模型（ev.MODEL_CALL 且 role=="awake"）的实际账单美元掉，画画/作曲/感官/帮手/手脚不再干扰精力
# 另一根低于下界时加速消耗，高于上界时减慢。四个幅度分别是归零时的加成和满格时的折扣。
FEEL_CROSS_LOW = 40.0
FEEL_CROSS_HIGH = 60.0
FEEL_VIGOR_FROM_LOW_ENERGY = 0.5
FEEL_VIGOR_FROM_HIGH_ENERGY = 0.2
FEEL_ENERGY_FROM_LOW_VIGOR = 0.5
FEEL_ENERGY_FROM_HIGH_VIGOR = 0.3

FEEL_ENERGY_DRIFT_PER_HOUR = 1.5  # 精力：刚大睡醒时，醒着每小时自己掉多少
FEEL_ENERGY_DRIFT_RAMP_HOURS = 12.0  # 精力：离上次大睡每过这么久，醒着掉的速度多一倍
FEEL_ENERGY_SLEEP_PER_HOUR = 2.3  # 精力：刚睡着时每小时回多少。11-25 他定一觉睡九个小时上下（23 点睡 8 点醒）：3.2 时睡前二三十的她
# 六七个小时就回满，九十点睡、凌晨四五点醒。现在睡前 33 睡 8 小时、睡前 21 睡 9 小时出头回到上限；回不满不会自己醒，所以
# 慢了只是睡得久。见底被强制睡的那一觉（8 小时）只回到 43
FEEL_ENERGY_SLEEP_RAMP_HOURS = 3.0  # 精力：睡了这么久，回的速度多一倍（睡得越久回得越快，小睡回得慢）
FEEL_ENERGY_REST_PER_HOUR = 0.0  # 精力：歇着每小时回多少。11-22 从 1 调到 0：她一天歇十三个小时，歇着回的把花钱掉的抵掉了大半；
# 歇只回体力，精力靠睡
CORE_TICK = timedelta(minutes=5)  # 主循环：没事时也隔这么久看一眼，指针到没到头
FORCED_REST_MINUTES = 30  # 体力到 0，身体强制歇多久（体力回满会先叫起来）
FORCED_SLEEP_MINUTES = 480  # 精力到 0，身体强制睡多久（精力回满会先叫醒）
SICK_ENDS = 5  # 判病了没有时，给判断接口看最近几次到头（每次几点、强制了什么、那时和结束时的数）
HEART_GAP = timedelta(minutes=30)  # 心跳（dfy/core/heart.py）：她安静了这么久、没有新的刺激来，补一次
QUIET_MAX_MINUTES = 60  # quiet(minutes=...) 定时抬头上限（分钟）；不回体力，只定几分钟后再抬头看一眼
FEEL_BIG_SLEEP_MINUTES = 180  # 实际睡满这么久，醒来前做大睡那次整理（只有它改人格和长期记忆）；做完了才算大睡，精力醒着掉的速度从这一刻起算
TIDY_MAX_TURNS = 40  # 整理最多想这么多轮，还没调 tidy 收尾就由身体替她收（算没整理完）；先给一个能跑的数

# 脑子的余量按它算满格（dfy/core/feel.py）：上一轮的 prompt_tokens 占到这么多，余量到 0，身体强制整理。
# 模型的窗口是 1M（附录 A，10-24 核实），这条线定在一半；监视器的上下文表盘也按它算满
CTX_FORCE = 500_000
# 安静了 HEART_GAP、这一段又过了这么多 token：心跳里多一句想整理的感觉，整不整理由她（dfy/core/feel.py 的 tidy_urge）。
# 每想一轮都要把整段重读一遍，趁闲着收掉能省下后面的重读
TIDY_URGE_TOKENS = 100_000
# 眼前带着的图也占脑子：这一段会话的图发给模型时一共这么重（base64 以后的字节数），余量同样到 0、身体强制整理，
# 从这以后的请求里图只留一句话（dfy/core/model_turn.py 的 Request）。看过的图每一轮都整包重发，DeepSeek 整个请求体收到 50 MB 为止
# （11-21 线上撞到：49.3 MB 的过了，50.0 MB 的回 413），这条线留出文字和下一轮新来的图的地方
CTX_FORCE_BYTES = 40_000_000
# 面对面/长会话分批卸掉较早的图（dfy/core/model_turn.py 的 trim_old_images，记 ev.FORGET images_before）：
# 12-08 线上 86 分钟面对面塞进 494 张图（32MB / 234k token），把短思考从 1.4s 拖慢到 4.1~8.7s 且重读成本高；
# 越过 CTX_IMAGE_TRIM_BYTES 时一次性把较早的图换成文字占位、只留最近 CTX_IMAGE_KEEP_IMAGES 张，
# 既压低请求体和图片 token，又避免每轮滑窗清图打碎 DeepSeek 前缀缓存
CTX_IMAGE_TRIM_BYTES = 12_000_000
CTX_IMAGE_KEEP_IMAGES = 16
# 迁移旧档案（dfy/migrate.py）：迁过来的随身页一共最多带这么多字，给它以后自己写的随身页留出地方。
# 带不下的那几页照样写进笔记本、只是不随身，醒来时照实告诉它
MIGRATE_PINNED_CHARS = 3000


# ---- 它手机上的聊天软件（第 6 节"送到哪"，dfy/phone.py）：回他走他最近一条私信来的那个 ----
CHAT_APP = "discord"  # 默认的那个：事件里没记 app 的都是它（旧档案），说话、回执也不另标
CHAT_APP_NAMES = {"discord": "Discord", "qq": "QQ"}  # 回执、消息旁边怎么称呼
QQ_PREFIX = "qq:"  # QQ 上的消息编号、群、人一律带这个前缀，和 Discord 的纯数字不撞

# ---- Discord（第 14 节）：官方 Bot，只和他私信；token 和他的用户 ID 在 .env ----
DISCORD_MESSAGE_LIMIT = 2000  # Discord 一条消息的长度上限
DISCORD_SEND_TIMEOUT_SECONDS = 15
DISCORD_READY_TIMEOUT_SECONDS = 30  # 启动时等多久连上
DISCORD_RETRY_MIN_SECONDS = 5  # 连接整个断了（登录失败等），隔多久重连；连不上就翻倍
DISCORD_RETRY_MAX_SECONDS = 300  # 重连间隔最长这么久
DISCORD_TYPING_REFRESH_SECONDS = 8  # "正在输入"一次只亮 10 秒左右，还有话没发完就按这个间隔重新点亮
DISCORD_REFERENCE_CHARS = 300  # 被引用的消息最多带多少字
DISCORD_MEDIA_CHUNK_BYTES = 65536  # 下载贴纸、链接预览时每次最多读取的字节
DISCORD_MEDIA_TIMEOUT_SECONDS = 30
DISCORD_GROUP_CHANNELS_ENV = "DISCORD_GROUP_CHANNELS"  # .env 里它进的群：逗号分隔的频道 ID；没有就只收私信

GROUP_CATCHUP_MAX = 500  # 连上时每个群最多往回补这么多条，再早的照实记一条"中间漏了"
GROUP_READ_FIRST = 15  # look_at_group 先给最新的几条（12-08 从 8 提到 15，减少刚聊完一小段就被截断），再早的说还有几条没看
GROUP_SCROLL = 20  # 「群·往前翻」一次再往前给几条
GROUP_SHIELD_CHARS = 3000  # 一批群消息过遮挡时最多交给 JEV 多少字（多了只判前面这些，后面的逐条判）
GROUP_JUDGE_SETTLE = timedelta(minutes=1)  # 群里来了新消息，等这么久（这一阵说完）再判有没有人在跟它说话
GROUP_CHAT_SETTLE = timedelta(seconds=8)  # 正在群里聊时，来新消息短等这么久合成一次交给 JEV（防连发、"图+话"被拆散孤判）
GROUP_JUDGE_GAP = timedelta(minutes=10)  # 同一个群两次判断至少隔这么久
GROUP_JUDGE_MESSAGES = 20  # 判的时候只看最近这么多条
GROUP_JUDGE_CHARS = 200  # 判的时候每条截到这么多字
GROUP_JUDGE_CONTEXT = 6  # 判群时附带新消息之前最近这么多条群聊（含她自己说的、发的图、戳人）
GROUP_JUDGE_CONTEXT_WINDOW = timedelta(minutes=20)  # 上文只取距首条新消息这么久以内的；她在这段内发过言就走"刚发过言"那道题
GROUP_JUDGE_QUOTE_CHARS = 120  # 判群上下文里，引用原文最多带这么多字
GROUP_REPORT_AT = (10, 50)  # 攒到这几个数时顺带告诉它一声（不叫醒它）；没看的最多算 GROUP_UNREAD_MAX 条
# 群里没看的只算最近这么久、最多这么多条，更早的过期：不算没看、不给看、往前翻也翻到这里为止；冲着她的（@、回她、叫名字）不过期。
# 12-05 拿一个月的群消息量过：群里的人引用别人的话 99.6% 在 100 条以内、99.8% 在 12 小时以内；她往前翻最远到过 85 条、11.8 小时前
GROUP_FRESH = timedelta(hours=12)
GROUP_REPLY_WINDOW = GROUP_FRESH  # 群里按原话/人名引用或回应时，只搜最近这么久以内看过的消息，防止穿透捞到昨天的旧话
DM_REPLY_WINDOW = timedelta(hours=48)  # 私信按原话/人名引用或回应时的回溯窗口
GROUP_UNREAD_MAX = 100
GROUP_LOOK_RECENT = 20  # 群里的图只看最近这么多条里的（11-03 用户定；再早的只说发了几张）；补收时也只下载这几条的
PEOPLE_LISTED = 20  # revise_person 找不到人时，列最近在群里说过话的几个
NIGHT_GROUP_LINES = 300  # 大睡那次整理回看今天：它在群里参与过的最多列这么多句（多了只列最近的）

# ---- QQ：标准 OneBot 11 正向 WebSocket，不绑定单一协议端 ----
QQ_TOKEN_ENV = "DFY_QQ_TOKEN"  # .env 里连它的 QQ 协议端的令牌；没有就不接 QQ，身体照常活
QQ_USER_ENV = "QQ_USER_ID"  # .env 里他的 QQ 号：只收他的私信、只发给他
QQ_GROUPS_ENV = "QQ_GROUPS"  # .env 里它进的 QQ 群：逗号分隔的群号；没有就只收私信
QQ_URL_ENV = "DFY_QQ_URL"  # 想连别处的协议端（如逃生舱 ws://qq_llbot:3001）时在 .env 里改
QQ_URL = "ws://qq:3001"  # compose 里的 qq，经 qq_inner
QQ_KNOWN = 20  # 连上补收时，档案里最近这么多条 QQ 私信算已经收过的（同一秒到的不重复递）
QQ_GOT_MAX = 5000  # 内存去重集合最多保留多少条消息编号（滑动淘汰最旧的，避免长年运行无限增长）
DISCORD_RECENT_MAX = 5000  # 私信、群消息和预览去重各保留最近处理的编号
PET_SAID_MAX = 5000  # 桌宠通道和重启恢复保留最近的已归档消息编号
QQ_SEND_TIMEOUT_SECONDS = 15  # 发一条字最多等这么久，过了就照实说不确定发出去没有
# QQ 发她的表情包时附带的 image 段参数（SnowLuma 同时认 sub_type / subType，备用 LLBot 认 subType=1）：
# 按 QQ 的「动画表情 / 表情包」样式发送而非普通图片（0）；不进事件表，回放零影响
QQ_STICKER_SUB_TYPE = 1
QQ_STICKER_SUMMARY = "[动画表情]"
# 她在 QQ 上挂的状态（set_online_status）：醒着在线，睡着挂 QQ 的「睡觉中」（11-26 他定；码照 NapCat 的说明，待真机核对）
QQ_AWAKE_STATUS = {"status": 10, "ext_status": 0}
QQ_ASLEEP_STATUS = {"status": 10, "ext_status": 1016}
DISCORD_ASLEEP_WORDS = "睡觉中"  # 睡着时 Discord 上挂闲置（小月亮），旁边写这一句
QQ_UPLOAD_TIMEOUT_SECONDS = 90  # 发图、语音、文件最多等这么久（11-05 实测 4.2MB 传了约 25 秒，文件最大 8MB）；这期间待发队列停着
QQ_CALL_TIMEOUT_SECONDS = 30  # 别的接口（取引用、语音转 wav 要点时间）最多等这么久
QQ_VOICE_TEXT_TIMEOUT_SECONDS = 10  # 群语音请 QQ 转文字最多等这么久（平常不到 1 秒）；等的时候后面的消息排着队
QQ_RETRY_MIN_SECONDS = 5  # 连接断了隔多久重连；连不上就翻倍
QQ_RETRY_MAX_SECONDS = 300  # 重连间隔最长这么久
QQ_TYPING_REFRESH_SECONDS = 8  # 还有话没发完，隔这么久再点亮一次"正在输入"
QQ_MESSAGE_LIMIT = 3000  # 一条太长就切开发
QQ_REFERENCE_CHARS = 300  # 被引用的消息最多带多少字
QQ_CATCHUP_COUNT = GROUP_UNREAD_MAX  # 连上时每个群、私信各翻最近这么多条补收（QQ 的历史只有这个客户端登录以来的）；
# 群里再早的补了也算过期。12-05 在线上试过 SnowLuma 一次给 200 条也照给
# 消息里的图只从这里下载（给的是 http 也走 https，不跟重定向）：平常的图、老图床（gchat，11-04 群里见到）、超级表情（gxh，同上）
QQ_MEDIA_HOSTS = frozenset({"multimedia.nt.qq.com.cn", "gchat.qpic.cn", "gxh.vip.qq.com"})
# 短视频直链域名（给的是 http 也走 https，不跟重定向）：复用图片图床外，额外放行腾讯视频/QQ 短视频常见 CDN
QQ_VIDEO_HOSTS = QQ_MEDIA_HOSTS | frozenset({"vweixinf.tc.qq.com", "shzjwxsns.video.qq.com", "video.qq.com", "tcdn.qq.com"})
QQ_MEDIA_TIMEOUT_SECONDS = 30
QQ_AVATAR_URL = "https://q1.qlogo.cn/g?b=qq&nk={user}&s=640"  # 按 QQ 号取头像，公开地址、不用登录；640 是最大一档
# QQ 状态快照（由 QQIM 原子写入、监视器只读，不进事件表、回放零影响）
QQ_STATUS_PATH = DATA_DIR / "qq-status.json"
QQ_STATUS_POLL_SECONDS = 60  # 连着时隔多久向本地协议端查一次 get_status（只查协议端内存，不向腾讯发包）
QQ_STATUS_STALE = timedelta(minutes=5)  # 超过这么久没刷新快照，监视器标状态过期

# ---- 形象（第 17 节）：桌宠客户端经 WebSocket 连身体，几台可以同时连；协议在 docs/桌宠客户端交接.md ----
PET_SOUND_FROM = ("room", "computer")  # 一份里一段声音是哪一路录的：麦克风（他那边）、电脑里放出来的（11-26）
PET_TOKEN_ENV = "DFY_PET_TOKEN"  # .env 里几台共用的令牌；没有身体起不来（她的正文只从客户端出）
PET_HOST = "0.0.0.0"  # 容器里听所有地址；宿主机只映射到 127.0.0.1（compose.yaml），由 tailscale serve 转出
PET_PORT = 8082
PET_PRESENCE_GRACE = timedelta(seconds=60)  # 断线后这么久内同一台重连上，当作没断过
PET_HELLO_TIMEOUT_SECONDS = 10  # 连上后多久内要发 hello
PET_SEND_TIMEOUT_SECONDS = 5  # 推给客户端一条最多等多久（大的再按大小加时间），过了就掐断那个连接
PET_SEND_BYTES_PER_SECOND = 256 * 1024  # 推大的（带图的气泡）按这个速度加时间：8MB 的图约多 43 秒
PET_MESSAGE_MAX_BYTES = 12 * 1024 * 1024  # 一条消息最大（截图 8MB 转成 base64 后约 11MB）
PET_REPLACED_REASON = "同一台设备有了新连接"  # 同名顶掉时旧连接收到的关闭原因（关闭码 1000）；客户端靠它停止重连，见交接文档
PET_DEVICE_NAME_MAX = 20  # 设备名最多几个字
KNOCK_WAKE_COUNT = 3  # 睡着时短时间内连敲这么多次才吵醒（防手滑双击误吵醒）；昏睡未满大睡时长仍敲不醒
KNOCK_WAKE_WINDOW = timedelta(seconds=60)  # 连续敲门吵醒的滑动窗口
PET_DROPPED_MAX = 50  # 客户端一次 dropped 最多报几段
PET_SPOKEN_GRACE_SECONDS = 10  # 那台放完一段（排在它前面的放完、这一段的声音放完）以后，最多再等几秒回"说了"，过了照实说不确定
PET_VOICE_FORMAT = "wav"  # 她的语音在她所在的那台出来时的格式（交接文档"它的语音"；客户端 Protocol.VOICE_FORMAT 同一个值）
PET_ACTION_KINDS = ("expression", "motion", "reaction", "pose")  # 动作的四类
PET_ACTION_CHOICES_MAX = 5  # 前三类每类最多几个（小脑做选择题，选项多了不准）
PET_ACTION_NAME_MAX = 20  # 一个动作名最多几个字
PET_ACTION_ABOUT_MAX = 100  # pose 的 about 最多几个字
PET_BASE_EXPRESSION = "平常"  # 表情里必须有的那一个
PET_SAY_MAX_CHARS = 2000  # 当面说的一条最多几个字（和 Discord 一样）
PET_SAY_ID_MAX = 64  # say 的 id 最长几个字符
PET_SCENE_ID_MAX = 40  # scene 的 id 最长几个字符
# 客户端送来的图（一份里的主图、小图，他说话时那台的画面，ask 带的图）：像素上限放宽的倍数（客户端缩图取整可能多出一两行；
# 防的是几 MB 的 PNG 声明上亿像素的解压炸弹）
PET_PEEK_PIXELS_SLACK = 1.02
# 只收这两种（客户端只发 JPEG）：Pillow 打开 WebP 会读完整个文件、按宽×高×4 申请画布，
# 不是只读头（6.5KB 的 13000×13000 WebP 让提交内存涨 1.3GB）；打开时按认出的那一种钉住解码器
PET_PEEK_FORMATS = ("image/jpeg", "image/png")
PET_PEEK_TEXT_SCAN_TIMES = 4  # 客户端给的字先截到上限的这么多倍再清洗（一千万字的不整串过一遍），去掉头尾空白后还够
# 交给身体写字的一段声音（ask 的 write_sound，16 位单声道 PCM）
PET_SOUND_RATE = 16000  # 采样率（客户端同一个数，契约测试对账）
PET_SOUND_MAX_SECONDS = 30  # 一段最长多久（一直有声音就这么长送一段；客户端同一个数，契约测试对账）
INSTRUMENTAL_MAX_SECONDS = 180
INSTRUMENTAL_BITRATE = "256k"  # 三分钟约 5.8 MB，工作室可收
PET_SOUND_SLACK_SECONDS = 2  # 比上限多出这么多以内的照收（客户端前后各留一点）
PET_SOUND_TEXT_MAX_CHARS = 600  # 一段听写、听起来怎样、一份里的一条字各最多留几个字
# 麦克风那一路先在本地听有没有人声（dfy/vad.py，faster-whisper 自带的 Silero VAD，不出网、不花钱），没有就不交给耳朵。
# 电脑里那一路不挡：放着歌、游戏声没人说话，也该写成"在放什么"。12-10 实测：标好的 50 段里 46 句人声一句没漏，
# 咳嗽照样放过去；通话里录到的 104 段挡掉一半多，抽查挡掉的都是敲键盘、碰东西
VAD_ROOM = True  # 关掉就麦克风那一路也全交给耳朵
VAD_THRESHOLD = 0.45  # 一小段（32 毫秒）是人声的把握到这么大算有人在说
VAD_MIN_SPEECH_MS = 150  # 连着这么久都是人声才算有人在说（再短的是碰一下）
# 替客户端问判断、写字（dfy/relay.py）：每一次都花钱、客户端不可信，身体这边限着量（先拍的数，跑起来再调）
PET_ASK_BUSY_MAX = 4  # 同时在问的最多几个，再来的回"太快了"
PET_ASK_PER_MINUTE = 60  # 一分钟里最多问几次
# 客户端送来的主图最多多少像素（11-19 量的：她的模型 deepseek-flash 看 1920x1080 和 1733x975 都是 1010 个输入 token，
# 小字 1920x1080 一个不错、1733x975 漏了两个词）。比拼图的上限 BOARD_MAX_PIXELS 大：主图大，辅助的小
PET_MAIN_MAX_PIXELS = 1920 * 1080
# 她的声音（dfy/voice.py、voice/server.py）：语音模式下正文先念好再交给客户端
VOICE_URL_ENV = "DFY_VOICE_URL"  # 念的服务在哪（compose 里是 http://voice:8090）；不设就没接，语音模式照文字出
VOICE_JA_SHARE = 0.3  # 引号以外平假名在「平假名加汉字」里不到这么多、又有日语不用的字，就当中文、只出字（她真说过的话里，夹日语的中文最多 0.29，日语最少 0.33）
VOICE_COOLDOWN_SECONDS = 300  # 念的服务超时、连不上一次，之后这么久不再去念（照文字出）
VOICE_DEADLINE_SECONDS = 60  # 一段最多等它念多久，过了照文字出（平常一句不到半秒，这是防它卡住）
# 语音语气档位（SSOT，小脑做选择题；每项：(给小脑看的说明, Irodori v5 的标签模板, Irodori v5 的日文 style_caption)）。
# 第一项为默认兜底。念的服务（voice/chibi）只收名字，教过其中几种（voice/chibi/__init__.py 的 TONES），别的按「平常」念；
# 后两样给上一版念的服务（Irodori）用，和名字一起发。
VOICE_BASE_TONE = "平常"
VOICE_TONES: dict[str, tuple[str, str, str]] = {
    "平常": ("普通闲聊、自然叙事、拿不准时", "[relaxed, conversational]{text}", "自然で落ち着いた会話調。肩の力を抜いて、普段どおりに話す。"),
    "轻快": ("开心、兴奋、分享趣事", "[cheerful, animated]{text}", "明るく元気な会話調。弾むようなテンポで、楽しそうに話す。"),
    "温柔": ("安慰、关心、轻声细语、晚安", "<soft>[gentle, affectionate]{text}</soft>", "優しく穏やかなトーン。落ち着いたテンポで、包み込むように話す。"),
    "俏皮": ("撒娇、打趣、开玩笑、得意", "[playful, teasing]{text}", "少しからかうような、親しみやすく茶目っ気のある話し方。"),
    "小声": ("悄悄话、害羞、贴近耳边", "<whisper>[hushed, intimate]{text}</whisper>", "声をひそめたささやき調。ゆっくりと静かに話す。"),
    "认真": ("正经讨论、叮嘱、认真表态", "[calm, earnest]{text}", "落ち着いた真剣な口調。一定のペースで、はっきりと丁寧に話す。"),
    "困倦": ("刚醒、犯困、累了、发呆、赖床", "<soft><slow>[sleepy, relaxed]{text}</slow></soft>", "眠たげで力の抜けた、ゆっくりとした静かな話し方。"),
    "低落": ("委屈、失落、道歉、心疼", "<soft>[sad, apologetic]{text}</soft>", "少し沈んだ寂しげなトーン。控えめに、ゆっくりと話す。"),
    "惊讶": ("吃惊、突然反应过来、惊叹", "[surprised, animated]{text}", "驚いた様子で、少しテンポを上げて抑揚をつけて話す。"),
    "吐槽": ("无奈、调侃、小抱怨、轻哼", "[amused, wry]{text}", "少し呆れたような、くすっと笑う含みのあるツッコミ調の話し方。"),
}
# 能看图的判断者（Gemini Decision 2）：替客户端问"这张画面重要吗"（dfy/core/judge.py 的 IMPORTANT、dfy/relay.py）
GEMINI_DECISION_URL = "https://generativelanguage.googleapis.com/v1beta/decisions"
GEMINI_DECISION_MODEL = "gemini-decision-2"  # 回退用 gemini-decision-1，单价相同
GEMINI_DECISION_PRICE_PER_M_INPUT = 0.10  # 美元；输出不收费
GEMINI_DECISION_DEADLINE_SECONDS = 10
WATCH_WORTH_FLOOR = 0.5  # "重要吗"的概率到这么大算重要（11-13 真的画面上：该叫的 0.66 起，不该叫的 0.20 以下）
WATCH_WORTH_RESOLUTION = "low"  # 给它看的两张图用多细
TO_HER_FLOOR = 0.5  # "对她说的吗"把握到多少算"是"：答"是"就算（11-23 拿两天的真记录比出来的，见 dfy/core/judge.py 的 TO_HER）
# 以前窥屏的焦点图里一张裁图打不开时的占位格多大、写什么：这两个的值算进分镜的文件名（glance._LOOK），
# 留着是为了已有分镜（动图）的名字不变
PEEK_MISSING_CELL = (320, 180)
PEEK_MISSING_TEXT = "unreadable"
PET_LOOK_TIMEOUT_SECONDS = 10  # 向通话那台要一份当下的（心跳）最多等多久
# 通话的节奏（12-12 他定）：她在「面对面」里挑的专注度 → （两份之间最少隔几秒, 一直没送过最多隔几秒），随 call 发给那台
# （min_gap / max_gap）。他说的话不受它管，哪一档都马上到。客户端没收到时用默认那一档（Protocol.CALL_*，契约测试对账）
FACE_FOCUS = {"盯着": (15, 120), "跟着": (45, 300), "瞄一眼": (180, 900)}
FACE_FOCUS_DEFAULT = "跟着"
BODY_PACE_MULT = {0: 1.0, 1: 1.35, 2: 1.8}  # 累或困时，面对面画面间隔与群聊闲时检查间隔共用此倍率
PET_SCENE_WHY = ("first", "changed", "due")  # 通话里那台自己送的一份为什么送（scene 的 why；客户端 Protocol.WHY_*）
PET_GIVE_IMAGES = ("screen", "camera")  # 他那头给的画面（give 的 image，交接文档；客户端 Protocol.GIVE_*，契约测试对账）
PET_MAIN_ASPECT = (1 / 3, 4.0)  # 主图（一份里的、他说话时带的）宽 / 高在这之间：手机竖着拍、带鱼屏都算
PET_BOARD_ASPECT = (0.95, 1.8)  # 一份里的小图（之前几张拼的）宽 / 高在方形到 16:9 之间（同身体原来拼图的样子）
PET_SCENE_LINES_MAX = 30  # 一份里攒着的字、声音的字各最多几条
PET_SAY_AGO_MAX = 3600  # say 的 ago：他开口最早算到几秒前（客户端 SAY_AGO_MAX，tests/test_client_contract.py 对账）
PET_SCENE_AGO_MAX = 3600  # 一份里的字最早是几秒前的（再早的不收）
PET_MISSED_MAX = 100000  # 一份里报的"丢了几段、没写成几段、没给看几次"每个数最大多少（再大的不收）
# 客户端回 scene（一份）时 refused 的取值（交接文档 scene 一节；客户端 Protocol.REFUSED_*，契约测试对账）：
# 关着开关（截屏、摄像头） / 前台在不截的名单里 / 没亮信号 / 没拍成。不认得的记 PET_REFUSED_UNKNOWN（照原样记，孤立代理字符写 sqlite 会抛错）
PET_REFUSED = ("off", "blocked", "absent", "failed")
PET_REFUSED_UNKNOWN = "failed"
PET_POSE_SECONDS = 5  # pose 不说做多久时做几秒
PET_POSE_MAX_SECONDS = 60  # pose 最多做几秒
PET_POSE_HOLD = timedelta(seconds=30)  # 它摆了样子以后，这么久内 JEV 的两层不盖掉它
PET_POINT_SECONDS = 6  # 框出一块（point）在他那边停几秒
PET_REACTION_SECONDS = 3  # 当面的第一下反应做几秒

# ---- 看图（第 6、9 节）：他发的图，到的时候身体下载、按内容存进数据目录（跟着每日备份）；读消息时它自己看 ----
IMAGES_DIR = DATA_DIR / "images"
# 客户端送来的图（通话里的一份、他说话时那台的画面；旧的是窥屏的图）在图片目录里的子目录：不进备份（dfy/backup.py），
# 收的时候顺手删掉修改时间在 PEEK_IMAGES_KEEP 以前的，最多 PEEK_IMAGES_PRUNE_EVERY 删一次（dfy/pet.py；11-10 用户定）
PEEK_IMAGES = "peek"
PEEK_IMAGES_KEEP = timedelta(days=1)
PEEK_IMAGES_PRUNE_EVERY = timedelta(hours=1)
FRAMES_REVIEW_CELLS = 16  # 翻画面一张拼几格（11-30，dfy/tools/frames.py）；画面在 images/peek 里留多久照 PEEK_IMAGES_KEEP
IMAGE_TYPES = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp", "image/gif": "gif"}  # DeepSeek 收的格式
IMAGE_MAX_BYTES = 8 * 1024 * 1024  # 插件交回的图、桌宠的截图最大多少
RECEIVED_IMAGE_MAX_BYTES = 20 * 1024 * 1024  # 聊天软件上收到的图最大多少（11-05 放宽：11MB 的动图表情包常见，动图本来就是挑帧拼分镜看）
# 收到的图和视频按字节认（dfy/images.py 的 receive）：看图模型不收的这几种图转成 WebP 再存（质量 RECEIVED_STILL_QUALITY）；
# WebM、MKV 转成 MP4 再存（看视频那一套只认 MP4），转一次最多跑这么久
RECEIVED_STILL_FORMATS = ("HEIF", "AVIF", "BMP", "TIFF")  # Pillow 的格式名；HEIF（iPhone 的 HEIC）靠 pillow-heif
RECEIVED_STILL_QUALITY = 90
RECEIVED_VIDEO_CONVERT_SECONDS = 120
LOOK_IMAGE_MAX_BYTES = HELPER_IMAGE_BYTES  # 静态图原样交给模型的上限，再大就先缩小（模型单张有上限，原文件不动）
LOOK_SHRINK_EDGE = 2048  # 缩小后的最长边
IMAGE_MAX_SIDE = 8192  # 交给她的模型的图每边最多多少像素（DeepSeek 再大整次请求退回）；超了等比缩进来，不缩到 LOOK_SHRINK_EDGE：长条要看得清
LOOK_SHRINK_QUALITY = 85  # 缩小后存 JPEG 的质量
# 她的会话里看过的图每一轮都整包重发（看过的不抽，缓存才不断），所以发给模型的那一份要轻：JPEG、PNG 发之前转成 WebP，
# 尺寸不变（dfy/images.py 的 light_url）。11-21 拿线上一段的 145 张真图量过：这个质量下剩一半上下；DeepSeek 收 WebP、
# 读字和 JPEG 一样（现造的测试图验的，真画面里的小字没比过）。转好的存在 images/ 下这个目录，开新一段清掉，不进备份
SEND_WEBP_QUALITY = 80
SENT_IMAGES = "sent"
# 没人抓着的图（11-29 他定）存在图片目录下这个子目录，引用带 "dir"：群里收到的图和短视频，工具交回的图（网页、工作室、视频画面、
# 拼的分镜、收藏夹再看一眼取回来的）。开新一段时删掉 SEEN_IMAGES_KEEP 没碰过的（同一张再存一次会刷新修改时间），不进备份。
# 有人抓着的不在这里：他私信发的在根下，她画的、做的动图在 web/，作的曲在 music/，收藏的在电脑那边（群里的短视频收藏时拷回根下）
SEEN_IMAGES = "seen"
SEEN_IMAGES_KEEP = timedelta(days=7)
# 她的模型一张图算多少 token（接口只报总数，身体自己估，dfy/images.py 的 tokens）：跟着像素走，到 BOARD_MAX_PIXELS 封顶这么多。
# 11-23 拿线上 143 轮带图的对过：1920×1080 约 970，978×544 约 320，492×282 约 180（小图估得偏少，差不到一百）
IMAGE_TOKENS_MAX = 1024
IMAGES_PER_MESSAGE = 4  # 一条消息最多看几张
# 他发的动图、视频（11-10 起）：扫一遍、挑出不同的画面拼成一张分镜交给看图模型（dfy/images.py 的 animation_board）
ANIMATION_SCAN_FRAMES = 300  # 单个动图最多读取多少帧，避免无限消耗
# 解码单帧的像素上限：动图每帧 seek 之后按这一帧的画布查（GIF 后面的帧能把画布撑大）；视频交给 ffmpeg / ffprobe 的 -max_pixels。
# GIF 交给 Pillow 之前还先预扫一遍每帧的范围（images._gif_frames）：Pillow seek 时就按这一帧的范围申请内存，等不到 seek 之后
ANIMATION_MAX_PIXELS = 16_000_000
# GIF 预扫的上限（只读字节、不解压）：文件最多这么大（收到的图最大就这么大），最多走这么多步（每个块、数据子块、
# 一段跳过的杂字节各一步；正常的 20MB GIF 数据子块按 255 字节一块约 8 万步）。超了照实当看不了
ANIMATION_GIF_SCAN_BYTES = RECEIVED_IMAGE_MAX_BYTES
ANIMATION_GIF_SCAN_STEPS = 500_000
ANIMATION_SCAN_PIXEL_BUDGET = 120_000_000  # 单个动图扫一遍时累计解码像素上限，按实际解的每帧画布算（挑中的几帧拼图时再解一遍，不另算）
# 单个动图（GIF、WebP、APNG）扫一遍最多多久（墙钟，帧与帧之间看表），到点用已读到的、照实说只看了前面；
# 挑中的几帧拼图时再解一遍，也按这个（本机扫满像素预算约 1.2 秒；先 20）
ANIMATION_SCAN_SECONDS = 20
ANIMATION_DEFAULT_FRAME_MS = 100  # 未声明帧时长时的回退值
ANIMATION_GIF_FAST_MS = 10  # GIF 帧时长不超过这个（写 0、1 个百分之一秒）也按 ANIMATION_DEFAULT_FRAME_MS 算：浏览器的惯例，只对 GIF
ANIMATION_VIDEO_MAX_SECONDS = 180  # 视频（mp4）整段看的上限，再长只看前面这一段、照实说（11-10 量过，不改）
ANIMATION_VIDEO_STEP_MS = 100  # 扫视频时每隔多少毫秒取一帧（0.2 秒一闪而过的取得到两帧；11-10 量过，不改）
# 扫视频时 ffmpeg 吐出的画面长边最多多少（小的不放大）；挑中的直接拿来拼，16 格 16:9 的分镜每格本来也就这么大
ANIMATION_VIDEO_FRAME_EDGE = 480
# 扫出来的帧压成这个质量的 JPEG 攒在内存里，挑中的再解开（不压的话 180 秒按 0.1 秒一帧要七百来 MB；压了也不一定小，见下一条）
ANIMATION_VIDEO_KEEP_QUALITY = 90
# 攒的 JPEG 合计最多多少字节，到了就停、照实说只看了前面：噪点多的画面压了也大（复核时一段 180 秒的噪点视频攒到几百 MB，
# 加了这条在 172 秒处停下）；和上一帧一字节不差的（静止的画面）复用上一帧的，不算
ANIMATION_VIDEO_KEEP_MAX_BYTES = 150 * 1024 * 1024
# 整段扫一遍的最长期限，到点杀掉 ffmpeg、用已读到的，照实说只看了前面
# （本机单线程扫 180 秒 720p 约 7～12 秒、1080p60 约 29 秒；11-10 量过 24 秒 1080×1920 约 6 秒，不改；服务器上没量）
ANIMATION_VIDEO_SCAN_TIMEOUT_SECONDS = 60
# 扫视频时 ffmpeg 的报错（stderr）只留最后这么多字节：坏视频每帧报一行，扫满 60 秒能攒很多；报错里只用最后一行
ANIMATION_VIDEO_STDERR_KEEP_BYTES = 16 * 1024
ANIMATION_DECODE_TIMEOUT_SECONDS = 8  # 探测视频的最长期限
# 挑中的几格解开、拼成一张、压成 JPEG 这一步不设时限（最多 16 格，每格不过一张分镜那么大，本机不到 1 秒），时间账按这么多算
# （tests/test_alive.py：解动图到看图模型回话之间不写事件，存活信号不刷新）
ANIMATION_BOARD_SLACK_SECONDS = 10
# 读一批未读（看手机、正在聊都走 dfy/tools/phone.py 的 read_unread）时，从开始看图算起过了这么久，
# 后面的动图、视频不再解开细看，照实说没细看；静图照旧看。看群（dfy/tools/groups.py 的 look_at_group）一次也算一批
ANIMATION_BATCH_SECONDS = 120
# 扫描版本号，算进分镜的文件名（Motion.params）：取帧（ffmpeg 参数）、挑帧、格子怎么缩怎么补边的代码改了就加一。
# 1：11-10 复核后（8 位 RGB、只解第一条视频流、按实际帧数算看了多长、格子统一贴进框）
# 2：11-10 补挑按时间打折（ANIMATION_PICK_SPACING）、格数上限和每格像素改了
ANIMATION_SCAN_VERSION = 2
# 一格画面的宽高比最多这么极端（长边 / 短边），再扁、再细的补边到这个比例再拼（16000×1 的直接拼，说明条一占、格子缩不到 1 像素）。
# 先 8：728×90 的横幅不用补
ANIMATION_CELL_MAX_ASPECT = 8
ANIMATION_BOARD_FRAMES = 16  # 动图、视频拼一张分镜最多挑几格（11-10 拿真动图、视频量过定的：32 秒二十来个镜头的视频 12 格不够）
ANIMATION_UNIFORM_FRAMES = 6  # 其中按时间均匀取几格，含头尾；其余按新画面补（11-10 量过，不改）
# 补挑时离已挑的帧时间上不到 整段 ÷ (格数 × 这个数) 的，新画面的差按距离打折（glance.pick）：镜头、东西一直在动时
# 相邻帧张张都算新，不打折会连着挑几张只差零点几秒的、挤掉别处的关键画面（11-10 拿真动图量的，2 最好）
ANIMATION_PICK_SPACING = 2
# 和已挑的里最近那张差不到这个就不算新画面、不再补（glance.diff 的量法：小图分块，变得最多那块的平均差 / 255，0～1）。
# 先用 0.02：合成的 1280×720 上 40×20 的眨眼约 0.04～0.14（压在块交界上最小）、底部换一行字幕约 0.06，每像素 ±2 的噪声近乎 0；
# 11-10 拿真动图量过，不改
ANIMATION_NEW_MIN = 0.02
# 格数按一格画面的大小定（images.board_cells）：拼出来不超过 BOARD_MAX_PIXELS 时，每格至少有这么多像素（画面本身比这小就按原大算）。
# 格数 = BOARD_MAX_PIXELS // min(一格画面的像素, 这个数)，最多 ANIMATION_BOARD_FRAMES；只按画面面积估、不算缝和说明条，实际还会缩一点。
# 10 万（16:9 约 420×240）：大图也有 16 格（视频按扫出来的、长边 ANIMATION_VIDEO_FRAME_EDGE 的画面算）。
# 11-10 量过：20 万时 720×720 以上的视频只有 8 格，漏一半镜头；10 万每格还看得清表情
ANIMATION_CELL_MIN_PIXELS = 100_000
# 分镜（11-10，dfy/glance.py）：挑出来的几张拼成一张，每格上方一条写说明（时刻、编号）；动图、视频和窥屏的焦点图共用
BOARD_MAX_PIXELS = 1_690_000  # 一张分镜最多多少像素：DeepSeek flash 再大就缩（约 1300×1300，每张最多 1024 token）；窥屏也用
BOARD_LAYOUT_VERSION = 1  # 版式版本号，算进分镜的文件名：只在画法代码改了时加一（缝、字号、颜色这些常量的值自动算进文件名，见 glance._LOOK）
BOARD_JPEG_QUALITY = 85  # 分镜存 JPEG 的质量
BOARD_GAP = 4  # 格子之间、四周留的缝（像素），说明文字也往里缩这么多
BOARD_LABEL_HEIGHT = 24  # 每格上方说明条的高（像素），不盖画面
BOARD_FONT_SIZE = 18  # 说明的字号（Pillow 自带的字体，只写 ASCII）
BOARD_ASPECT_RANGE = (1.0, 16 / 9)  # 列数让整张的宽高比尽量落在这一段（方形到 16:9）
BOARD_BACKGROUND = (24, 24, 24)  # 缝、说明条、格子里没盖到的地方的底色
BOARD_TEXT_COLOR = (255, 255, 255)  # 说明的字色
BOARD_TRANSPARENT_FILL = (255, 255, 255)  # 带透明的画面垫在这个颜色上
GLANCE_THUMB_EDGE = 64  # 挑帧时比画面用的 RGB 小图边长（缩成正方形，只拿同一段里的画面互相比；不是拼图用的）
GLANCE_DIFF_BLOCKS = 16  # 小图每边分几块比，取变得最多的那块（眨眼、换字幕这种小地方变了也算）；要整除 GLANCE_THUMB_EDGE
GLANCE_SAME_MAX = 0.01  # 两帧差不超过这个就算同一个画面（mp4 有压缩噪声，几乎不会完全相等；11-10 量过，不改）
# 他发的语音（11-03）：到的时候身体听写成字（dfy/hear.py），原文件存在图片目录的 voices/ 下
HEAR_MODEL_DIR = ROOT / "models" / "faster-whisper-small"  # 镜像构建时下好（deploy/body.Dockerfile），不出网
HEAR_MAX_BYTES = 8 * 1024 * 1024  # 一条语音最大多少（工作室收文件也是这么大）
# 他私信发来的别的文件（不是图、视频、语音的）：原样存在图片目录的 files/ 下（dfy/his_files.py），想看就放进工作室
RECEIVED_FILE_MAX_BYTES = HEAR_MAX_BYTES  # 最大多少：再大工作室也收不下
HEAR_MAX_SECONDS = 300  # 只听写开头这么长，再长的照实说只听了前面
HEAR_TIMEOUT_SECONDS = 90  # 一次听写最多跑多久（单独的进程，到点杀掉）
HEAR_THREADS = 2  # 听写用几个 CPU 线程
LOOK_MODEL = "deepseek-flash"  # 只有 flash 真的看图：v4-pro 会把图丢掉、照样编一句（10-24 实调）
# 群里的图扫一眼（11-28 他定）：flash 不带人格、不思考写一句客观的话（11-30 关的思考：开着时照提问里的字数一个个数，
# 11-29 夜里一张图把 2000 的上限全数完了，一句没写出来）
GLANCE_MAX_TOKENS = 300
# 群里的图先分类再看（11-28 他定，dfy/core/judge.py 的 GROUP_PICTURE）：交给 JEV 看图（实验功能，只收 PNG / JPEG，
# 每边 280 到 1568 像素，身体先转好，dfy/images.py 的 judge_url）
JUDGE_IMAGE_SIDES = (280, 1568)
GROUP_PICTURE_BEFORE = 5  # 给判断接口看这张图前面几句群聊（同一个群）
GROUP_PICTURE_LINE = 200  # 每句最多给这么多字
GROUP_PICTURE_SCAN = 400  # 往前在这么多条事件里找那几句（群里热闹时也够，不翻整个档案）
LOOK_MAX_TOKENS = 300
LOOK_REASONING_TOKENS = 4000  # 看图的思考另加这些：信息多的截图 low 档也会想满 1500（10-30、11-01 两次想满了、一个字没写）

# ---- 外面的工具（第 5 节）：工作室是一个 MCP 服务，身体经 studio_inner 网络单向调用；逛、新闻、她自己做的工具都在它里面 ----
PLUGIN_SERVERS = {"studio": "http://studio:8768/mcp"}
# 调一次插件最多等多久（秒，MCP 的读超时）。调用期间不写事件、存活信号不刷新：最坏约两倍（先建会话再调），
# 加上节流要短于 ALIVE_STALE（tests/test_alive.py 守着这条）
PLUGIN_TIMEOUT_SECONDS = 60
# 按插件（或"插件.工具"）另定的：工作室的自制工具最多跑 120 秒（studio/owntools.py 的 MAX_SECONDS），身体要等得比它久；
# 取留言是身体顺手做的（不是它要的），工作室卡住时不让它的下一轮跟着卡
PLUGIN_TIMEOUTS = {"studio": 150, "studio.messages": 10, "studio.picks": 10}
PLUGIN_LIST_TIMEOUT_SECONDS = 20  # 列清单（会话开始时）每个服务最多等多久；几个服务一起问
# MCP Streamable HTTP 单条 SSE 事件上限（库默认 1MB，base64 膨胀后约 768KB 就会断；4 张 8MB 图编码后约 43MB，留有界上限防 OOM）
PLUGIN_SSE_MAX_BYTES = 64 * 1024 * 1024
# 带令牌的插件：插件名 → 放令牌的环境变量（服务那边见 plugins/common.py 的 serve，compose.yaml 两边同一个值）
PLUGIN_TOKEN_ENV = {"studio": "DFY_STUDIO_TOKEN"}
# 单独开启的对外写（"插件.工具"，可以带 * 通配）。用户允许工作室程序访问公网并发送数据，
# 会让作品程序跑起来的都算：跑一下、截图、后台任务、定时任务，和 tools.toml 里声明的工具（my_ 开头：
# 逛、新闻、她自己做的；逛里用她自己的号动手的几样也在里面）
PLUGIN_WRITE_ALLOWED: tuple[str, ...] = ("studio.run", "studio.preview", "studio.job_start", "studio.my_*")
# 沉默：她对他说完话、之后没动静，身体隔一阵问一次直觉：话题结束了没有、
# 没结束的话该不该在意他没回。是不是时候由直觉说，这几个数只管身体什么时候去问
SILENCE_CHECKS = (timedelta(seconds=30), timedelta(minutes=2), timedelta(minutes=5), timedelta(minutes=15))  # 从她最后一句算起；问完这几次就不问了（11-14 拿真对话比：明说收尾的 30 秒就判得出，一句感想 5～15 分钟才算过去，问了问题的 15 分钟才到该在意）
SILENCE_LINES = 6  # 给直觉看最近几句对话（比的时候用的就是六句）
SILENCE_LINE_CHARS = 70  # 每句最多给多少字
# 她写的字进到外面之前判一道有没有私人信息（第 8 节）：按这么长一段段判，一段接一段（回放按先后喂回判断，不能并着判）。
# 段数盖得住工作室一次能写的最大长度（studio/workspace.py 的 MAX_TEXT_BYTES，100KB），再长就判不完、不放
LEAK_CHARS = 3000
LEAK_CHUNKS = 34
# 他的硬信息（真名、住址这类，他自己写的一份）：判泄露时带给判断模型对着认。单独只读挂给身体，不进仓库、不放数据目录
# （那里跟着每天的备份）；事件里不记它的原文。没有这个文件就不带
HIS_FACTS_ENV = "DFY_HIS_FACTS"  # 这份文件在哪（本机试跑时指到别处）
HIS_FACTS_FILE = Path("/private/硬信息.txt")
HIS_FACTS_CHARS = 4000  # 最多带这么多字
# 外面的工具交回的结果里可以带两样（structured 里）：cost_usd 这一次花了多少钱，算进当天的钱（一次最多算这么多，
# 免得写错的程序一下把精力掏空）；waiting 在等她什么（一句话，比如牌桌上轮到她），放进完整状态，交回空的就清掉
TOOL_COST_MAX_USD = 2.0
TOOL_WAITING_CHARS = 80
STUDIO_MESSAGES = "messages"  # 工作室的留言和中断提醒，只由 dfy/organs/studio.py 取
STUDIO_MESSAGES_MAX = 10  # 一次最多带几句留言（工作室那边一次也只交这么多）
STUDIO_MESSAGES_RETRY = timedelta(minutes=10)  # 取留言失败了（工作室在重启、卡住了）隔这么久再取：每次取最多等 10 秒，不每轮都等；留言还在工作室，不会丢
STUDIO_MESSAGE_CHARS = 300  # 一句留言最多多少字
STUDIO_PICKS = "picks"  # 工作室里交出各家首页新标题的工具，只由 dfy/organs/picks.py 取
PICKS_MODEL = AWAKE_MODEL  # 把那些标题写成两三句（不思考，dfy/prompts/picks.md）
PICKS_MAX_TOKENS = 400
STUDIO_PUT = "put_file"  # 工作室里收身体递去的文件的工具（不给它当工具；his_to_studio 用，dfy/tools/voice.py）
STUDIO_VOICES = "他发的"  # 他私信发的语音、文件放进工作室的哪个目录
STUDIO_DOOR = "door"  # 工作室里替他的门跑工具声明的 door 的那个（不给它当工具；dfy/organs/door.py）
STUDIO_GET = "get_file"  # 工作室里交文件给身体的工具（不给它当工具；「聊天·发」用，dfy/tools/collection.py）
SEND_FILE_MAX_BYTES = 8 * 1024 * 1024  # 发文件、语音一个最大多少（工作室那边同样的上限）
SEND_FILE_HEAD_CHARS = 4000  # 往群里发文本文件时，开头这么多字一起过泄露判断
VOICE_SUFFIXES = frozenset({".mp3", ".wav", ".ogg", ".opus", ".m4a", ".flac", ".amr", ".silk"})  # 能当语音发的
# Discord 的语音消息（带波形的语音气泡，dfy/voicemsg.py，11-13）：比这长的照旧当音频附件发（语音消息是单声道，歌不该走这条）
VOICE_MESSAGE_MAX_SECONDS = 60
VOICE_MESSAGE_BITRATE = "64k"  # Discord 自己的客户端录的是 32k；她的声音是合成的，给高一档
VOICE_MESSAGE_WAVE_POINTS = 256  # 波形最多多少个点（Discord 文档定的）
VOICE_MESSAGE_NAME = "voice-message.ogg"
# ---- 画画（draw，第 5 节，11-03）：按优先级自动顺延（Codex → GPT → Nano Banana → Grok），不给她挑画师或档位 ----
OPENAI_KEY_ENV = "DFY_OPENAI_KEY"
GEMINI_KEY_ENV = "DFY_GEMINI_KEY"  # 作曲、耳朵、画画的 Nano Banana 共用；.env 里没有就没有这几样
XAI_KEY_ENV = "DFY_XAI_KEY"  # 画画的 Grok、让图动起来（animate）共用；.env 里没有就没有这两样
OPENAI_DRAW_URL = "https://api.openai.com/v1/images/generations"  # 不带参考图
OPENAI_EDIT_URL = "https://api.openai.com/v1/images/edits"  # 带参考图（以图生图）
GEMINI_DRAW_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
XAI_DRAW_URL = "https://api.x.ai/v1/images/generations"  # 不带参考图（xAI 文档 2026-12）
XAI_EDIT_URL = "https://api.x.ai/v1/images/edits"  # 带参考图（application/json，单图 image / 多图 images）
XAI_COST_TICKS_PER_USD = 10**10  # xAI 接口 usage.cost_in_usd_ticks：1 美元 = 10^10 ticks
# 画师：按此顺序自动顺延，接了哪几家就进链路（Codex 看 DFY_CODEX_IMAGE=1，其余看 .env 里各自的 key）。
# api 是走哪种接口（paint.py 按它分），bill 是钱记在哪家头上（监视器），deadline 是单家总时限（秒，短于 ALIVE_STALE），
# sizes 是方竖横各交给它什么，prices 是每百万 token 的美元价（xAI 直接按接口回的 cost_in_usd_ticks 算）。
DRAW_PAINTERS = {
    # Codex 订阅内置生图（12-16 接入）：由 DFY_CODEX_IMAGE=1 启用，PNG，不产生按量 API 账单；复杂画面实测要两分多钟
    "Codex": {"api": "codex", "bill": "codex", "model": "codex", "deadline": 300,
              "sizes": {"方": "1024x1024", "竖": "1024x1536", "横": "1536x1024"}},
    # GPT Image 2.6 Sunburst（11-05 从 GPT Image 2 换），auto 档（11-28 他从 low 改的）：带两三张参考图一张 $0.04～0.08
    "GPT": {"api": "openai", "bill": "openai", "key_env": OPENAI_KEY_ENV, "model": "gpt-image-2.6-sunburst",
            "quality": "auto", "deadline": 120,
            "sizes": {"方": "1024x1024", "竖": "1024x1536", "横": "1536x1024"},
            "prices": {"text_in": 5.0, "image_in": 8.0, "out": 30.0}},  # OpenAI 定价，2026-11
    # Nano Banana 3（12-13 加）：1K 档，交回 JPEG。12-13 实测：不带参考图 10 秒一张、思考八百多 token、$0.040；
    # 带一张人设图 $0.052（参考图按输入算一千多 token，思考两千多）
    "Nano Banana": {"api": "gemini", "bill": "google", "key_env": GEMINI_KEY_ENV, "model": "gemini-nano-banana-3",
                    "image_size": "1K", "deadline": 120,
                    "sizes": {"方": "1:1", "竖": "2:3", "横": "3:2"},
                    "prices": {"in": 1.5, "think": 7.5, "out": 30.0}},  # 谷歌定价（第三方转述，2026-12）；思考和文字同价
    # Grok Imagine Image 2.0（12-17 加）：复用 DFY_XAI_KEY，1k 档、auto 质量（文生图 low / 图生图 medium），JSON 接口
    "Grok": {"api": "xai", "bill": "xai", "key_env": XAI_KEY_ENV, "model": "grok-imagine-image-2.0",
             "resolution": "1k", "quality": "auto", "deadline": 120,
             "sizes": {"方": "1:1", "竖": "2:3", "横": "3:2"}},
}
DRAW_SHAPES = ("方", "竖", "横")
DRAW_PROMPT_CHARS = 2000
DRAW_REFS_MAX = 4  # 一次最多几张参考图（GPT Image 2 时实测每张约多 $0.012）
DRAW_DEADLINE_SECONDS = 300  # 单家画图最长时限（Codex 订阅实测复杂画面要两分多钟），后台等待
# 群里的话叫起来的这一轮画的：一个群往回数 5 分钟内最多 10 张（她自己想画不限）。11-03 用户从"3 分钟一张"改的，更灵活
DRAW_GROUP_WINDOW = timedelta(minutes=5)
DRAW_GROUP_MAX = 10
STUDIO_DRAWN = "画的"  # 画好的图放进工作室的哪个目录
# ---- 作曲（compose，第 5 节，11-07）：谷歌的 Lyria（用户定：本地模型在服务器上装不下，用它；不给她挑档位）----
COMPOSE_URL = "https://generativelanguage.googleapis.com/v1beta/interactions"
COMPOSE_API_REVISION = "2026-05-20"  # interactions 接口的版本头（谷歌文档 2026-11）
COMPOSE_IMAGE_MODEL = "lyria-3.5"  # 4 不收图片，旧记录也都用 3.5
COMPOSE_MODEL = "lyria-4"  # 回退时改为 COMPOSE_IMAGE_MODEL
SOUND_MODEL = "codex-sound"
SOUND_MAX_SECONDS = 30
SOUND_TIMEOUT = 240
SOUND_DOWNLOAD_TIMEOUT = 45  # 网关取回 WAV 和续作文件，各 20 秒，另留传输余量
COMPOSE_PRICES = {SOUND_MODEL: 0.0, "lyria-4": 0.10, COMPOSE_IMAGE_MODEL: 0.08}  # 每首美元
COMPOSE_PROMPT_CHARS = 2000
COMPOSE_LYRICS_CHARS = 3000
COMPOSE_REFS_MAX = 10  # 一次最多几张参考图（以图生曲，谷歌文档的上限）；作曲工具不收参考音频
COMPOSE_DEADLINE_SECONDS = 300  # Lyria 4 官方建议，后台等待
# 群里的话叫起来的这一轮写的：一个群往回数 10 分钟内最多 2 首（她自己想写不限）。11-07 用户定
COMPOSE_GROUP_WINDOW = timedelta(minutes=10)
COMPOSE_GROUP_MAX = 2
# ---- 让一张图动起来（animate，第 5 节，11-28）：xAI 的 Grok Imagine Video 1.5 Lite，只用这一个，不给她挑档位 ----
XAI_MANAGEMENT_KEY_ENV = "DFY_XAI_MANAGEMENT_KEY"  # 只给监视器查余额（dfy/balance.py）：控制台建的管理 key，只读账单
ANIMATE_URL = "https://api.x.ai/v1/videos/generations"  # 交任务（xAI 文档 2026-11）
ANIMATE_POLL_URL = "https://api.x.ai/v1/videos"  # 问做好没有：后面接任务编号
ANIMATE_MODEL = "grok-imagine-video-1.5-lite"
ANIMATE_RESOLUTION = "720p"  # 11-28 实测 4 秒 $0.13（价目表的 $0.02/秒是 480p 的）、18 秒做完
ANIMATE_PRICE_PER_SECOND = 0.0325  # 接口没回花费时按这个估（11-28 那段 720p 折出来的）
ANIMATE_COST_TICKS_PER_USD = XAI_COST_TICKS_PER_USD
ANIMATE_SECONDS = (1, 6)  # 她能填几秒（接口最长 15 秒；她这里够做个小动图就行）
ANIMATE_DEFAULT_SECONDS = 4
ANIMATE_PROMPT_CHARS = 1000
ANIMATE_POLL_SECONDS = 3  # 交了任务以后隔多久问一次
ANIMATE_DEADLINE_SECONDS = 150  # 交任务、等、取视频合起来，后台等待
ANIMATE_MAX_BYTES = 30 * 1024 * 1024  # 取回来的视频最大多少（4 秒 720p 约 3MB）
ANIMATE_GIF_WIDTH = 480  # 转 GIF：宽多少、每秒几帧（4 秒约 5MB，QQ 能发 20MB）
ANIMATE_GIF_FPS = 15
ANIMATE_GIF_SECONDS = 60  # 转 GIF 最多等多久
# 群里的话叫起来的这一轮做的：一个群往回数 10 分钟内最多 2 段（她自己想做不限），同作曲
ANIMATE_GROUP_WINDOW = timedelta(minutes=10)
ANIMATE_GROUP_MAX = 2
STUDIO_COMPOSED = "作曲的"  # 写好的曲子放进工作室的哪个目录
COMPOSED_IMAGES = "music"  # 写好的曲子在身体图片目录里的子目录（跟着备份，回放读原件）
COMPOSE_SUFFIXES = {"audio/mpeg": "mp3", "audio/wav": "wav"}
# ---- 耳朵（11-07 用户定，dfy/ear.py）：他发的语音、工作室里的音频都交给 Gemini 听（同一把 DFY_GEMINI_KEY、同一个接口）。
# 没接、调不通时，他的语音退回本地 whisper 听写（dfy/hear.py） ----
EAR_MODEL = "gemini-helium"
EAR_OLD_MODEL = "gemini-3.8-flash"  # 旧档案里没写是谁听的那些，都是它听的（监视器的账单用）
EAR_PRICE = (1.50, 7.50)  # （输入, 输出含思考）美元 / 百万 token；音频和文字同价
EAR_DEADLINE_SECONDS = 90  # 一次请求的墙钟总时限
EAR_FFMPEG_SECONDS = 30  # 转一次格式最多多久（转 + 截一次要跑两遍 ffmpeg）；listen 两遍 ffmpeg + 两次请求也得短于 ALIVE_STALE
EAR_SAMPLE_RATE = 16000  # 交给谷歌之前转成 16k 单声道 opus（谷歌那边本来就降到 16 Kbps、并成单声道）
EAR_BITRATE = "32k"
EAR_VOICE_THINKING = "low"  # 听写 + 听起来怎样：思考档位（minimal / low / medium / high）
EAR_LISTEN_THINKING = "medium"  # 替她听曲子、声音
EAR_VOICE_MAX_TOKENS = 4000  # 一次最多写多少（含思考）
EAR_LISTEN_MAX_TOKENS = 8000
# 面对面听写：麦克风通过人声检测后和电脑声音一样，先交给 OpenRouter，失败再交给 Gemini。
EAR_CHEAP_URL = "https://openrouter.ai/api/v1/chat/completions"
EAR_CHEAP_MODEL = "qwen/qwen3.8-omni-flash"
EAR_CHEAP_PRICE = (0.15, 0.47)  # OpenRouter 没报 usage.cost 时按这个估（输入, 输出）美元 / 百万 token
EAR_CHEAP_MAX_TOKENS = 1024  # 不思考时一段只写三十到两百个 token
EAR_CHEAP_DEADLINE_SECONDS = 25
# 替客户端写声音时 Gemini 的时限：便宜的没成再交给它，两次加起来（25 + 35）要短于客户端放弃的 90 秒
# （client/src/net/body_link.gd 的 ASK_GIVE_UP_MS），不然身体这边的问话名额被白占着
EAR_RELAY_DEADLINE_SECONDS = 35
# 「群·听」一条最多等多久（主循环等着它）：从聊天软件取下来（QQ 转 wav / Discord 下载），耳朵转两遍格式、
# 请求一次，没听成再本地听写一遍；到点就照实说没听成（tests/test_alive.py 守着它短于 ALIVE_STALE）
GROUP_HEAR_TIMEOUT_SECONDS = (max(QQ_CALL_TIMEOUT_SECONDS, DISCORD_MEDIA_TIMEOUT_SECONDS) + 2 * EAR_FFMPEG_SECONDS
                              + EAR_DEADLINE_SECONDS + HEAR_TIMEOUT_SECONDS)
LISTEN_MAX_SECONDS = 600  # listen 只听开头这么长，再长的照实说只听了前面
LISTEN_WANT_CHARS = 500  # 她写的"想要什么样的"最长多少字
# ---- 认是什么声音（11-08 用户定，dfy/tags.py）：Gemini 听环境声常认错声源（真停车场录音听成老风扇），listen 另附
# 本地分类模型的读数。CED-base（小米，Apache-2.0，官方导出的 ONNX，直接吃 16k 波形），按 AudioSet 的 527 类给把握；
# 镜像构建时下好，不出网、不花钱。11-08 实测：嗡声、水认得出，回响里的脚步认不出（原始脚步也听成火、雨） ----
TAGS_MODEL_DIR = ROOT / "models" / "ced-base"  # 镜像构建时下好（deploy/body.Dockerfile）
TAGS_LABELS = ROOT / "dfy" / "assets" / "audioset_labels.csv"  # AudioSet 官方类名表（模型自带的在逗号处截断了、有重名）
TAGS_WINDOW_SECONDS = 10  # 每多少秒认一次（模型按 10 秒的片段训练）
TAGS_MIN_SECONDS = 1  # 最后剩下不到这么长就不认了
TAGS_TOP = 3  # 每段最多列几类
TAGS_FLOOR = 0.1  # 把握低于这个的不列（一段至少列最高的那一类）
TAGS_TIMEOUT_SECONDS = 60  # 一次最多跑多久（单独的进程，到点杀掉）；服务器上 2 个线程 3 分钟的音频约 10 秒、10 分钟约 35 秒
TAGS_THREADS = 2  # 用几个 CPU 线程
SELF_SHEETS_DIR = ROOT / "dfy" / "assets" / "形象"  # 她的人设图（用户给的），参考图写"我:Q版"这样
# 她的几身衣服和各自的样式：平时那身就是前三张人设图穿的，另外几身各有一张同名的人设图
USUAL_OUTFIT = "街头日常"
USUAL_LOOK = ("敞穿藏青多口袋工装夹克，浅灰卷袖口，左臂灰布贴，右下口袋挂红色小三角挂坠；内搭白T恤、浅灰短裤，"
              "配白色堆堆袜和灰白橙拼色厚底运动鞋，左脸粉色、左腿薄荷绿创可贴")
OUTFITS = {
    "黑大衣": "敞穿黑色A字中长大衣，银色横扣，左胸橙色狐狸盾章，背后开衩露尾巴；内搭藏青西装外套、白衬衫、奶白针织背心、"
              "藏青领带和蓝格百褶裙，右腿黑腿环，配黑色高筒袜和乐福鞋，头上金色发卡",
    "暖冬斗篷": "焦糖色毛呢斗篷，奶白毛领毛边，两对牛角扣，左胸小狐狸扣，背后开衩露尾巴；内搭藏青麻花毛衣裙，"
                "配奶白麻花围巾、连指手套、炭黑针织打底裤和深棕毛边雪地靴",
}
SELF_SHEETS = {name: f"{name}.webp" for name in ("完全体", "迷你", "Q版", *OUTFITS)}
# 她自己的表情包（11-28 画的，出图配方在美术仓库 recipes/stickers/stickers）：「聊天·发」写"表情包:晚安"，文件是 名字.png
STICKER_PACK_DIR = ROOT / "dfy" / "assets" / "表情包"
STICKER_PACK = ("开心", "好耶", "得意", "害羞", "委屈", "大哭", "生气", "哼",
                "疑惑", "震惊", "无语", "困", "晚安", "贴贴", "在吗", "在忙",
                "早", "来啦", "好冷", "收到", "谢谢", "加油", "暖和", "溜了",  # 这一行穿黑大衣
                "下雪啦", "抱抱", "好吃", "求求", "等你", "拜拜", "圣诞快乐", "新年快乐")  # 这一行穿暖冬斗篷
# 表情包的名字最长几个字：她自己那套之外，收藏夹里的图她也能起个表情包名字（12-05），话里写 [名字] 就跟着发那张
STICKER_NAME_CHARS = 8
# 收藏夹里最多同时留多少个表情包名字（12-22）：每次开新会话时按最久没用的循环摘到上限（图还在收藏夹里）；自带的那套常驻不淘汰
STICKER_NAMED_MAX = 20
STICKER_SENT_PREFIX = "（发了一个表情包："  # 发出表情包时写入对话记录的开头（collection.py 与 state.py 共用）
SEEN_MAX_ITEMS = 10  # 一次最多收几条见闻
SEEN_TITLE_CHARS = 200
SEEN_SUMMARY_CHARS = 300
# 逛网页（第 12 节）：插件交回的一页在身体这边收窄成这么大（plugins.page_view）
BROWSE_PAGE_CHARS = 2000  # 一页正文一次最多看多少字
BROWSE_LINKS = 70  # 一页最多列几个链接、按钮和框（插件那边链接最多 40、按钮和框最多 30）
BROWSE_LINK_CHARS = 80
PAGE_IMAGES = 12  # 一页最多列几张图（插件那边也只列这么多）
SURF_FRAME_MAX_TIMES = 8  # 「逛·细看」一次最多看几个时间点（同 plugins/video.py 的 FRAME_MAX_TIMES，tests/test_plugin_boundaries.py 对账）
# 工具交回的一段声音最多听多久，耳朵按这么长截（同 plugins/video.py 的 LISTEN_MAX_SECONDS，
# tests/test_plugin_boundaries.py 对账；R3 量过花费和时长再定）
SURF_LISTEN_MAX_SECONDS = 300
# 交回的一张视频画面拼图最多认几格（插件那边打开视频拼 16 格进度预览、frame 现截最多 8 格）：再多就当交回的东西不对，不写说明
SURF_BOARD_CELLS_MAX = 64
# 旧档案里「逛」里动手的记录（web_out）的做法名 → 说法：监视器、做过的事照它认（dfy/monitor_days.py、dfy/tools/archive.py）。
# 现在动手的几样是工作室里声明的工具，身体不另记
SURF_WRITES = {"like": "点赞", "comment": "评论", "reply": "回复", "repost": "转发", "subscribe": "关注", "post": "发帖",
               "unlike": "取消赞", "unrepost": "取消转发", "unsubscribe": "取消关注", "delete": "删掉"}
# ---- 收藏夹（第 9 节）：图存在身体的图片目录根下（跟着备份），档案里记"它喜欢过这张图" ----
STUDIO_PLUGIN = "studio"  # 工作室插件：接上了才有工作室那几块，「聊天·发」取图用它的 view
COLLECTION_MAX = 200  # 收藏夹最多留几张图；满了就收不进新的，由它自己挑拿掉哪几张（「收藏·拿掉」随时能用）
COLLECT_TAGS = 5  # 一张图最多几个标签
COLLECT_TAG_CHARS = 20
COLLECT_CHARS = 200  # 它写的"哪里好笑 / 好在哪"、看到了什么，各最多多少字
COLLECTED_CALLED_CHARS = 24  # 回话里提到收藏夹的一张，她写的话最多带多少字

# ---- 牌桌：他在网页上和她下棋，网页服务是身体里的一个线程 ----
DOOR_HOST = "0.0.0.0"  # 容器里听所有地址；宿主机只映射到 127.0.0.1（compose.yaml），由 tailscale serve 转出
DOOR_PORT = 8083
DOOR_MAX_BODY = 4096  # 他在页面上的一次操作的请求体最大多少字节
DOOR_TIMEOUT_SECONDS = 10  # 一个连接最多占多久

# ---- 状态监视器（第 15 节）：只读的网页，只看生命体征；服务器上只开在本机，经 tailscale serve 给你的设备看 ----
MONITOR_PORT = 8080
MONITOR_REFRESH_SECONDS = 15  # 页面多久刷新一次
MONITOR_FOLLOW_SECONDS = 60  # 没人看的时候，后台多久跟读一次档案（dfy/monitor_keep.py）
MONITOR_READING_SECONDS = 3  # 正在从头折档案时，页面多久来看一次折好没有
MONITOR_ERRORS = 20  # 列最近几条故障（页面上连着一样的会合成一行）
MONITOR_DAYS = 7  # 活动板块的作息条带列最近几天；一次最多也只给这么多天
MONITOR_LATE = timedelta(minutes=2)  # 预计的下一跳过了这么久还没跳，就标出来
MONITOR_BALANCE_EVERY = timedelta(minutes=10)  # 余额（dfy/balance.py）问过一次留多久再问
MONITOR_BALANCE_SECONDS = 5  # 问一家余额最多等几秒
# 桌宠客户端的安装包（11-08）：监视器在这个路径下原样给发布目录里的文件（latest.json、安装包），
# 各台电脑上装好的客户端从这里检查更新。发布目录由 scripts/release_client.py 往服务器上传，compose 只读挂进来
CLIENT_RELEASE_ROUTE = "/client/"
CLIENT_RELEASE_MANIFEST = "latest.json"  # 现在发的是哪一版：version、file（安装包文件名）、sha256、size
CLIENT_RELEASE_MANIFEST_PHONE = "latest-phone.json"  # 手机端的那一份，格式一样，file 是 apk
CLIENT_RELEASE_DIR = ROOT / "client-releases"

# ---- 离线回放（第 13 节）----
# 真跑时模型调用要花时间，回放时没有，所以时间允许差这么多
REPLAY_TIME_TOLERANCE = timedelta(seconds=5)

# ---- 每日备份（第 14 节）----
# 部署时用环境变量 DFY_BACKUP_DIR 指到工作室挂不到的宿主机目录；DFY_BACKUP_MIRROR_DIR 设了就再拷一份过去（dfy/backup.py）。
BACKUP_DIR = ROOT / "backups"
BACKUP_AT = (4, 30)  # 每天几点备份（生活时区，时、分）
BACKUP_KEEP = 14  # 保留最近几份
# 工作室的作品目录（10-29）另打一个包：最大可能有 20GB（作品目录的上限），只留这么几份，免得占满备份盘
STUDIO_BACKUP_KEEP = 3
# 不进备份的目录名（装依赖、缓存的，重装就有；和 studio/workspace.py 的 DEPENDENCY_DIRS 一个意思）。
# .pylib、.pylib_ov 是她 pip --target 装库的地方（Irodori 那套依赖），一共两个多 GB
STUDIO_SKIP = frozenset({".venv", "venv", "node_modules", "__pycache__", ".cache", ".npm", "site-packages",
                         ".pylib", ".pylib_ov"})
# 只匹配相对作品盘根目录的完整路径。工作室同时是作品用户的家目录，浏览器和系统会往这里写私有资料。
STUDIO_PRIVATE_PATHS = frozenset({".config", ".xprofile", ".local/share/pki/nssdb", "starpost/cred.json"})
STUDIO_PIP_TEMP = r"\.tmp/pip-(?:install|metadata|modern-metadata|ephem-wheel-cache)-[a-z0-9_]{8}"

# ---- 存活信号（第 14 节）：主循环按时写，healthcheck 读，过期就杀掉主进程让容器重启 ----
ALIVE_PATH = DATA_DIR / "body-alive"
ALIVE_INTERVAL = timedelta(minutes=1)
# 每写一条事件都刷新存活信号（Recorder.on_write），但离上次写文件不到这么久就不再写
ALIVE_THROTTLE = timedelta(seconds=10)
# 这么久没刷新就算卡死。最长的一段不写事件的是一次模型调用（会话的一轮，最坏约 2 × LLM_DEADLINES["awake"]），
# 其次是一次搜索 / 抓取（最坏约 2 × WEB_DEADLINE_SECONDS）
ALIVE_STALE = timedelta(minutes=6)
