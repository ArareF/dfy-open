"""事件表：只追加，唯一事实来源（第 9 节）。其余数据都是它的视图。

只追加由数据库触发器保证：任何 UPDATE / DELETE 都会被 SQLite 拒绝。
"""

import heapq
import json
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Iterator

# 事件类型
BOOT = "boot"  # 进程启动：停机多久、初始在干嘛
SHUTDOWN = "shutdown"  # 被好好关掉（收到停机信号，做完手上这一跳）：还有哪些话没说出去。突然断的没有这条
TICK = "tick"  # （旧身体，只读）一跳开始：触发类型
SNAPSHOT = "snapshot"  # （旧身体，只读）这一跳的事实快照
PERCEPTION = "perception"  # （旧身体，只读）JEV（或替身）的一组感知题和回答
PERCEIVER_SWITCH = "perceiver_switch"  # JEV 不可用，退到替身
CRISIS = "crisis"  # 危机判成了：by（judge；旧档案 keyword / jev）、keyword（只有旧档案有）；where 是从哪来的（dm 私信 / face 当面 / group 群里，11-13；
#   之前录的没有：带 channel 的是群里的，别的当私信）；群里的另带 channel、msg（那条 group_in）
MESSAGE_IN = "message_in"  # 你发来的消息（进未读）。app：哪个聊天软件来的（没有就是 Discord；QQ 的 platform_id 带 qq:）。retracts：从未读里拿掉的编号，包含编辑或预览时可以是多个（见 `retracted`）。reply_to：你引用的那条在聊天软件上的编号，档案里找到了另记 reply_seq（那条的 seq）。当面说的（第 17 节）带 via=face、device、say_id，不进手机未读，进"还没听到的"（state.unheard）；对着麦克风说的带 heard，说满上限被那台切开、他还在说的另带 more。files：他私信发的别的文件原样存好的引用（name、file、bytes，dfy/his_files.py）
REACTION_IN = "reaction_in"  # 你在私聊中添加的回应（进未读，但不是一条新消息）
MEDIA_IN = "media_in"  # 私信的链接预览延迟加载（不是他再次发言）
GROUP_IN = "group_in"  # 群里（白名单里的 Discord 频道，第 6 节"群聊"）的一条：kind（message / edit / delete / gap 补收翻不完 / poke 戳了它）、channel、
#   channel_name、platform_id、author_id、author（当时的名字）、him（是不是他）、text、arrived_at；可选 sent_at（QQ 实时或补收）、
#   context（引用）、at_me（@ 了它）、reply_to_me（回复它的话）、called（叫了它的名字）、me（它在那个群里的名字）、bot、
#   shutdown、images、voices（带的语音怎么取，「群·听」用）、reply_to（引用的那条在聊天软件上的编号，同一个群里找到了另记
#   reply_seq）。不进未读；@、回复、叫名字、戳它的醒着时震一下
GROUP_READ = "group_read"  # 它看了一个群（look_at_group）：channel、upto（读到哪条 group_in 的 seq，以前的都不算没看了）、n（读了几条消息，只是记着）、from（给她的最早那条，11-27 起）；
#   往前翻（scroll_group）的带 back，upto 不变、n 为 0；
#   正在群里聊时身体直接读给它的带 by: chatting
GROUP_OUT = "group_out"  # 它在群里说的一条（say_in）：channel、channel_name、text、part、of；没发出去带 failed；
#   回某一条的带 reply_to（那条在聊天软件上的编号），@ 了人的带 at（名字 → 号）；
#   发出去了的带 platform_ids（聊天软件给的那几条的编号，撤回用；message_out 发给他的同样带）
GROUP_MUTE = "group_mute"  # 她给一个群开、关免打扰（「群·免打扰」，12-05）：channel、channel_name、on
UNSENT = "unsent"  # 它撤回了自己发的一句（「聊天·撤回」「群·撤回」，11-26）：msg（那条 message_out / group_out 的 seq）、text；
#   群里的带 channel、channel_name
POKED = "poked"  # 她在 QQ 上戳了别人一下（「聊天·戳一戳」「群·戳一戳」）：target（私聊是"他"，群里是对方名字）；
#   群里的另带 target_id、channel、channel_name；只记一笔供记录与回看，不改状态
WEB_OUT = "web_out"  # 旧档案里「逛」里动手的一下（现在动手是工作室里声明的工具，只记 plugin_io，不再记这一种）：plugin、verb（插件工具名，like / comment /
#   reply / repost / subscribe / post / unlike / unrepost / unsubscribe / delete）、site（在哪：B站、油管、X，别的网页是主机名，发帖是 where）、
#   args（她填的：text、n、where、picture 的写法、delete 的 url；图的字节不记）、on（在正看着的哪一页上做的；发帖、删掉没有）；
#   做成了有链接的带 url（她发的那一条，删掉照它认），没做成带 error（平台的原话，或没连上、没等到回音），做没做成说不准的
#   （插件那边没等到回音，或插件说点了、发了却没等到结果）另带 unsure
PERSON = "person"  # 认识的人（第 9 节，群里的人一人一页）：id（用户 ID，QQ 的带 qq: 前缀）、name（当时的名字）、text（整页）
READ = "read"  # 拿起手机，读完全部未读。清醒期带 by：look_at_phone（它自己看的）/ reflex（危机反射，下意识看的）/ chatting（正在聊，身体直接读的）/ face（听见他当面说的，只清 seqs 里那几条、不动手机未读）
DECISION = "decision"  # 保险丝烧断后的反射回复（who=reflex）；旧身体还记想或嘴的决定 + 理由（只读）
MESSAGE_OUT = "message_out"  # 它对他说出口的一段、发给他的一条。via 是 face（正文，在客户端里说，带 device 出在哪台）或聊天软件的名字（discord / qq，「聊天·说」「聊天·发」）；没说出去记 failed（原因，比如"你不在客户端上""他不在「书房电脑」前"），不改道。回他某一条的带 reply_to（那条在聊天软件上的编号）。
# 客户端那条路（via face）：交给那台时先记 handed，那台放完回了"说了"才记这条（带 id、received：回声到的时刻）；
# 插话后那台丢下没放的记 failed + held，过了截止还没回的记 failed + unsure（不确定说出来没有）
# 旧档案里还有：没 via 的（只接 Discord 时）、note 纸条 / watch 通话的那台（11-07～11-18）、face_failed / note_failed / watch_failed（那条路没成、改走聊天软件的原因）
HELD = "held"  # 发到一半他插话了：剩下没发的几条先停住，交还给它，下一轮由它定（第 6 节）
SCENE = "scene"  # 客户端那边的一份：device、why（通话里它挑出来的：first 刚开的第一张 / changed 有了变化；
# asked 身体要的（心跳），11-19 改版以前还是她看一眼、听一下要的，带 what；refused 没给看），
# main、board（图，存在 images/peek）、notes（之前攒的字）、sound（这段时间的声音写成的字）、received；没给看带 refused，坏了带 bad
CALL = "call"  # 通话开 / 关：面对面（她在那台、他在跟前、她醒着）、她开着看或听时身体开，see / hear 是她那头收着什么；
# 不面对面了、她关了就关。device、on、see、hear、pace（[最少, 最多隔几秒]，她的专注度换成的，12-12 起）、why（restart 身体重启时记成停了）。11-19 改版以前记的是 what（screen / camera）和 why
GIVE = "give"  # 面对面时他那头给什么（交接文档 give 一节）：device、image（screen / camera / 空 不给画面）、sound（开没开麦克风）、computer（电脑里的声音给不给听，11-26，以前录的没有）、
# why（connect 那台连上时就这样 / switch 他拨了开关）、received。那台断开就不算了（state.gives 跟着 device 事件清掉）
VOICE_ZH = "voice_zh"  # 只在旧档案里：那时借他电脑的嗓子念，这是它能不能念中文（available）
HANDED = "handed"  # 正文的一段交给了那台客户端、还没回"说了"：id（气泡编号）、device、text、part、of、proactive，
# 念了的带 voice（秒）/ voice_failed（旧档案里借他电脑的嗓子念的另带 voice_by，哪台），带表情动作的 look，图 image。回声到了照它记 message_out（dfy/outbox.py）
ACTION_START = "action_start"  # 开始一项活动。清醒期：action 是工具名，label 是监视器的说法；算做事的工具带 work（11-14，
#   停顿按它认这一串做过什么）。让出时间的另带 wait（wake_on_message）和 until：歇（rest，action 是 settle）、
#   做完一串以后的停顿（11-14：action、label 还是刚做的那件事，params.pace 带 did 这一串做过的几样、since 这一串从几点做起、
#   tokens 这一串的新 token），11-14 以前还有 wait 工具
ACTION_END = "action_end"  # 活动结束（做完 / 被打断；旧身体还有看门狗判定挂了的）
WATCHDOG = "watchdog"  # （旧身体，只读）看门狗检查
MODEL_IO = "model_io"  # 一次模型调用的原始响应（或报错），离线回放靠它喂回去
MODEL_CALL = "model_call"  # 一次模型调用：谁、哪个模型、花费
ERROR = "error"  # 异常照实记
ACCESS = "access"  # 历史遗留事件类型（不再写入或播报，仅保留常量兼容旧档案读取）
PLUGIN_IO = "plugin_io"  # 一次插件调用（列工具 / 调工具）的原始返回，离线回放靠它喂回去
SEEN = "seen"  # 一条见闻：我在哪看到了什么（来源"网上"，藏指令的打标记，第 9 节）；同一链接只记一次
BROWSED = "browsed"  # 看完一批：一共几条、其中新的几条（看过的不再记成见闻）
CAPABILITIES = "capabilities"  # 能力表变了：多了 / 少了哪些能力（第 5 节）
SEED = "seed"  # 冷启动的种子原文：他写给它的（第 11 节）；档案从种子和第一版人格开始
PERSONA = "persona"  # 人格的一个版本（全文）：自传 + 我和他；每次修改先记这条（第 9 节）
PERSONA_REVIEW = "persona_review"  # 一次人格评估：改没改、为什么（大部分时候不改）
# 愿望层与两本账（第 5、10 节）。add 的那条事件 seq 就是条目的 id；其余 op 带 id。
# 身体不再写这三种（长期愿望并进人格和长期记忆，两本账收成 AGREEMENT）；旧档案照样折叠，迁移（dfy/layers.py）要读。
# 旧档案冷启动时，自传里没做完的事（persona 事件的 unfinished）直接折叠成最初的长期愿望，不另记 add；
# 新档案的冷启动把它们写进长期记忆（memory，by cold_start），不算愿望
WISH = "wish"  # （旧身体，只读）长期愿望：add（夜里升上来的）/ keep / advance（进度、下一步、上次试的结果）/ drop（写理由）
PROMISE = "promise"  # （旧身体，只读）承诺账：add（嘴说话时自己记的）/ kept / owed / drop（写理由）；id "owed" 指欠着的回复
PREDICTION = "prediction"  # （旧身体，只读）预测账：add（想记的判断 + 哪天见分晓）/ hit / miss / untestable
NIGHT_REVIEW = "night_review"  # （旧身体，只读）一次睡前审（愿望和两本账）做完了：审的是哪条事件之后的事
# 记忆层（第 9 节）。add 的那条事件 seq 就是条目的 id
IMPRESSION = "impression"  # （旧身体，只读）印象：add（夜里定稿的，带来源）/ drop（忘掉，写理由）；合并 = 几条 drop + 一条 add
DRAFT = "draft"  # （旧身体，只读）话题一换，嘴顺手写的一句草稿：刚才那段聊了什么；夜里定稿或丢掉
SHARE = "share"  # （旧身体，只读）待说池：add（夜里从见闻里挑的）/ used（找他聊时说了）；放久了按时间过期，不另记
LATER = "later"  # 白天想改记忆、留给今晚落定的一条（11-13 用户定"白天提出、夜里落定"）：tool（revise_memory 这样的工具名）、
#   args（当时的参数原样）、about（改的是哪一份）。夜里那条刺激里一条条摆出来；整理完（memory_tidy）清掉
MEMORY_TIDY = "memory_tidy"  # 一次睡觉整理做完了：整理的是哪条事件之后的事；积压清空
RECALL = "recall"  # （旧身体，只读）一次显式回忆：翻了档案里哪几句、想起了什么、有没有想起来
LOOK = "look"  # 读消息时看了他发的一张图：看到了什么；没下载下来、没看成也照实记（第 6 节）
GROUP_LOOK = "group_look"  # 看群时看了一张图（最近 GROUP_LOOK_RECENT 条里的）：msg（那条 group_in）、channel、
#   channel_name、file、seen 或 fact，同 look；不进和他的对话。「群·看头像」看的不属于哪条消息：没有 msg，
#   带 avatar: true、author、author_id、him、text（谁的头像）和 images（存好的那张），自己就当发图的那条用
GROUP_HEAR = "group_hear"  # 「群·听」听了群里的一条语音：msg（那条 group_in）、channel、channel_name、n（第几条语音）、
#   text（听写成的那句，同私信的 voice_text）、voice（存好的那一项，同 message_in 的 voices：file、type、bytes、seconds、
#   heard_by、cost……；没下载下来没有）；取不到（软件没连上、超时）、没听成（没下载下来、太大、听写失败）带 error、不带 text，
#   不算听过（再问再去取），下载下来了的照样带 voice。cost 算进今天的钱。回放按它喂回去
MOOD = "mood"  # （旧身体，只读）情绪描述的一个版本（第 7 节）：想写的，因为哪件新事、当时的身体信号；没有新事不写
MEME = "meme"  # （旧身体，只读）梗库（第 9 节）：add（夜里记下的，来源网上 / 我们）/ used（嘴用了）/ caught（他接没接住）/ fade（过气）/ drop
COLLECT = "collect"  # 收藏夹（第 9 节）：add（它看了喜欢、收下的网上的图：描述、标签、文件名、出自哪页）/ remove（移出，写理由）/ lost（图没了）/ moved（文件换了地方存：id、storage）/ sticker（起、改、取消表情包名字：id、name，空为取消）；add 也可带 sticker；记录永远留着
DIARY = "diary"  # 一篇日记（第 3、9 节）：一天一篇，第一人称；day 是哪一个生活日（旧身体记的没有 day，按事件时间算）
# 记忆分成的几层（第 9 节）。整段替换的文档：每条事件是一版全文
MEMORY = "memory"  # 长期记忆（part=longterm）/ 学到的（part=learned）的一份新版本：part、text
LONGTERM, LEARNED = "longterm", "learned"  # memory 事件的 part
SPEECH_STYLE = "speech_style"  # 它自己的「怎么说话」的一份新版本（第 6 节）：text、sources（依据的编号，至少一条他的消息）
AGREEMENT = "agreement"  # 约定（第 5、10 节）：add（text、due 哪天见分晓）/ done / drop（id、result 一句结果）；id 是 add 的 seq
# 会话：会话是事件表的视图，最近一条 session_start 以后的折叠成 messages（dfy/session.py）
SESSION_START = "session_start"  # 一段会话开始：kind（awake）、system（全文，开始时冻结）、persona_version、tools（指纹）；
#   emojis（12-05 以前记的：那一段聊天软件上的表情、贴纸清单，现在不记了）
STIMULUS = "stimulus"  # 推给它的一条 user 消息（攒下的刺激合成一条）：text；took 是这次给了队列里的哪几条（pending 的 seq，11-13）
PENDING = "pending"  # 还没给它的一条刺激进了队列（dfy/kernel/stimuli.py，11-13）：text（带好 [HH:MM:SS] 的那一行）、
#   level（along 附带 / plain 平常 / ring 叫醒 / jolt 惊醒）、kind（是什么事：buzz / said / knock / moved / came / heard（镜头那边的动静，11-14）/ result /
#   unsent / beat（完整状态，这一阵费的体力从它重新算），别的不叫醒人的没有）、group（[群名, channel]，群里的话才有）、held（歇下来整理时到的，先攒着）、at（这件事真正发生的时刻：他开口、她那句放完的那一刻，
#   一份里按它排；没有就是这条的 ts）。这条的 seq 就是它的编号。
#   op release：攒着的放回来（歇完了、没歇成）；op drop：ids 这几条不给了，why（ended 这一段会话结束了 / empty 没有字）。
#   给了它的记在 stimulus 的 took 里。先记这条、再记"已读"：中间断了，重启后还在队列里
CHAT_QUIET = "chat_quiet"  # （11-14 起不再记，旧档案照样折叠）聊天安静计时：收到消息、回复完成、取消或推过提示
TURN = "turn"  # 它的一轮：content、reasoning（reasoning_content 原样）、tool_calls（API 原样）、effort、prompt_tokens、finish、
#   output_tokens（这一轮她写了多少，11-14；停顿按它和眼前新增的算，之前录的没有）、
#   image_bytes（这一轮带的图发给模型时一共多重，脑子的余量按它算）、image_tokens（这些图在模型那边大约一共多少 token，
#   身体按像素估的，体力按它把图和字分开算，11-23）；图只留一句话的那几轮这两样都不记；
#   tool_choice（面对面提醒过"有话没说"后临时关工具的那一轮记 "none"，正常轮不记，12-02）
TOOL_RESULT = "tool_result"  # rest：这一屏没给完的那段（不进会话，more 接着给）；more_of：这是接着哪一条给的（11-13）。一个工具调用的结果：call_id、name、content（照原样，进会话的就是这段）
FORGET = "forget"  # 遗忘：call_ids（旧工具结果）、images_before（分批卸掉较早消息里的图，保前缀缓存）或 indices（触发内容审核的消息遮蔽原文和图，why="content_risk"）
SESSION_END = "session_end"  # 会话结束：why（done / nap / rest / fuse / forced / late / dozed；dfy/core 记 tidy / switch / hand 她手上那张表变了（旧档案，现在先整理、记 tidy）/ content_risk 历史内容过不了审核切段）；去睡的带 asleep_until（定好几点醒）；
#   notes：最后那一轮还没交给它的回执（"说出口了"），醒来时一起给
SENSE = "sense"  # 反射 / 直觉 / 小脑的一次判断：layer、question、答（p 等）、by（谁判的）、error（取代 perception）
NOTE = "note"  # 笔记本（dfy/notebook.py，记忆分层以前那一层）：write（title、text、pinned、source）/ pin / unpin / delete（title）。
#   身体不再写它（记忆分成 MEMORY / DIARY / AGREEMENT），只有迁移旧档案时写（dfy/migrate.py）；旧档案照样折叠，
#   迁移要用
NIGHT_CHECK = "night_check"  # 夜里的校对员看了一遍（dfy/nightcheck.py）：findings（有话的几条），或 error（没看成）
NIGHT = "night"  # 夜里整理：start（asleep_until 定好几点醒、since_seq 上次整理）/ stop（why：crisis 被惊醒）；done 或强制睡由 session_end 结束
REST = "rest"  # 休息：start（why：rest 它自己歇 / nap 去睡但离上次整理不够久 / full 眼前装不下了，身体强制；minutes 写完再歇
#   多久；nap 带 asleep_until）/ stop（why：limit 到了上限没写成 / stopped 停下来没写 / crisis 被惊醒）。
#   写成了由 today + session_end（rest，或 nap 睡到 asleep_until）结束
TODAY = "today"  # 一次记"今日已经发生"（休息时写的）：add（[{id, text}] 加在后面）、drop（[{id, why}] 点名删掉的和理由）、
#   upto（写下时最新的那条事件的 seq）。10-31 以前是整段替换的 text（旧档案照样折叠成一条）。
#   11-09 起 drop 并进这次新条目的还带 into（那条的 id）
ACT = "act"  # 她能做的那几样的起止（dfy/core/）。act=rest / sleep 开始（minutes 她定的多久、
#   why：self 她自己选 / forced 指针到头身体强制）；act=up 回到醒着做事（why：done 到点 / full 指针回满 / woke 被叫起来 /
#   crisis 危机）；act=tidy 整理开始（why：self 她自己选 / forced 脑子的余量用光 / big 大睡醒来前那次，
#   整理完开新会话由 session_end / session_start 记）；act=face 她改了「面对面」（改了哪几样记哪几样：voice 语音 / 文字，
#   see、hear 看不看、听不听，折进 state.speak_mode / see / hear）；11-19 以前切说话形式是 act=voice（mode）
SICK = "sick"  # 有一根指针到头、判断接口判出她靠自己已经拉不回正常的数（op=start，what：身体要强制什么），强制停下等他介入；
# 他处理过用 scripts/heal.py 放开（op=end，who、reason）。监护系统看它通知他
FEEL_SET = "feel_set"  # 调指针（11-28，scripts/set_feel.py，别的进程写的）：他手动改体力、精力。vigor / energy（改成多少，可以只有一根）、
#   who、reason。折叠到这一条就照它的数，后面从这里接着算
RESTORE = "restore"  # 白天误删的今日已经发生放回去（scripts/restore_today.py，别的进程写的）：
#   ids（从"白天删掉的"挪回来的编号，原来的文字和记下的时间不变）、about（为什么）。不动 upto
MIGRATE = "migrate"  # 旧档案迁移（dfy/migrate.py）：pages（迁成了哪几页）、left（想随身、带不下的）、counts、about（说明）；
#   之后第一次醒来告诉它
LAYERS = "layers"  # 迁移到分层记忆（dfy/layers.py）：搬去长期记忆/学到的/日记的各是哪几页、哪些没带上、counts、about；
#   之后第一次醒来告诉它
DEVICE = "device"  # 形象的一台设备能去 / 不能去了（第 17 节）：name、on、why（connect / disconnect 断线过了宽限 / privacy 隐私模式）、
#   received（信号到的时刻，ISO、UTC，同 ts 的格式；断线的是断线时刻加宽限）：回放时信号按它到（devices.replayed），
#   她在想、跑工具时到的几条要等主线程下一圈才一起记，ts 排不出先后。11-10 以前录的没有，按 ts
PRESENCE = "presence"  # 他在 / 不在某台设备前（第 17 节）：device、on、why（signal 亮熄信号 / disconnect / privacy）；
#   signal 的带 received（同 device）；disconnect / privacy 是那台不能去了跟着熄掉的，不带
SCREEN = "screen"  # （新代码不再记，旧档案照样折叠）看了一眼他的屏幕（第 17 节，look_at_screen）：device，看到的 file、type、bytes（存在 images/web）；
#   他那边没给看是 refused（off / blocked / absent / failed），传来的图坏了是 bad，没送到、没回是 error
PET_ACTIONS = "pet_actions"  # 会话开始时各台客户端声明的动作清单（第 17 节）：devices（设备名 → 四类动作），这一段里不变；
#   没连着的那台沿用最近一次的
POSE = "pose"  # 它有意做了一个动作（pose 工具）：device、action、seconds；框出一块的是 box（左、上、右、下，画面的百分比）
# 不带 action；没送到那台是 error
MEDIA_TASK = "media_task"  # 后台创作：start，ready（哪一圈收到），done / broken。id 指向 start，费用留在各自的结果事件。
# 下列三种作品已生成但本地保存失败，记 save_error 和费用，不记路径或文件，也不再请求。
DRAW = "draw"  # 画了一张（draw 工具，第 5 节）：prompt、refs（参考图的写法）、size、path（放进工作室的路径）、
#   groups（群里的话叫起来的这一轮：那几个群的 channel，算冷却）；
#   画成了带 file、type、bytes（存在 images/web）、usage、cost，没成带 error。回放按它喂回去（dfy/replay.py）
ANIMATE = "animate"  # 让一张图动起来（「画画·动」，第 5 节）：what（第一帧的写法）、prompt（怎么动）、seconds、path（GIF 放进工作室的路径）、
#   groups（群里的话叫起来的这一轮：那几个群的 channel，算冷却）；
#   做成了带 file、type、bytes（mp4，存在 images/web）、gif（GIF 的文件名，也在 images/web）、cost，没成带 error
COMPOSE = "compose"  # 写了一首（compose 工具，第 5 节）：model（旧记录省略）、prompt、lyrics（她给的歌词，器乐为空）、refs（参考图的写法）、
#   groups（同 draw，算冷却）、path（放进工作室的路径，写成了才有）；写成了带 file、type、bytes（存在 images/music）、text（Lyria 交回的歌词结构）、cost，
#   没成带 error。回放按它喂回去（dfy/replay.py）
LISTEN = "listen"  # 替她听了一段（listen 工具，dfy/ear.py）：path（工作室里的）、want（她想要什么样的，没写为空）、by（谁听的）；听成了带
#   text（听到的）、compare（对照想要的，没写想要什么为空）、seconds、cut、cost、usage（每次请求一项），对照那遍没成带 compare_error；
#   没成带 error（请求已经付了钱的另带 cost，照样算进今天）。回放按它喂回去（dfy/replay.py）。工具交回的声音片段（逛·听）听的是视频里的一段：没有 path、want、compare，
#   换成 via（哪一家的工具，名片上的块）、title、url、start、end（截的是视频的第几秒到第几秒）
HELPER = "helper"  # 交给子代理的一件事（dfy/helper.py，第 5 节）：start（task、budget、provider）/ step（id、n、provider、model、cost、
#   token、text、calls，这一轮做了什么）/ done（id、ok、task、report；身体重启断了的带 broken）/ told（id，已经告诉它了）
KNOCK = "knock"  # 他敲门（11-07，双击呼吸灯）：到的时候记 device、received（同 device）；它看到后第一轮想完记 device、result（came 过来了 /
# said 没来但说了话 / stayed 没来也没说话 / asleep 睡着没叫醒 / resting 歇着先攒着），回给那台客户端
PEEK = "peek"  # （新代码只在启动时把旧档案里还开着的记成停了）窥屏开 / 关（11-07）：device、on、why（peek 它自己 / gone 他走开了 / moved 它离开那台 / asleep 睡下、
# 歇下 / off 他那边关着截屏 / restart 身体重启）。窥屏开着时（on 都是 true）还有
# why focus：它用 peek 的 focus 换盯着的那块，focus（窗口 id；null 回到跟着他的鼠标）、mark（全景上的编号，回到跟着鼠标是 0）、
# title（那个窗口的标题，通道收的时候已经截过；回到跟着鼠标没有）；
# why focus_gone：客户端报它选的那块没了（peek_frame 的 focus.gone），身体忘掉它选的，focus、mark、gone（closed /
# minimized / covered）；
# why every（11-11）：它用 peek 的 every 定多久看一轮，minutes（0 回到每到一段就看）。
# 重启时窥屏本来就停，状态不折叠焦点、节奏
CAMERA = "camera"  # （旧档案里的；现在是 give）一台设备的摄像头能看了 / 不能看了（11-11）：device、on、why（connect 那台连上时
# 开关就开着 / switch 他拨了开关 / disconnect 那台断线过了宽限 / privacy 那台开了隐私模式）、received（同 device）；
# 那台说了能出它的话（hello 的 speech，11-14）的，on 的那条带 speech: true（话走哪条路要用，state.speakers）
WATCH = "watch"  # （新代码只在启动时把旧档案里还开着的记成停了）它通过一台设备的摄像头看，开 / 关（11-11，watch 工具）：device、on、why（watch 它自己 / off 那台的摄像头
# 不能看了 / asleep 睡下、歇下 / restart 身体重启）；开着时 why every 是它定多久看一轮，minutes（0 回到每到一段就看）。
# 重启时本来就停，状态不折叠节奏
WATCH_FRAME = "watch_frame"  # （新代码不再记，旧档案照样折叠）看摄像头时客户端送来的一段（交接文档 view 一节；校验在 dfy/pet.py 的 _view_segment）：
# device、seconds（离上一段几秒，第一段 0）、shots（[{file, type, bytes, age}]，按时间排、最新的在最后；age 是打包前几秒拍的，
# 时刻按 received 往前推；图在 images/peek，只留一天）；没给看的记 refused，整段坏了记 bad。received 同 peek_frame
WATCH_SOUND = "watch_sound"  # （新代码不再记，旧档案照样折叠）看摄像头时那台的麦克风录到的一段声音（11-13，交接文档 sound 一节）：device、seconds（多长）、
# text（耳朵听写的，没人说话为空）、sound（听起来是什么）、cost（耳朵花的钱，算进今天的）；没听成记 bad（原因）。
# 声音不留，只记字。received 是通道收到这段的时刻（这段声音到那时为止）。耳朵判末尾那句没说完的带 done: false
# （11-14，身体等下一段接上再给她；说完了的不记这一项）；人声全是电视、视频里放出来的带 played: true（不算有人在说话）
RELAY = "relay"  # 替客户端问了一次（dfy/relay.py、交接文档 ask 一节）：device、received、req（客户端的请求号）、
# what（important / to_her 判断，write_picture / write_sound 写字）；判断的带 question、by、yes、value、confidence，
# 写字的带 text（和 sound）；没成的带 error。cost（算进今天的钱）、tokens（替她看、听用了多少 token，体力照它掉）、
# calls（每次模型调用：provider、model、ok、cost、input_tokens、output_tokens、error）、
# switched（JEV 挂了退替身那几次）。原始请求和响应不留：回放按这一条把信号喂回去，不再问模型
PEEK_FRAME = "peek_frame"  # （新代码不再记，旧档案照样折叠）窥屏时客户端送来的一段（11-07 是一张，11-10 改成一段，交接文档 frame 一节；校验在 dfy/pet.py）：
# device、seconds（离上一段几秒，第一段 0）、screen（全景，存下的 file、type、bytes，images/peek，只留一天）、
# windows（[{id, app, title, rect: [x, y, w, h], visible}]，坐标是全景图里的像素）、mouse（at: [x, y] 或 null，
# spots: [{rect, seconds}]）、focus（id、chosen、gone 空串或 closed / minimized / covered、
# shots: [{file, type, bytes, age}]，age 是打包前几秒拍的，时刻按 received 往前推；没有焦点窗口时没有 focus）；
# 客户端本机听写的这段时间电脑里的声音记 audio。旧客户端送的一张只有 screen（和 audio），没有 seconds、windows、mouse；
# 更早录的（11-10 以前）顶层就是那张图的 file、type、bytes。没给看的记 refused，整段坏了记 bad
# （focus 头合规时 bad 也带着 focus 的 id、chosen、gone，不带 shots：客户端报了焦点没了不能漏）。
# received 是通道收到这一段的时刻（ISO，同 ts 的格式，UTC；同 device、presence、knock）：段的时刻（全景是几点的、裁图的时刻往前推 age）按它算，
# 回放时信号也按它到。她在想、跑工具时到的几段要等主线程下一圈才一次记下，ts 几乎一样，不能拿来排先后。
# 11-10 以前录的没有 received，按 ts
MOVE = "move"  # 它去了哪台（第 17 节）：to（设备名；回自己那边是 null）、why（go_to 它自己去的 / gone 那台不能去了；
# 11-18～11-19 的 follow 是身体让她跟着他）
TOOL_WAIT = "tool_wait"  # 外面的工具那边在等她什么（Outside._io）：tool（工具名，他的门转去的算在那个工具上）、
#   text（过了遮挡的那一句；空的是不等了）。原话记在那次 plugin_io 的 waiting 里
DOOR = "door"  # 他在她工具的页面上做了一次操作（dfy/organs/door.py）：tool（哪个工具，声明里的名字）、path（什么操作）、
#   body（页面发的参数）、received（信号到的时刻，同 knock）；回放时按它还原成信号（devices.replayed）
GAME = "game"  # 旧档案：牌桌在身体里时的一局：start（game 下的什么、her 她执 black / white、by 谁开的）/
#   move（id、side、at 下在哪、by；这一步下完分出了胜负带 over：win / draw，赢了的带 winner）/
#   end（id、why：resign 认输 / dropped 换新的一局时弃掉的，by）。id 是 start 那条的 seq，by 是 him / her；
#   他在牌桌网页上做的带 received（信号到的时刻，同 knock），回放时按它还原成信号（devices.replayed）

