class_name UiStyle
## UI 的单一事实来源：颜色、尺寸、字号、间距、时长。场景和脚本里不写死这些值。

# 形象与布局（逻辑像素）
const AVATAR_HEIGHT := 320.0                 # 帧画布画多高；各画面再乘自己的 scale（形象包条目里，把头对成一样大），设置里的"形象大小"乘在最外面
# 设置里的两条滑条（Settings 的 figure_scale、column_scale）：形象、房子、屋里一起一条，聊天列一条
const SCALE_MIN := 0.5
const SCALE_MAX := 2.0
const SCALE_STEP := 0.05
const SCREEN_MARGIN := Vector2(40.0, 24.0)   # 初始位置：离可用区域右下角
const DRAG_THRESHOLD := 6.0                  # 按下后移动超过这么多才算拖动，否则算点击
const PET_HOLD_MS := 180                     # 头顶按住进入抚摸；横向揉动不用等
# 小房子（她不在这台时画在她的位置上，src/ui/away_house.gd；11-22 取代狐火）。图是 GPT 画的，配方在美术仓库的
# tools/gpt_image/recipes/ui/house_modern/
const HOUSE_DAY := "res://assets/ui/house/house_day.png"
const HOUSE_NIGHT := "res://assets/ui/house/house_night.png"   # 夜里
# 几点到几点算白天（这台设备自己的钟，src/ui/daylight.gd）：房子、屋里、手机摘要页的天照它换，和她睡没睡无关
const DAY_FROM_HOUR := 6
const DAY_UNTIL_HOUR := 18
const HOUSE_SHADER := "res://src/ui/house.gdshader"            # 断开时去色
const HOUSE_SIZE := Vector2(156.0, 156.0)    # 房子按这么大画（门灯的大小、位置照它定），屏上整块放大到 HOUSE_HEIGHT
const HOUSE_HEIGHT := 418.0                  # 房子在屏上多高：和她靠墙站着一样高（形象大小 100% 时）；屋里那一层也画这么大
const HOUSE_LAMP_AT := Vector2(0.703, 0.600) # 门灯在图上的位置（占宽、高的几成，照图量的；两张图是同一个位置）
const HOUSE_LAMP_CORE := 3.6                 # 门灯的芯（半径）
const HOUSE_LAMP_GLOW := 9.0                 # 门灯的光晕（半径）
# 立牌（src/ui/house_sign.gd）
const HOUSE_SIGN_POST := Vector2(5.0, 14.0)  # 牌子底下那根桩多粗、多高
const HOUSE_SIGN_OVERLAP := 26.0             # 立牌压在房子那张图的边上多少（图的四边是淡出去的笔触）
const HOUSE_BOARD_WIDTH := 214.0             # 展开成板子时里面多宽
const TEXT_SIGN_UNTIL := "→ %s"              # 牌子第二行：到几点
const TEXT_SIGN_OUT := "外出"                 # 还不知道她在干什么
const TEXT_SIGN_ASLEEP := "睡觉"
# 屋里（src/ui/room_view.gd）：单击房子看到的那一层。图是 GPT 把她画进同一间屋子里出的
const ROOM_PICTURE := "res://assets/ui/house/room_%s_%s.webp" # 一种样子一整张图，她画在里面；白天、夜里各一张（day / night）
const ROOM_SIZE := Vector2(340.0, 340.0)     # 屋里按这么大画，屏上整块放大到 HOUSE_HEIGHT
const ROOM_SCENE_IDLE := "idle"              # 身体没给样子、没有对应的图：坐在地毯上发呆
const ENTER_SECONDS := 1.2                   # 来到这台时跳出来那一下摆多久
const PEEK_SLIDE_SECONDS := 0.5              # 贴边探头的包：来到这台时从那条边后面滑出来用多久
# 被拎着拖的时候身体跟着晃（src/avatar/avatar.gd）：绕着拎着的那一点摆，横着拖得越快摆得越开，停下来晃几下收住
const HELD_SWING_PER_SPEED := 0.0006         # 每秒拖过一个逻辑像素摆多少弧度
const HELD_SWING_MAX := 0.5                  # 最多摆到多少弧度
const HELD_SWING_STIFF := 60.0               # 往该在的角度回得多急
const HELD_SWING_DAMP := 7.0                 # 晃动收得多快
const HELD_MARGIN := 90.0                    # 拎着时窗口在她四周多留多少，晃起来不被窗口边切掉
const HELD_GRAB_KICK := 1.6                  # 拎起来那一下身体往下坠得多猛（给"伸了多少"的弹簧一个初速，每秒）
# 程序让她动（src/avatar/avatar.gd 的 _process）。"伸了多少"是比例：0.05 是顺着探出来的方向长了 5%，弹簧一样弹几下收住
const SWAY_MAX_STEP := 1.0 / 30.0            # 一帧最多按这么久算：卡了一下别把弹簧弹飞
const STRETCH_STIFF := 140.0                 # 往该有的值回得多急
const STRETCH_DAMP := 9.0                    # 弹动收得多快
const STRETCH_SQUASH := 0.5                  # 伸长时横着窄多少（伸长量的几成）
# 贴边探头时：切口那条线一直留在屏幕边上，只伸缩、顺着边歪、往边后面缩
const PEEK_BREATH := 0.012                   # 呼吸：一伸一缩多少
const PEEK_BREATH_SECONDS := 3.6             # 一呼一吸
const PEEK_NEAR_PIXELS := 320.0              # 鼠标离她多近算靠近
const PEEK_NEAR_STRETCH := 0.07              # 鼠标贴到跟前时往外多伸多少
const PEEK_NEAR_LEAN := 0.22                 # 朝鼠标那边最多歪多少（往里每一个像素，顺着边挪这么多）
const PEEK_LEAN_REACH := 100.0               # 鼠标顺着边偏出去多远就歪到头
const PEEK_LEAN_EASE := 6.0                  # 歪过去跟得多快
const PEEK_IDLE_MIN_SECONDS := 5.0           # 隔多久自己动一下：最短、最长
const PEEK_IDLE_MAX_SECONDS := 11.0
const PEEK_IDLE_KICK := 0.9                  # 自己伸一伸的那一下多大（弹簧的初速，每秒）
const PEEK_TALK_KICK := 0.7                  # 说话时往外弹一下
const PEEK_ARRIVE_KICK := 1.2                # 滑出来到头时弹一下
const PEEK_DUCK_CHANCE := 0.35               # 自己动的那一下有多大机会是"躲一下"
const PEEK_DUCK_RATIO := 0.45                # 躲的时候缩回去多少（探出来的深度的几成）
const PEEK_DUCK_SECONDS := 0.22              # 缩回去、探出来各用多久
const PEEK_DUCK_HOLD_SECONDS := 0.5          # 躲着停多久
const PEEK_MARGIN := 18.0                    # 探头时窗口在她四周多留多少，伸出去、歪过去不被窗口边切掉
const LIGHT_GLOW_MIN := 0.2                  # 门灯的光晕：呼吸时最淡、最浓
const LIGHT_GLOW_MAX := 0.5
const LIGHT_BREATH_SECONDS := 3.2            # 一呼一吸
const PEEK_GAP := 8.0                        # 她头顶挂的东西（她那头开着什么、牌子）之间隔多少
const PEEK_HOVER_SECONDS := 0.3              # 鼠标在立牌上停多久才展开
const LIGHT_KNOCK_SECONDS := 0.6             # 双击敲门时门灯亮一下多久
const KNOCK_TIMEOUT_SECONDS := 30.0          # 敲了门等多久还没结果就说"还没反应"（11-07 暂定）
const KNOCK_RESULT_SECONDS := 6.0            # 结果在立牌上留多久
# 桌面画面那一路（src/senses/screen_sampler.gd）：通话里画面那一路通着时隔多久截一次她那块屏；
# 比画面的缩略图多大、差多少算变了（Picker 照它比，手机用 CAMERA_CHANGE_MIN）
const PEEK_CHECK_SECONDS := 3.0
const PEEK_THUMB_SIZE := Vector2i(64, 36)
const PEEK_CHANGE_MIN := 0.06
const WINDOW_HELPER_READY_SECONDS := 10.0    # 窗口清单助手（src/senses/window_helper.ps1）起来多久还没 ready 就当起不来
const WINDOW_HELPER_REPLY_SECONDS := 10.0    # 问了窗口清单多久没回包就当助手卡住了（平常几毫秒到几十毫秒）
const WINDOW_HELPER_RESTARTS := 1            # 一次通话里助手出事（起不来、卡住、退出）最多重起几次，再出事这次就回 failed
const WINDOW_LIST_LEAD_SECONDS := 0.5        # 每一张先取一份清单，隔这么久再截（比窗口最小化、还原的动画长），截完再取一份
const SCREEN_BLOCKED_FILL := Color.BLACK     # 名单里的程序不在前台、露在整屏上的东西涂成这个色（11-10 用户定）
# 摄像头（手机端，送什么由 Picker 定）：通话里画面那一路通着时隔多久取一张交给它、差多少算变了
const CAMERA_CHECK_SECONDS := 2.0
const CAMERA_CHANGE_MIN := 0.08
const CAMERA_TARGET_SIZE := Vector2i(1440, 1080)  # 相机给的几种分辨率里挑最接近这个的（4:3，整块传感器的视野，11-14；在协议的像素上限以内）
const CAMERA_START_SECONDS := 5.0            # 开了相机多久还没来画面就当开不成
const CAMERA_STALL_SECONDS := 2.0            # 开着的相机多久不来画面就关了重开（缩成小窗时 Godot 自己把它停了，11-14）
# 通话时挑（src/senses/picker.gd、scene_pack.gd）：差过 PEEK_CHANGE_MIN（桌面）/ CAMERA_CHANGE_MIN（手机）算变了，
# 送得多勤照她挑的专注度（call 的 min_gap / max_gap）；之前变化大的最多留几张拼小图；攒着的字、这段时间的声音写成的字各最多多少字
const PICK_CELLS_MAX := 6
const PICK_NOTES_MAX_CHARS := 1200
const PICK_ASK_PIXELS := 640 * 360          # 问"重要吗"的两张图缩到多大（身体那边按低分辨率问）
const PICK_WRITE_PIXELS := 1280 * 720       # 交给身体写成一句的图缩到多大
const PICK_PICTURE_ASKS := 2                # 同时在问的到了这么多个，画面那一路就不问了（身体一次最多 Protocol.ASK_BUSY_MAX 个，剩下的留给他的话）
const PICK_PICTURE_PER_MINUTE := 30         # 画面那一路一分钟最多问几次（身体一分钟最多 Protocol.ASK_PER_MINUTE 次，剩下的留给他的话）
const PICK_SOUND_WAIT_SECONDS := 30.0       # 声音那一路问不了时排着等，等这么久还没轮到就不问了（写成了字的照样当这段时间的声音攒着）
const PICK_BUSY_RETRY_SECONDS := 1.0        # 身体回"太快了"（busy）以后，声音那一路隔这么久再问（不然每一帧都问一遍）
const PICK_JPEG_QUALITIES := [0.85, 0.7, 0.5, 0.35]  # 一张图超过协议的字节上限时一级级降的 JPEG 质量
const PICK_CELL_BOX := 480                  # 小图一格最大多少像素见方
const PICK_BOARD_GAP := 6                   # 格子之间、四周留多宽
const PICK_BOARD_BACK := Color(0.12, 0.12, 0.14)  # 小图的底色（垫宽高比的那几条也是）
const PICK_STAMP_SCALE := 3                 # 每格左上角的时刻，3×5 点阵放大几倍
# 手机的麦克风（src/senses/mic_sense.gd，11-13）：按音量切段。手机上安静时均方根约 0.005、说话约 0.035（11-13 真机量的）
const MIC_BLOCK_SECONDS := 0.1               # 多长算一小块音量
const MIC_LEVEL_MIN := 0.012                 # 一小块的均方根到这么大算有声音
const MIC_LEVEL_FULL := 0.1                  # 界面上音量条顶到头是多大
const MIC_PAD_SECONDS := 0.3                 # 一段的前后各留多久的静
const MIC_SILENCE_SECONDS := 3.0             # 静了多久算这一段说完了（11-14 用户定 3 秒；原来 4 秒）。别再往下调太多：当天试过 1.5 秒，有人说话的段里 3 秒以内的从 13% 涨到 45%，一两秒的半句话被单独拿去听写，她听不清（身体那边接的是听写出来的字，接不回声音）
const MIC_VOICED_MIN_SECONDS := 0.4          # 一段里有声音的时间不到这么久就不送（碰了一下手机）
const MIC_CAPTURE_SECONDS := 1.0             # 取样的缓冲留多长：熄屏时帧率降下来，两次取之间隔得久，默认的 0.1 秒会丢声音（11-14）
const MIC_DEAD_SECONDS := 3.0                # 开着听、这么久一直没有数据进来，就当麦克风是死的，照实报给身体没开麦克风（11-20）
const MIC_RETRY_SECONDS := 30.0              # 死着、还开着听时隔多久重开一次来源（桌面让耳朵重开麦克风，安卓重开录音；插上麦克风不会自己好）
# 手机端的主界面（src/eye/，11-14 定稿"晴天"：颜色取自她的头像，卡片、按钮、气泡是贴纸的质感——米白的纸、一圈棕色的线、
# 底下一道厚边）。按 160 DPI 的逻辑像素写，界面按屏的 DPI 放大
const EYE_BASE_DPI := 160.0
const EYE_FONT_SIZE := 16
const EYE_FONT_SIZE_SMALL := 13
const EYE_MARGIN := 12                       # 屏幕四边、块和块之间
const EYE_SPACING := 12
const EYE_GAP := 8                           # 卡片里面的东西之间
# 颜色
const EYE_COLOR_SKY := Color("#cfe6ff")      # 底：天
const EYE_COLOR_SKY_BAND := Color("#dbecff") # 斜着的一片更浅的天
const EYE_COLOR_SAND := Color("#fdf1cf")     # 底边那道奶黄的弧
const EYE_COLOR_STAR := Color("#fffdf7")     # 天上的四角星
const EYE_COLOR_PAW := Color("#bcd8f5")      # 她还没说话时中间的肉垫
const EYE_COLOR_PAPER := Color("#fffdf7")    # 卡片、按钮、气泡的纸
const EYE_COLOR_LINE := Color("#6b4226")     # 描边
const EYE_COLOR_INK := Color("#4a2f1d")      # 字和图标
const EYE_COLOR_MUTED := Color("#a8845f")    # 一句提示、字前面的小图标（他对着麦克风说的、她只出了字的）
const EYE_COLOR_DIM := Color("#b9a892")      # 关着的
const EYE_COLOR_GOLD := Color("#fdc85a")     # 她头发的金黄：开着、她在看
const EYE_COLOR_GOLD_DEEP := Color("#d99a2b")  # 金色底下那道厚边
const EYE_COLOR_LIP := Color("#d9cdb8")      # 白按钮底下那道厚边
const EYE_COLOR_SHADE := Color("#b9d3f0")    # 卡片、气泡底下那道厚边（落在天上的影子）
const EYE_COLOR_HOT := Color("#f0683c")      # 她眼睛的橙红：正在放的语音、麦克风在听、没连上
const EYE_COLOR_PREVIEW_OFF := Color("#dfe9f5")   # 没画面时预览的底
const EYE_COLOR_PREVIEW_ICON := Color("#a9bdd6")  # 没画面时预览中间的图标
const EYE_COLOR_RULE := Color("#e6d6b8")     # 语音和它的文字版之间那道虚线
const EYE_COLOR_WAVE_IDLE := Color("#d9c7ae")  # 没在放的语音的波形
const EYE_COLOR_SCRIM := Color("#4a2f1d66")  # 设置那张纸后面压暗的一层
# 贴纸的质感
const EYE_LINE := 2                          # 描边多粗
const EYE_LIP := 3.0                         # 卡片、按钮底下那道厚边多高
const EYE_BUBBLE_LIP := 2.0                  # 气泡的
const EYE_CARD_RADIUS := 18
const EYE_TILE_RADIUS := 14                  # 按钮
const EYE_PREVIEW_RADIUS := 12
const EYE_BUBBLE_RADIUS := 16
const EYE_BUBBLE_TAIL_RADIUS := 5            # 气泡靠头像那个角
const EYE_CARD_PADDING := 10
const EYE_STROKE := 2.0                      # 图标的线宽
const EYE_GLYPH_RATIO := 0.42                # 小图标的半径占它所在方框的多少
const EYE_TILE_GLYPH := 11.0                 # 按钮上图标的半径
const EYE_TILE_MIN := Vector2(34.0, 40.0)    # 一个按钮最小多大
const EYE_PRESS_SECONDS := 0.08              # 按下去那一下多久
# 摆法
const EYE_STAGE_RATIO := 0.31                # 竖着：上面那张卡片占屏高的多少
const EYE_PREVIEW_ASPECT := 3.0 / 4.0        # 没画面时预览按多宽比多高留地方（竖着的相机，4:3）
const EYE_PREVIEW_MAX_RATIO := 0.5           # 竖着：预览最宽占屏宽的多少
const EYE_WIDE_PREVIEW_MIN_RATIO := 0.5      # 横着：左边预览那一列最窄、最宽占屏宽的多少
const EYE_WIDE_PREVIEW_MAX_RATIO := 0.6
const EYE_WIDE_STRIP := 46.0                 # 横着：预览底下那一条里的东西多高
const EYE_SWITCH_HEIGHT := 52.0              # 竖着：给不给画面那个开关多高（它占一整行）
const EYE_PAIR_HEIGHT := 44.0                # 竖着：开关下面那两行（麦克风、她的声音；返回、熄屏、换前后摄）多高（比开关矮：开关是主角）
const EYE_SWITCH_WIDE := 96.0                # 横着：给不给画面那个开关多宽（比旁边的按钮宽一倍）
const EYE_GEAR_WIDTH := 46.0                 # 横着：返回、麦克风、她的声音、熄屏、换前后摄多宽（横着打字时挪进输入条的画面开关也是）
const EYE_PLACEHOLDER := 20.0                # 没画面时预览中间那个图标多大（半径）
const EYE_FRAME_WIDTH := 3.0                 # 她在看时预览那一圈金边
const EYE_MINI_FLASH_EXTRA := 2              # 小预览送出时加厚的边框
const EYE_STAR := 11.0                       # 她在看时预览角上那颗星（半径）
const EYE_BADGE := 13.0                      # 没连上时预览角上那个标记（半径）
# 她说的话（src/eye/eye_messages.gd）和她的语音（src/eye/voice_out.gd）
const EYE_MESSAGES_MAX := 40                 # 列表里最多留几条，再多丢最早的（语音也跟着丢）
const EYE_MESSAGE_WIDTH_RATIO := 0.86        # 一条气泡最宽占它那一行的多少
const EYE_MESSAGE_GAP := 10
const EYE_AVATAR := 30.0                     # 每条前面她的头像
const EYE_AVATAR_TEXTURE := "res://assets/ui/icons/eye_avatar_96.png"
const EYE_BUBBLE_PAD := Vector2(12.0, 8.0)
const EYE_VOICE_ICON := 18.0                 # 语音那条开头的播放图标
const EYE_WAVE_BARS := 14                    # 语音的波形画几根
const EYE_WAVE_BAR := Vector2(3.0, 20.0)     # 一根多宽、最高多高
const EYE_WAVE_WIDTH := 120.0                # 波形最少多宽
const EYE_TAP_SLOP := 12.0                   # 手指按下到抬起挪了不到这么多才算点（不然是在滚）
const EYE_FOLLOW_SLOP := 24.0                # 列表离底不到这么多算"在底上"：来了新的跟着滚下去
const VOICE_TAIL_SECONDS := 0.4              # 她的语音放完后麦克风（桌面还有电脑声音）再多关这么久（喇叭的余音、系统的延迟）；桌面、手机共用
const BUBBLE_POP_VOLUME_DB := -8.0           # 无语音气泡弹出提示音的音量（dB）；桌面、手机共用
const BUBBLE_POP_COOLDOWN_MS := 180          # 连续弹出多条纯文字气泡时提示音的最短间隔（毫秒）
const EYE_PAW := 26.0                        # 她还没说话时中间那个肉垫多大（掌心的半宽）
# 手机（设计稿 docs/新框架/客户端设计稿.html）：他的话、输入条、她不在时那一条、她那头的标记、框一块
const EYE_COLOR_HIS := Color("#fff3d4")      # 他的话：米黄的纸（贴右）
const EYE_COLOR_HIS_LINE := Color("#d9b56e")
const EYE_COLOR_HIS_LIP := Color("#e8d3a3")
const EYE_COLOR_HEARD := Color("#fff8e6")    # 他对着麦克风说、判成对她说的那句：浅一点的米黄
const EYE_COLOR_FIELD := Color("#fbf6ea")    # 输入框的底
# 他那头的输入状态（11-22，只用图形）：麦克风按钮里跟着音量跳的几根小条、角上挂着的点（几段话在路上）、没送成闪一下的叉；
# 预览上送出一张闪一下的金边和小纸飞机、她看到了蹦一下的星、排着的一张挂一个白点
const EYE_LEVEL_BARS := 4                    # 几根小条（最近几小块的音量，新的在右）
const EYE_LEVEL_BAR := Vector2(3.0, 9.0)     # 一根多宽、最高多高
const EYE_LEVEL_GAP := 2.0
const EYE_LEVEL_SHOW := 0.12                 # 音量到多少才画（MicSense 给的 0～1；底噪不跳）
const EYE_LEVEL_LIFT := 5.0                  # 画小条时图标往上让多少
const EYE_MARK_DOT := 4.5                    # 角上那个点的半径
const EYE_MARK_DOTS_MAX := 3                 # 最多挂几个
const EYE_LOST_SECONDS := 1.2                # 没送成的叉留多久
const EYE_SENT_SECONDS := 0.8                # 送出一张：金边和纸飞机多久淡掉
const EYE_SEEN_SECONDS := 0.5                # 她看到了：星星蹦多久
const EYE_SEEN_POP := 0.7                    # 蹦起来时大出多少（倍数）
const EYE_HOLD_SECONDS := 0.3                # 输入框上按住多久算按住说话（更短的是点一下：打字）
const EYE_HOLD_CANCEL_DISTANCE := 56.0       # 按住说话时手指往上移出输入框这么远：松手不发
const EYE_HOLD_GLYPH := 8.0                  # 输入框右头那个小麦克风的半径
const EYE_HEARD_ICON := 14.0                 # 他对着麦克风说的那句左上角的小麦克风
const EYE_PENDING_DOT := 2.5                 # 还没送到身体的那句底下三个点（半径）
const EYE_FAIL_MARK := 9.0                   # 没送到的那句前面的叹号（半径）
const EYE_AWAY_ALPHA := 0.55                 # 她不在这台时之前的话淡到多少
const EYE_INPUT_HEIGHT := 40.0               # 输入条里输入框、按钮多高
const EYE_SEND_WIDTH := 46.0                 # 发送按钮多宽
const EYE_STRIP_HEIGHT := 44.0               # 没给画面、打字时上面那一条里的东西多高
const EYE_STRIP_BUTTON := 42.0               # 那一条里一个按钮多宽（返回、三个开关、熄屏加小预览要排得下 360 宽的屏）
const EYE_FLIP_MARK := 11.0                  # 预览右下角"点一下换前后摄"的小标记（半径）
const EYE_MINI_PREVIEW := Vector2(60.0, 42.0)  # 打字时的小预览
const EYE_EAR_BADGE := 12.0                  # 她在听时预览左下角那只小耳朵（半径）
const EYE_POINT_WIDTH := 3.0                 # 框出一块：框的线宽
const EYE_POINT_RADIUS := 4                  # 框选边框的圆角
const EYE_POINT_FILL := 0.16                 # 框里面铺的橙红有多浓
const EYE_POINT_FADE_SECONDS := 0.6          # 到点后淡掉用多久
const EYE_TEXT_AWAY := "她不在这儿"           # 她不在这台时对话上面那一条（后面跟着 · 在做什么；敲门的等多久、结果留多久和桌面共用 KNOCK_*）
const EYE_TEXT_DOING := "在%s"               # 活动的说法（"刷 B 站"）前面加"在"；本来就是"在…"开头的不加
const EYE_TEXT_ASLEEP := "在睡觉"
const EYE_TEXT_KNOCK_STAYED := "她%s，没过来"  # 中间是"在刷 B 站"
const EYE_TEXT_KNOCK_SAID := "她没过来，跟你说了话"
const EYE_TEXT_KNOCK_ASLEEP := "她在睡觉"
const EYE_TEXT_KNOCK_RESTING := "她在歇着，歇完会知道你敲过门"
const EYE_TEXT_KNOCK_SLOW := "她还没反应"
const EYE_TEXT_KNOCK_REJECTED := "门没敲出去"
# 设置那张纸（地址、令牌、设备名）
const EYE_BUTTON_HEIGHT := 52.0              # 输入框、保存按钮的高
const EYE_BUTTON_HEIGHT_TIGHT := 44.0        # 键盘出来时：输入框、保存按钮矮一点，间距减半，保存按钮才不被键盘挡住
const EYE_SHEET_RADIUS := 24                 # 那张纸顶上的圆角
const EYE_SHEET_PADDING := 20
const EYE_SHEET_SECONDS := 0.15              # 那张纸淡出来多久
const EYE_GRIP_SIZE := Vector2(40.0, 4.0)
const EYE_FIELD_RADIUS := 12
const EYE_FIELD_PADDING := 12
const EYE_BACK_REPEAT_MS := 300              # 按一下返回键，返回的通知来两次（11-14 真机上隔几到二十几毫秒）：离上一次处理完这么久以内的算同一下
# 摘要页（src/eye/home.gd，11-21）：上面是天，她屋里那一块落在沙丘上，沙丘往下整片是沙，牌子插在沙上、按钮贴在最底下。
# 这几样是能点的东西的大小（逻辑像素，不跟着屏宽缩）；画出来的那些的颜色和尺寸在下面"摘要页的沙丘、木牌、指针牌"
const EYE_HOME_TIMER_BAR := Vector2(44.0, 11.0)  # 到几点旁边那根走着的条
const EYE_HOME_GAUGE_HEIGHT := 26.0          # 一根指针那一行多高
const EYE_HOME_GAUGE_RAIL := 13.0            # 轨道多粗
const EYE_HOME_GAUGE_KNOB := 12.0            # 指针上那个肉垫圆钮（半径）
const EYE_HOME_GAUGE_NAME := 32.0            # 前面名字那一格多宽
const EYE_HOME_GAUGE_STAGE := 48.0           # 后面"舒服"那一格多宽
const EYE_HOME_GO_HEIGHT := 66.0             # 进面对面那颗按钮最高多高（平常照屏宽算，70 个单位）
const EYE_HOME_GO_MIN := 52.0                # 最矮多高（手指点得准）
const EYE_HOME_GO_RADIUS := 22
const EYE_HOME_GO_FACE := 42.0               # 按钮上她的头像
const EYE_HOME_GO_SIZE := 21                 # 按钮上的字
const EYE_HOME_GEAR := 44.0                  # 右上角的设置
# 摘要页的沙丘、木牌、指针牌（11-29 重画，和监视器网页首屏一个样子：颜色照 dfy/monitor.html 的 .sky 那几段，
# 尺寸照它窄屏那一套，单位是"屏宽的 460 分之一"，在 home.gd 里换成逻辑像素）。木牌、草、云是美术仓库
# tools/ui_vector/eye_home_svg.py 从网页导出的矢量图（assets/ui/eye_home/）。平涂加描边，不加渐变高光和投影
const EYE_HOME_ART := "res://assets/ui/eye_home/"
const EYE_HOME_FONT_BOLD := "res://assets/fonts/rounded_bold.woff"    # 资源圆体的常用字子集（美术仓库 tools/fonts/ 出），网页首屏是同一份
const EYE_HOME_FONT_HEAVY := "res://assets/fonts/rounded_heavy.woff"  # 她在干什么那行大字、按钮上的字
const EYE_HOME_WIDTH := 460.0                # 竖着：屏宽当成多少个单位
const EYE_HOME_TALL_MIN := 800.0             # 竖着：整页至少要这么多个单位高（屏太矮就把单位缩小）
const EYE_HOME_WIDE := Vector2(818.0, 460.0)  # 横着：整页当成多少个单位
# 天、沙丘的颜色，白天、夜里、联系不上各一套：天从上到下、她背后那团光、她脚下那团影、天上的爪印、亮点、
# 近处的沙丘从上到下、沙丘顶上那条亮边、远处的沙丘、沙上的风纹、云有多实
const EYE_HOME_SCENES := {
	"day": {"sky": [Color("#bcdafc"), Color("#d9eaff")], "glow": Color(1.0, 1.0, 1.0, 0.8), "pool": Color(0.886, 0.745, 0.494, 0.55),
		"paw": Color("#b3d2f8"), "star": Color("#ffffff"), "dune": [Color("#fef3d6"), Color("#f9e3b3")], "rim": Color("#fffbee"),
		"far": Color("#f4e7c9"), "ripple": Color("#edd49d"), "cloud": 0.92},
	"night": {"sky": [Color("#1b2350"), Color("#34488c")], "glow": Color(1.0, 0.729, 0.424, 0.5), "pool": Color(1.0, 0.745, 0.471, 0.34),
		"paw": Color("#3f4f98"), "star": Color("#fff6d6"), "dune": [Color("#6a7cb8"), Color("#52639f")], "rim": Color("#93a5dc"),
		"far": Color("#475893"), "ripple": Color("#495a96"), "cloud": 0.3},
	"dead": {"sky": [Color("#c3c6d3"), Color("#d6d8e1")], "glow": Color(1.0, 1.0, 1.0, 0.5), "pool": Color(0.588, 0.549, 0.51, 0.35),
		"paw": Color("#b1b4c4"), "star": Color("#f3f3f7"), "dune": [Color("#e3dad2"), Color("#d3c8be")], "rim": Color("#efe9e3"),
		"far": Color("#d6d0cc"), "ripple": Color("#c5b9ae"), "cloud": 0.8},
}
const EYE_HOME_COLOR_MOON := Color("#ffe9a6")
const EYE_HOME_COLOR_LINE := Color("#8a572b")       # 木牌、指针牌、按钮的描边
const EYE_HOME_COLOR_INK := Color("#5f3d21")        # 木牌上的字
const EYE_HOME_COLOR_INK_SOFT := Color("#7b5839")   # 小一号的字（"舒服"、"今天"）
const EYE_HOME_COLOR_NUMBER := Color("#4d2e14")     # 今天花的钱
const EYE_HOME_COLOR_BAD := Color("#b3402f")        # 联系不上时那几个字、到头了的那一档
const EYE_HOME_COLOR_PAPER := Color("#fffaee")      # 指针牌、到几点那一条的纸面
const EYE_HOME_COLOR_BOARD_LIP := Color("#e6ad72")  # 指针牌底下那道厚边
const EYE_HOME_COLOR_POST := Color("#e8a76a")       # 木桩
const EYE_HOME_COLOR_POST_GRAIN := Color(0.627, 0.392, 0.188, 0.2)
const EYE_HOME_COLOR_PILL_LINE := Color("#e6c995")  # 到几点那一条的边
const EYE_HOME_COLOR_BAR := Color("#fff5dc")        # 那根走着的条的底
const EYE_HOME_COLOR_BAR_LINE := Color("#dfb777")
const EYE_HOME_COLOR_RULE := Color("#ecd1a4")       # 木牌上字和做了多久之间那道线
const EYE_HOME_COLOR_DASH := Color("#e6cfa6")       # 指针和花的钱之间那道虚线
const EYE_HOME_COLOR_GOLD := Color("#fdc54a")       # 圆钮、走着的条、爪印、按钮
const EYE_HOME_COLOR_GOLD_DEEP := Color("#d9982b")
const EYE_HOME_COLOR_GO_LIP := Color("#cf8f30")     # 金色按钮底下那道厚边
const EYE_HOME_COLOR_KNOB_INK := Color("#7a4a1e")   # 圆钮上的肉垫
const EYE_HOME_COLOR_RAIL_LINE := Color("#c7945a")
const EYE_HOME_COLOR_ZONE_END := Color("#fbdf9f")   # 轨道两头的黄区（到头了）
const EYE_HOME_COLOR_ZONE_CALM := Color("#cbe2fe")  # 中间那段蓝的（舒服）
const EYE_HOME_COLOR_WARN := Color("#f79a3e")       # 快到头：圆钮变橙
const EYE_HOME_COLOR_WARN_DEEP := Color("#cf7420")
const EYE_HOME_COLOR_HOT := Color("#ef6a45")        # 到头了：圆钮变红
const EYE_HOME_COLOR_HOT_DEEP := Color("#c2452a")
const EYE_HOME_COLOR_STALE_KNOB := Color("#f3ead8")  # 联系不上：最后知道的那几根指针褪掉颜色
const EYE_HOME_COLOR_STALE_LINE := Color("#cdb894")
const EYE_HOME_COLOR_STALE_INK := Color("#a8927a")
const EYE_HOME_COLOR_OFF_FILL := Color("#fbf3df")   # 进不去的"面对面"
const EYE_HOME_COLOR_OFF_LIP := Color("#e2d2b0")
const EYE_HOME_COLOR_OFF_LINE := Color("#b9a585")
const EYE_HOME_STALE_GREY := 0.62            # 联系不上：房子褪掉几成颜色
const EYE_HOME_TAG_DOT := 28.0               # 更新那颗贴纸左头的小圆（11-28）
const EYE_HOME_TAG_SIZE := 14                # 那颗贴纸上的字
const EYE_COLOR_ZONE_END := Color("#fbdfa9")   # 轨道两头的黄区（到头了）
const EYE_COLOR_ZONE_NEAR := Color("#fdf0d2")  # 脑子那根：快到头的那一段
const EYE_COLOR_SAND_SHADE := Color("#efdcae") # 她脚下的影子、沙上卡片底下那道厚边
const EYE_COLOR_BAD_INK := Color("#b9451f")    # 联系不上时那几个字、红的那一条的线
const EYE_COLOR_BAD_FILL := Color("#ffe2d6")
const EYE_COLOR_BAD_LIP := Color("#f0b7a1")
const EYE_COLOR_WARN_INK := Color("#7a4e06")   # 黄的那一条
const EYE_COLOR_WARN_LINE := Color("#b98212")
const EYE_COLOR_WARN_FILL := Color("#fff0c9")
const EYE_COLOR_WARN_LIP := Color("#ecc98a")
const EYE_HOME_STALE_ALPHA := 0.5            # 联系不上时，最后知道的那几根指针压淡到多少
const EYE_HOME_TEXT_GO := "面对面"
const EYE_HOME_TEXT_TODAY := "今天"
const EYE_HOME_TEXT_DEAD := "没心跳"          # 身体没动静了
const EYE_HOME_TEXT_LOST := "连不上"          # 这台手机够不着服务器
const EYE_HOME_TEXT_DEAD_CHIP := "身体没动静了"
const EYE_HOME_TEXT_LOST_CHIP := "够不着服务器"
const EYE_HOME_TEXT_LAST := "最后一次 %s"
const EYE_HOME_TEXT_UNSENT := "消息没发出去"
const EYE_HOME_TEXT_SICK := "病了"
const EYE_HOME_TEXT_NEW := "还没有档案"
const EYE_HOME_TEXT_UPDATE_LOADING := "下新版"
const EYE_HOME_TEXT_UPDATE_READY := "装新版"
const EYE_HOME_TEXT_UPDATE_FAILED := "新版没下成"
const EYE_HOME_TEXT_UPDATE_PERCENT := "%d%%"
const VITALS_REFRESH_SECONDS := 60.0         # 摘要页多久问一次服务器（网页是 15 秒，手机上省着点）
const VITALS_TIMEOUT_SECONDS := 15.0
# 熄屏、小窗（11-14）
const EYE_REST_COLOR := Color.BLACK          # 盖住整个屏幕的那一层：纯黑（OLED 的黑像素不发光）
const EYE_REST_FPS := 10                     # 熄屏时主循环一秒最多转几圈（相机每 CAMERA_CHECK_SECONDS 才取一张，够了）
const EYE_REST_BACKLIGHT := 0.0              # 熄屏时这个窗口的背光（0～1；LCD 关不掉背光，压到最低）
const EYE_REST_PANEL_SECONDS := 2.0          # 熄屏后隔多久才断面板的电：等背光降到底（系统每调一次亮度都会把面板重新点亮）
const EARS_DIR := "res://ears"               # 耳朵的 Python 工程（client/ears，环境要先 uv sync；只录电脑里的声音，不在本机听写）
const EARS_INSTALLED_DIR := "ears"           # 装好的版本：exe 旁边的耳朵目录（scripts/release_client.py 的 EARS_DIR 拷进去）
# 检查更新（装好的版本才有）：启动后多久查一次，读 latest.json 和下安装包各等多久
const UPDATE_START_DELAY_SECONDS := 10.0
const UPDATE_CHECK_TIMEOUT_SECONDS := 20.0
const UPDATE_DOWNLOAD_TIMEOUT_SECONDS := 900.0
const BASE_DPI := 96.0
const SCREEN_CHECK_SECONDS := 2.0            # 多久看一次屏幕有没有拔掉、分辨率或任务栏变没变
const WINDOW_SIZE_STEP := 4.0                 # 窗口的逻辑尺寸取它的倍数：DPI 缩放是 0.25 的倍数，乘出来的物理尺寸是整数
const WINDOW_RESERVE_HEIGHT := 640.0           # 窗口从她脚底往上给聊天列预留多高：历史（HISTORY_MAX_HEIGHT）加输入框长到最高，够用
const WINDOW_SIZE_SLACK := 1.0                # 窗口比她那一列多留的边（逻辑像素）：左上角对齐物理像素时让出的那一点