# 属于病历（内心记录）的类型（第 15 节）。写进每一行的 inner 列，但这一列只是历史标记：
# 监视器和排障脚本按 kind 自己挑，不读它
INNER_KINDS = frozenset({SNAPSHOT, PERCEPTION, DECISION, MODEL_IO, PLUGIN_IO, SEEN, BROWSED, HELD,
                         PERSONA, PERSONA_REVIEW, WISH, PROMISE, PREDICTION, NIGHT_REVIEW,
                         IMPRESSION, DRAFT, SHARE, MEMORY_TIDY, RECALL, LOOK, GROUP_LOOK, GROUP_HEAR, MOOD, DIARY, MEME, COLLECT,
                         SESSION_START, STIMULUS, TURN, TOOL_RESULT, FORGET, SENSE, NOTE, TODAY, RESTORE,
                         MEMORY, AGREEMENT, SPEECH_STYLE, PERSON, NIGHT_CHECK, HELPER, PENDING, LATER, TOOL_WAIT})

_SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    seq     INTEGER PRIMARY KEY AUTOINCREMENT,
    ts      TEXT    NOT NULL,
    tick    INTEGER,
    kind    TEXT    NOT NULL,
    inner   INTEGER NOT NULL,
    payload TEXT    NOT NULL
);
CREATE INDEX IF NOT EXISTS events_kind ON events(kind);
CREATE INDEX IF NOT EXISTS events_ts ON events(ts);
CREATE TRIGGER IF NOT EXISTS events_no_update BEFORE UPDATE ON events
BEGIN SELECT RAISE(ABORT, '事件表只追加'); END;
CREATE TRIGGER IF NOT EXISTS events_no_delete BEFORE DELETE ON events
BEGIN SELECT RAISE(ABORT, '事件表只追加'); END;
CREATE TABLE IF NOT EXISTS state_checkpoint (
    slot INTEGER PRIMARY KEY CHECK(slot = 1),
    seq INTEGER NOT NULL, version INTEGER NOT NULL, body BLOB NOT NULL, checksum INTEGER NOT NULL
);
"""
_COLUMNS = "seq, ts, tick, kind, inner, payload"
_INSERT = "INSERT INTO events (ts, tick, kind, inner, payload) VALUES (?, ?, ?, ?, ?)"
_BUSY_SECONDS = 30  # 别的进程正在写时等多久（WAL 下读写不互相挡，只有两边同时写才要等）
_BATCH = 200  # 长迭代一次取多少行：取完这一批语句就结束，不让一条读语句一直开着


@dataclass(frozen=True)
class Event:
    seq: int
    ts: datetime
    tick: int | None
    kind: str
    inner: bool
    payload: dict[str, Any]


def retracted(payload: dict) -> tuple[int, ...]:
    """同一条未读私信撤回的所有版本和预览。只有一条时档案沿用原先的单个编号。"""
    seqs = payload.get("retracts", ())
    return (seqs,) if isinstance(seqs, int) else tuple(seqs)


class EventLog:
    """三个进程共用一个事件表（身体写；监视器只读；备份只读），所以开 WAL：读不挡写。"""

    def __init__(self, path: Path | str, readonly: bool = False, *, immutable: bool = False):
        """readonly：只读打开已有的事件表（状态监视器、离线脚本用），不建表、不能写。
        immutable：只读挂载 + WAL 且身体已正常关机（-wal/-shm 已删）时的只读兜底（同 dfy/backup.py）。"""
        self.path = None if path == ":memory:" else Path(path)
        self.readonly = readonly
        self._tx = False  # 在一个写事务里（atomic 那一批，或 writing）
        self._atomic = False  # 在 atomic() 那一批里
        if readonly:
            query = "?mode=ro&immutable=1" if immutable else "?mode=ro"
            self._db = sqlite3.connect(Path(path).resolve().as_uri() + query, uri=True,
                                       timeout=_BUSY_SECONDS, check_same_thread=False)
            return
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        # 事务自己管（writing / atomic 里显式 BEGIN IMMEDIATE），不用 sqlite3 模块隐式开的事务
        self._db = sqlite3.connect(str(path), timeout=_BUSY_SECONDS, isolation_level=None, check_same_thread=False)
        if path != ":memory:":
            self._db.execute("PRAGMA journal_mode=WAL")  # 记在库文件里：以后谁打开都是 WAL
        self._db.executescript(_SCHEMA)

    @contextmanager
    def atomic(self):
        """这期间追加的几条要么一起写进去，要么一条都不留（迁移用）：中途出错整批回滚。
        回滚以后，同一期间折进内存状态的那几条也不作数了：经 Recorder.atomic 写的，Recorder 会把状态退回去。"""
        if self._atomic:
            raise RuntimeError("已经在一批里了")
        self._atomic = True
        try:
            with self.writing():
                yield
        finally:
            self._atomic = False

    @contextmanager
    def writing(self):
        """一次写：先拿写锁（BEGIN IMMEDIATE），这期间读到的就是最新的，别的进程插不进来；里面抛异常，这期间写的都不留。
        已经在一个写事务里（atomic 那一批、外面一层 writing）就用保存点，出错只撤这一段，外面那层照常。"""
        if self._tx:
            self._db.execute("SAVEPOINT w")
            try:
                yield
            except BaseException:
                self._db.execute("ROLLBACK TO w")
                raise
            finally:
                self._db.execute("RELEASE w")
            return
        self._tx = True
        try:
            with self._db:
                self._db.execute("BEGIN IMMEDIATE")
                yield
        finally:
            self._tx = False

    def append(self, ts: datetime, kind: str, payload: dict[str, Any], tick: int | None = None) -> Event:
        """追加一条。返回的事件和重启时从表里读出来的一样（时间是 UTC，payload 是 JSON 解码回来的），
        逐条 apply 和从头 fold 才一致；调用方事后改自己那个 dict 也影响不到状态。"""
        inner = kind in INNER_KINDS
        body = json.dumps(payload, ensure_ascii=False, default=str)
        with self.writing():
            last = self.last_ts()
            if last is not None and ts < last:
                raise ValueError(f"事件时间倒流：{ts} 早于上一条 {last}")
            cur = self._db.execute(_INSERT, (_ts(ts), tick, kind, int(inner), body))
        return Event(cur.lastrowid, ts.astimezone(timezone.utc), tick, kind, inner, json.loads(body))

    def all(self) -> Iterator[Event]:
        return self.since(0)

    def since(self, seq: int) -> Iterator[Event]:
        """seq 之后的事件（不含 seq）。"""
        return self._scan("", (), seq)

    def of_kinds(self, *kinds: str, since: int = 0, before: int | None = None) -> Iterator[Event]:
        """这几种类型的事件，按 seq 排（只取 since 之后、before 之前的）。走 kind 索引，别的类型不读、不解码。"""
        return heapq.merge(*(self._scan("AND kind = ?", (k,), since, before) for k in kinds), key=lambda e: e.seq)

    def latest(self, *kinds: str) -> Iterator[Event]:
        """这几种类型的事件，从最新的往前（找"最近一条满足某条件的"，找到就停，前面的不读）。分批取，同 _scan。"""
        def back(kind: str) -> Iterator[Event]:
            before = None
            while True:
                rows = self._db.execute(
                    f"SELECT {_COLUMNS} FROM events WHERE kind = ?" + ("" if before is None else " AND seq < ?")
                    + f" ORDER BY seq DESC LIMIT {_BATCH}", (kind,) if before is None else (kind, before)).fetchall()
                for row in rows:
                    yield _row(row)
                if len(rows) < _BATCH:
                    return
                before = rows[-1][0]

        return heapq.merge(*(back(k) for k in kinds), key=lambda e: e.seq, reverse=True)

    def exists(self, *kinds: str) -> bool:
        """有没有这几种类型的事件（任意一种）。"""
        marks = ", ".join("?" * len(kinds))
        return bool(self._db.execute(f"SELECT EXISTS(SELECT 1 FROM events WHERE kind IN ({marks}))", kinds).fetchone()[0])

    def last_of(self, *kinds: str, before: int | None = None) -> Event | None:
        """这几种类型里最新的一条（before：只看这条之前的）。"""
        cond, extra = ("", ()) if before is None else (" AND seq < ?", (before,))
        rows = [self._db.execute(f"SELECT {_COLUMNS} FROM events WHERE kind = ?{cond} ORDER BY seq DESC LIMIT 1",
                                 (k, *extra)).fetchone() for k in kinds]
        rows = [r for r in rows if r]
        return _row(max(rows)) if rows else None

    def between(self, start: datetime | None, end: datetime | None = None, *,
                kinds: tuple[str, ...] = ()) -> Iterator[Event]:
        """事件时间在 [start, end) 里的事件，按 seq 排；None 是不设这一头。事件时间随 seq 只增不减，所以按时间找到两头的 seq 就行。
        kinds：只要这几种（走 kind 索引）。"""
        lo = self._first_at(start) if start is not None else 1
        hi = self._first_at(end) if end is not None else None
        if lo is None:
            return iter(())
        if kinds:
            return self.of_kinds(*kinds, since=lo - 1, before=hi)
        return self._scan("", (), lo - 1, hi)

    def get(self, seq: int) -> Event | None:
        row = self._db.execute(f"SELECT {_COLUMNS} FROM events WHERE seq = ?", (seq,)).fetchone()
        return _row(row) if row else None

    @property
    def can_checkpoint(self) -> bool:
        """只有常规可写库且整批事件已提交时才能存状态。"""
        return self.path is not None and not self.readonly and not self._tx

    def checkpoint(self) -> tuple[int, int, bytes, int] | None:
        return self._db.execute("SELECT seq, version, body, checksum FROM state_checkpoint WHERE slot = 1").fetchone()

    def save_checkpoint(self, seq: int, version: int, body: bytes, checksum: int) -> None:
        # 与档案在同一个库，在线备份也只会拿到完整的新旧版本之一。
        self._db.execute("INSERT OR REPLACE INTO state_checkpoint VALUES (1, ?, ?, ?, ?)",
                         (seq, version, body, checksum))

    def copy_in(self, events: Iterable[Event]) -> None:
        """原样抄进别的事件表的事件（保留 seq 和时间）。只给离线回放搭临时事件表用。"""
        with self.writing():
            self._db.executemany(
                "INSERT INTO events (seq, ts, tick, kind, inner, payload) VALUES (?, ?, ?, ?, ?, ?)",
                ((e.seq, _ts(e.ts), e.tick, e.kind, int(e.inner),
                  json.dumps(e.payload, ensure_ascii=False, default=str)) for e in events),
            )

    def last(self) -> Event | None:
        row = self._db.execute(f"SELECT {_COLUMNS} FROM events ORDER BY seq DESC LIMIT 1").fetchone()
        return _row(row) if row else None

    def last_ts(self) -> datetime | None:
        """最新一条的时间（不解码 payload：上一条常常是几十 KB 的模型原始响应）。"""
        row = self._db.execute("SELECT ts FROM events ORDER BY seq DESC LIMIT 1").fetchone()
        return datetime.fromisoformat(row[0]) if row else None

    def close(self) -> None:
        self._db.close()

    def _scan(self, where: str, params: tuple, after: int, before: int | None = None) -> Iterator[Event]:
        """seq 在 (after, before) 里、满足 where 的事件，分批取：每一批取完语句就结束，迭代多久都不占着读。
        迭代期间新追加的（seq 更大）也会读到。"""
        if before is not None:
            where += " AND seq < ?"
            params += (before,)
        while True:
            rows = self._db.execute(f"SELECT {_COLUMNS} FROM events WHERE seq > ? {where} ORDER BY seq LIMIT {_BATCH}",
                                    (after, *params)).fetchall()
            for row in rows:
                yield _row(row)
            if len(rows) < _BATCH:
                return
            after = rows[-1][0]

    def _first_at(self, t: datetime) -> int | None:
        """事件时间不早于 t 的第一条的 seq。"""
        row = self._db.execute("SELECT seq FROM events WHERE ts >= ? ORDER BY ts, seq LIMIT 1", (_ts(t),)).fetchone()
        return row[0] if row else None


# 别的进程写进来的那一条带着这个键（值为 True）：同一种事件身体也会自己写（sick、pending），回放按它分得开
OUTSIDE = "outside"


def append_external(log: EventLog, now: datetime, kind: str, payload: dict[str, Any]) -> Event:
    """别的进程往档案里写一条（放回误删的条目、放开病了的她、手动调指针）：
    事件时间取档案里最新一条的时间，身体接着往后写不会撞上"时间倒流"，真实时间记在 at，
    标上 OUTSIDE（回放时原样抄进去，不当成身体该写的）。"""
    with log.writing():
        last = log.last_ts()
        return log.append(last if last is not None else now, kind, payload | {"at": now.isoformat(), OUTSIDE: True})


def _ts(t: datetime) -> str:
    """事件时间一律按 UTC 存：字符串的先后就是时间的先后，按时间查才能走索引。"""
    return t.astimezone(timezone.utc).isoformat()


def _row(row) -> Event:
    seq, ts, tick, kind, inner, payload = row
    return Event(seq, datetime.fromisoformat(ts), tick, kind, bool(inner), json.loads(payload))