# 形象过场（换姿势 / 场景时）：淡出 FADE → 进度条转 HOLD → 淡入 FADE
const TRANSITION_FADE_SECONDS := 0.2
const TRANSITION_HOLD_SECONDS := 0.4
const LOADER_SIZE := Vector2(110.0, 14.0)     # 进度条槽
const LOADER_LOOP_SECONDS := 0.6              # 进度条从空到满一轮
const LOADER_PAW_RADIUS := 7.0                # 骑在进度条头上的爪印（肉垫半径）
const LOADER_PAW_HOP := 6.0                   # 爪印一蹦多高

# 聊天列（她身旁，11-07；11-26 照设计稿 B 收窄、换圆体、深色描边带一道厚边，没有尾巴，靠她那一角收尖）
const BUBBLE_WIDTH := 240.0                  # 整列宽，输入条同宽
const BUBBLE_INSET := 28.0                   # 一条气泡最宽比整列窄这么多：左右贴边看得出谁说的
const COLUMN_GAP := 12.0                     # 列离她（或灯）多远
const BUBBLE_SPACING := 8
const CHAT_FONT := "res://assets/fonts/maoken_tangyuan.ttf"  # 猫啃网糖圆体（OFL，只有常规一档）
const CHAT_FONT_SIZE := 14
const CHAT_FONT_EMBOLDEN := 0.35             # 圆体只有常规一档，稍微加粗一点，和她的线条一样实
const CHAT_LINE := Color("#3b302b")          # 气泡、输入条的描边
const CHAT_BORDER := 2                       # 描边多粗
const CHAT_DEPTH := 2                        # 底下那道厚边比描边多出多少
const CHAT_RADIUS := 14
const CHAT_NEAR_RADIUS := 4                  # 靠她（你的话靠外）那个下角
const CHAT_PAD := Vector2(12.0, 7.0)         # 字离描边多远（左右、上；下面多加 1）
const CHAT_BAR_HEIGHT := 32.0
const CHAT_BAR_PAD_LEFT := 12.0
const CHAT_BAR_PAD_RIGHT := 6.0
const CHAT_SWITCH_SIZE := 22.0               # 输入条右端的开关
const CHAT_INPUT_PAD_Y := 3.0                # 输入框里字上下留多少（条高 CHAT_BAR_HEIGHT 由它、行高、描边凑成）
const CHAT_SWITCH_GLYPH := 15.0
const CHAT_DOT := 6.0                        # 你那条还在送出时句尾的小点
const CHAT_HEAD_GLYPH := 12.0                # 你对着麦克风说的那条句首的小麦克风
const BUBBLE_MAX_COUNT := 6
const BUBBLE_BASE_SECONDS := 12.0            # 停留时长 11-07 放宽一倍
const BUBBLE_SECONDS_PER_CHAR := 0.5
const BUBBLE_MAX_SECONDS := 60.0
const BUBBLE_TEXT_SLACK := 2.0               # 量出的文字宽度再留一点，免得刚好够时被挤成两行
const HISTORY_MAX_HEIGHT := 480.0            # 按 ↑ 展开的历史最多多高，再多就滚
const BUBBLE_FADE_SECONDS := 0.4
const TYPING_DOT_SECONDS := 0.4
const TYPING_DOT_MAX := 3

# 底栏
const BAR_SPACING := 6
const INPUT_MAX_LINES := 5                   # 输入框跟着字长高，最多这么多行，再多就在框里滚（11-08）
const INPUT_CARET_WIDTH := 2                 # 光标宽（默认 1 像素，看不清在不在打字）
const INPUT_TYPE := &"ChatInput"             # 输入框的主题变体（TextEdit），设置窗里的名单框不跟着变

# 设置窗
const SETTINGS_SIZE := Vector2i(420, 820)
const SETTINGS_BLOCKLIST_HEIGHT := 120.0

# 字号与形状
const FONT_SIZE := 15
const FONT_SIZE_SMALL := 13
const CORNER_RADIUS := 12
const PADDING := 10
const BORDER_WIDTH := 1

# 颜色
const COLOR_TEXT := Color("#3b302b")
const COLOR_TEXT_MUTED := Color("#8c7f78")
const COLOR_BUBBLE_BG := Color("#fffaf3")
const COLOR_BUBBLE_BORDER := Color("#e8d6c4")
const COLOR_NOTE_BG := Color("#fff4c9")        # 纸条：她不在这台时留的话，便签的淡黄
const COLOR_MINE_BG := Color("#dff0ff")        # 你的话（11-26 浅蓝）
const COLOR_CHAT_BG := Color("#fffdf8")        # 她的话、输入条
const COLOR_CHAT_HINT := Color("#9a8c83")      # 输入条里的提示、关着的开关、送出中的小点
const COLOR_CHAT_ICON := Color("#6b5d55")
# 气泡底色，顺序同 BubbleStack.Kind：她、纸条、你（描边都是 CHAT_LINE）
const BUBBLE_COLORS := [COLOR_CHAT_BG, COLOR_NOTE_BG, COLOR_MINE_BG]
# 呼吸灯，顺序同 PresenceLight.Look：亮、不在（自动熄）、手动熄、隐私、断开
const LIGHT_COLORS := [Color("#ff8a2a"), Color("#8c93a0"), Color("#c7c2bd"), Color("#7b5cd6"), Color("#e2524a")]  # 门灯的五种颜色：他在、自动熄、手动熄、隐私、断开（AwayHouse.Look 的顺序）
const COLOR_STATUS_BG := Color("#fffaf3e6")
const COLOR_INPUT_BG := Color("#fffaf3")
const COLOR_INPUT_BORDER := Color("#e8d6c4")
const COLOR_INPUT_FOCUS := Color("#f08a3c")
const COLOR_INPUT_CARET := COLOR_INPUT_FOCUS   # 11-08：默认的光标近白色，浅底上看不见
const COLOR_INPUT_SELECTION := Color("#f6c35a80")
const COLOR_LOADER_TRACK := Color("#fffaf3")
const COLOR_LOADER_BORDER := Color("#e8d6c4")
const COLOR_LOADER_FILL := Color("#f6c35a")    # 狐狸毛的金黄
const COLOR_LOADER_PAW := Color("#f08a3c")
const COLOR_LOADER_PAW_PAD := Color("#ffb7c9")  # 肉垫的粉

# 文案
const TEXT_MENU_PRESENCE := "我在"
const TEXT_MENU_PRESENCE_MANUAL := "我在（手动熄了）"
const TEXT_MENU_PRIVACY := "隐私模式"
const TEXT_MENU_MONITOR := "打开监视器"
const TEXT_MENU_TALK := "说话"
const TEXT_MENU_SETTINGS := "设置"
const TEXT_MENU_UPDATE := "检查更新"
const TEXT_MENU_UPDATING := "正在更新…"
const TEXT_UPDATE_TITLE := "检查更新"
const TEXT_UPDATE_LATEST := "已经是最新版（%s）"
const TEXT_UPDATE_FAILED := "检查更新没成：%s"
const TEXT_MENU_QUIT := "退出"
const TEXT_STATUS_AWAY := "她不在这儿"
const TEXT_KNOCK_WAITING := "敲了门…"
const TEXT_EARS_INSTALLING := "第一次听电脑里的声音，在装耳朵…"
const TEXT_KNOCK_STAYED := "%s，没过来"         # 前面是"她在刷 B 站"这样的说法
const TEXT_KNOCK_SAID := "她没过来，跟你说了话"
const TEXT_KNOCK_RESTING := "她在歇着，歇完会知道你敲过门"
const TEXT_KNOCK_SLOW := "她还没反应"
const TEXT_KNOCK_REJECTED := "门没敲出去"
const TEXT_STATUS_REPLACED := "设备名和别的桌宠重复，已断开（改设备名后重连）"
const TEXT_STATUS_ASLEEP := "她在睡觉"
const TEXT_STATUS_DOING := "她在%s"
const TEXT_NOT_SENT := "没送到"
const VIA_TAGS := {"note": "纸条", "discord": "Discord", "qq": "QQ"}  # 历史里标来源（当面的不标）
const TEXT_INPUT_PRIVACY := "隐私模式开着，不能说话"
const TEXT_TYPING := "正在说"
const TEXT_INPUT_HINT := "说点什么…"
const TEXT_INPUT_NEED_PRESENCE := "先点亮「我在」才能说话"


static func bubble_seconds(text: String) -> float:
	return minf(BUBBLE_BASE_SECONDS + text.length() * BUBBLE_SECONDS_PER_CHAR, BUBBLE_MAX_SECONDS)


static func panel(bg: Color, border: Color) -> StyleBoxFlat:
	var sb := StyleBoxFlat.new()
	sb.bg_color = bg
	sb.border_color = border
	sb.set_border_width_all(BORDER_WIDTH)
	sb.set_corner_radius_all(CORNER_RADIUS)
	sb.set_content_margin_all(PADDING)
	return sb


## 聊天列的一块（气泡、输入条）：深色描边，底下一道厚边；near 是收尖的那个下角（"left" / "right"，空的四角都圆）
static func chat_panel(bg: Color, near := "", line := CHAT_LINE) -> StyleBoxFlat:
	var sb := StyleBoxFlat.new()
	sb.bg_color = bg
	sb.border_color = line
	sb.set_border_width_all(CHAT_BORDER)
	sb.border_width_bottom = CHAT_BORDER + CHAT_DEPTH
	sb.set_corner_radius_all(CHAT_RADIUS)
	if near == "left":
		sb.corner_radius_bottom_left = CHAT_NEAR_RADIUS
	elif near == "right":
		sb.corner_radius_bottom_right = CHAT_NEAR_RADIUS
	sb.content_margin_left = CHAT_BORDER + CHAT_PAD.x
	sb.content_margin_right = CHAT_BORDER + CHAT_PAD.x
	sb.content_margin_top = CHAT_BORDER + CHAT_PAD.y
	sb.content_margin_bottom = CHAT_BORDER + CHAT_DEPTH + CHAT_PAD.y + 1.0
	sb.anti_aliasing = true
	return sb


## 聊天列（气泡、输入条）自己的字：圆体，稍加粗。挂在那两个节点上，别的照主题走
static func chat_theme() -> Theme:
	var font := FontVariation.new()
	font.base_font = load(CHAT_FONT) as Font
	font.variation_embolden = CHAT_FONT_EMBOLDEN
	var t := Theme.new()
	t.default_font = font
	t.default_font_size = CHAT_FONT_SIZE
	return t


## 独立窗口（设置窗）的满铺底板：不要圆角，内边距放大
static func window_panel() -> StyleBoxFlat:
	var sb := panel(COLOR_BUBBLE_BG, COLOR_BUBBLE_BG)
	sb.set_corner_radius_all(0)
	sb.set_content_margin_all(PADDING * 2)
	return sb


static func build_theme() -> Theme:
	var t := Theme.new()
	t.default_font_size = FONT_SIZE
	t.set_color("font_color", "Label", COLOR_TEXT)
	t.set_stylebox("panel", "PanelContainer", panel(COLOR_BUBBLE_BG, COLOR_BUBBLE_BORDER))
	t.set_stylebox("normal", "LineEdit", panel(COLOR_INPUT_BG, COLOR_INPUT_BORDER))
	t.set_stylebox("focus", "LineEdit", panel(Color.TRANSPARENT, COLOR_INPUT_FOCUS))
	t.set_stylebox("read_only", "LineEdit", panel(COLOR_INPUT_BG, COLOR_INPUT_BORDER))
	t.set_color("font_color", "LineEdit", COLOR_TEXT)
	t.set_color("font_placeholder_color", "LineEdit", COLOR_TEXT_MUTED)
	t.set_color("font_uneditable_color", "LineEdit", COLOR_TEXT_MUTED)
	t.set_color("caret_color", "LineEdit", COLOR_INPUT_CARET)
	t.set_color("selection_color", "LineEdit", COLOR_INPUT_SELECTION)
	t.set_constant("caret_width", "LineEdit", INPUT_CARET_WIDTH)
	t.set_type_variation(INPUT_TYPE, "TextEdit")  # 聊天输入框：样子同 LineEdit，能换行
	t.set_stylebox("normal", INPUT_TYPE, panel(COLOR_INPUT_BG, COLOR_INPUT_BORDER))
	t.set_stylebox("focus", INPUT_TYPE, panel(Color.TRANSPARENT, COLOR_INPUT_FOCUS))
	t.set_stylebox("read_only", INPUT_TYPE, panel(COLOR_INPUT_BG, COLOR_INPUT_BORDER))
	t.set_color("font_color", INPUT_TYPE, COLOR_TEXT)
	t.set_color("font_placeholder_color", INPUT_TYPE, COLOR_TEXT_MUTED)
	t.set_color("font_readonly_color", INPUT_TYPE, COLOR_TEXT_MUTED)
	t.set_color("caret_color", INPUT_TYPE, COLOR_INPUT_CARET)
	t.set_color("selection_color", INPUT_TYPE, COLOR_INPUT_SELECTION)
	t.set_constant("caret_width", INPUT_TYPE, INPUT_CARET_WIDTH)
	for state in ["font_color", "font_hover_color", "font_pressed_color", "font_hover_pressed_color", "font_focus_color"]:
		t.set_color(state, "CheckButton", COLOR_TEXT)
	return t


# 电脑的声音（src/senses/ears.gd）：名单里的程序在出声，助手每 2 秒报一次；报的那一刻往前这么久都算它在出声，
# 切出来的一段和这段时间挨着就整段不要
const EARS_TAINT_SLACK_SECONDS := 2.5


# 桌面（设计稿 docs/新框架/客户端设计稿.html）：三条线他那头的三个开关（收在输入条右端，金色是开着）、
# 她那头开着什么（头上两个小圆：眼睛在看、耳朵在听，旁边的小格子跟着他的麦克风音量跳）、她脚边说话用什么的小圆章、
# 她出声说的那条气泡（正在放描橙红）、框出一块（盖住那块屏的透明窗口上的橙红框）
const DESK_INK := Color("#4a2f1d")
const DESK_GOLD := Color("#fdc85a")
const DESK_GOLD_DEEP := Color("#d99a2b")
const DESK_HOT := Color("#f0683c")
const DESK_OFF_BG := Color("#f1ece6")         # 关着的开关、没开的标记
const DESK_OFF_INK := Color("#b8afa6")
const DESK_GLYPH_SIZE := 15.0                 # 开关、标记里的小图标多大
const DESK_SWITCH_GAP := 5
const DESK_MARK_SIZE := 22.0                  # 她头上的小圆多大
const DESK_MARK_GAP := 5.0
const DESK_MARK_PAD := Vector2(7.0, 4.0)      # 那条小牌子四边留多少
const DESK_MARK_BARS := 5                     # 耳朵旁的音量小格子几格
const DESK_MARK_BAR := Vector2(3.0, 14.0)     # 一格多宽、最高多高
const DESK_MARK_SLOTS := 3                    # 小格子右边留几个位子：正在录的红点、送出去在等的圈（位子一直留着，牌子不忽宽忽窄）
const DESK_MARK_SLOT := 9.0                   # 一个位子多大（红点、圈的直径）
const DESK_MARK_LOST_SECONDS := 1.2           # 没成的那一段的叉留多久
const DESK_BADGE_SIZE := 26.0                 # 她脚边说话用什么的小圆章
const DESK_BADGE_GAP := 6.0                   # 小圆章离她多远
const DESK_BADGE_FOOT := 0.22                 # 她的脚离脚底中点多远（占她有像素那块宽的几成）：小圆章贴在这外面
const DESK_WAVE_BARS := 14                    # 她出声说的那条气泡上的波形几根
const DESK_WAVE_SIZE := Vector2(3.0, 16.0)    # 一根多宽、最高多高
const DESK_POINT_WIDTH := 4.0                 # 框的线宽（96 DPI 下的像素，按那块屏的 DPI 放大）
const DESK_POINT_GLOW := 6.0                  # 框外面一圈淡光多宽
const DESK_POINT_FILL_ALPHA := 0.12           # 框里铺的那层多透明
const DESK_POINT_FADE_SECONDS := 0.5          # 停够了以后淡掉要多久
const DESK_AWAY_ALPHA := 0.5                  # 她在这台、"我在"熄着（他不在跟前）时她淡到多少
const TEXT_MENU_GIVE_SCREEN := "给她看屏幕"
const TEXT_MENU_GIVE_SOUND := "开麦克风"
const TEXT_MENU_GIVE_VOICE := "放她的声音"
