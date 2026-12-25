extends SceneTree
## 把手机端的界面按几种情形各画一张，存成 PNG 对着设计稿看样子（11-14；11-21 按 docs/新框架/手机端入口设计稿.html 换了情形：
## 第一层摘要页几种、第二层面对面几种）。不开相机、不连身体、不问服务器：画面是假的色块，键盘是假的（EyeView.fake_keyboard），
## 她的状态是照监视器那份数据的样子编的，她那一块的图直接读仓库里的 dfy/monitor_pet/。要开窗口，不能 --headless。
## 跑法（在 client/ 里）：Godot_v4.7.2-stable_win64_console.exe --path . --resolution 720x1280 --script tests/eye_shots.gd -- <输出目录>

const TALL := Vector2i(720, 1280)
const WIDE := Vector2i(1280, 720)
const KEYBOARD_TALL := 250  # 假键盘占多高（逻辑像素；竖着的屏是 360×640）
const KEYBOARD_WIDE := 170  # 横着时（640×360）。真的多高上真机量

var view: EyeView
var home: EyeHome
var host: Control
var out := ""


func _initialize() -> void:
	var args := OS.get_cmdline_user_args()
	if args.is_empty():
		printerr("eye_shots: 要给输出目录")
		quit(2)
		return
	out = args[0].path_join("")
	root.size = TALL
	root.content_scale_factor = 2.0
	host = Control.new()
	host.set_anchors_preset(Control.PRESET_FULL_RECT)
	host.theme = UiStyle.build_theme()
	host.theme.default_font_size = UiStyle.EYE_FONT_SIZE
	root.add_child(host)
	_run()


## 换一个新的界面（上一种情形的消息、标记不留）
func _fresh(window: Vector2i) -> void:
	await _clear()
	root.size = window
	view = EyeView.new()
	host.add_child(view)
	await process_frame


func _clear() -> void:
	if view != null:
		view.queue_free()
	if home != null:
		home.queue_free()
	view = null
	home = null
	await process_frame


## 摘要页：vitals 是监视器那份数据的样子；lost 是这一次没问到（照上一份画成连不上）；night 是手机的钟到了夜里
func _home(window: Vector2i, vitals: Dictionary, lost := false, night := false) -> void:
	await _clear()
	root.size = window
	home = EyeHome.new()
	host.add_child(home)
	await process_frame
	var digest := Vitals.digest(vitals)
	if lost:
		digest = Vitals.unreachable(digest)
	home.show_summary(digest, _pet(Vitals.picture_name(digest["scene"], night and not digest["stale"])), night)


func _pet(name: String) -> Texture2D:
	var path := ProjectSettings.globalize_path("res://").path_join("../dfy/monitor_pet/%s.webp" % name)
	return ImageTexture.create_from_image(Image.load_from_file(path)) if FileAccess.file_exists(path) else null


## 监视器那份数据里摘要页用到的几样
func _vitals(label: String, scene: String, feel: Array, stages: Array, spend: float, more := {}) -> Dictionary:
	var d := {"archive": true, "alive": {"ok": true, "last": "13:29", "ago": "不到一分钟"},
		"activity": {"label": label, "for": "二十来分钟", "until": null, "scene": scene},
		"feel": {"vigor": feel[0], "energy": feel[1], "margin": feel[2], "stages": stages, "sick": null},
		"spend": {"today": spend}, "faults": {"send_failed": null}, "today": {"errors": []}, "session": {"state": "awake"}}
	d.merge(more, true)
	return d


func _frame(w: int, h: int) -> Texture2D:
	var img := Image.create(w, h, false, Image.FORMAT_RGB8)
	for y in h:
		for x in w:
			img.set_pixel(x, y, Color(0.25 + 0.5 * x / w, 0.45, 0.3 + 0.5 * y / h))
	return ImageTexture.create_from_image(img)


func _shot(name: String) -> void:
	await create_timer(0.3).timeout
	for i in 4:
		await process_frame
	RenderingServer.force_draw()  # 工程开着低耗电模式：画面不变就不重画，这里逼它画一次
	root.get_texture().get_image().save_png(out + name + ".png")
	print("saved ", name)


## 她在、开着通话。他那头：giving 给着画面、mic 开着麦克风、speaker 放着她的声音
func _here(seeing := true, hearing := true, picture: Texture2D = null, giving := true, mic := true,
		speaker := true) -> void:
	var shown: Texture2D = (picture if picture != null else _frame(180, 240)) if giving else null
	view.show_state(EyeView.Status.READY if giving else EyeView.Status.OFF, "", giving, mic, speaker, shown)
	view.show_her(true, seeing and giving, hearing and mic, "")


## 手指按在输入框上 / 抬起来（直接喂给盖在输入框上的那一层）
func _press_field(down: bool) -> void:
	var press := InputEventMouseButton.new()
	press.button_index = MOUSE_BUTTON_LEFT
	press.pressed = down
	press.position = Vector2(40.0, 10.0)
	view._pad._gui_input(press)
	await process_frame


func _his(id: String, text: String, sent := EyeMessages.Sent.ACKED, heard := false) -> void:
	view.messages.add_his(id, text, heard)
	if sent == EyeMessages.Sent.ACKED:
		view.messages.his_acked(id)
	elif sent == EyeMessages.Sent.FAILED:
		view.messages.his_failed(id)


func _run() -> void:
	await process_frame
	# ---- 第一层：摘要 ----
	# a. 平常：她歇着，到几点、走到哪了
	await _home(TALL, _vitals("歇着", "rest", [28.1, 59.1, 60.0], ["有点累", "舒服", "清醒"], 1.224,
		{"activity": {"label": "歇着", "for": "十来分钟", "until": "13:35", "scene": "rest"},
		"session": {"state": "resting", "until": "13:35", "next": "13:35", "progress": 0.68, "late": false}}))
	await _shot("a_home")
	# a2. 查到新版、在下：齿轮左边一颗贴纸，金色涨到几成；下好了整颗金；没下成是黄的
	home.show_update(EyeHome.Update.LOADING, 0.37)
	await _shot("a2_home_update_loading")
	home.show_update(EyeHome.Update.LOADING, 0.02)
	await _shot("a2b_home_update_start")
	home.show_update(EyeHome.Update.READY)
	await _shot("a3_home_update_ready")
	home.show_update(EyeHome.Update.FAILED)
	await _shot("a4_home_update_failed")
	# b. 她白天睡着：天还是白天的
	await _home(TALL, _vitals("睡觉", "asleep", [46.0, 36.0, 96.0], ["舒服", "有点困", "清醒"], 5.31,
		{"session": {"state": "asleep", "until": "06:00", "next": "11-22 06:00", "progress": 0.3, "late": false}}))
	await _shot("b_home_asleep")
	# b2. 夜里她睡着：夜里的天
	await _home(TALL, _vitals("睡觉", "asleep", [46.0, 36.0, 96.0], ["舒服", "有点困", "清醒"], 5.31,
		{"session": {"state": "asleep", "until": "06:00", "next": "11-22 06:00", "progress": 0.3, "late": false}}), false, true)
	await _shot("b2_home_night_asleep")
	# b2u. 夜里在下新版
	home.show_update(EyeHome.Update.LOADING, 0.81)
	await _shot("b2u_home_night_update")
	# b3. 夜里她醒着：天照样是夜里的
	await _home(TALL, _vitals("刷 B 站", "desk", [64.0, 71.0, 17.0], ["歇够了", "有点多", "很乱"], 2.87), false, true)
	await _shot("b3_home_night_awake")
	# c. 今天出过错：多一条黄的；脑子那根走到头了
	await _home(TALL, _vitals("刷 B 站", "desk", [64.0, 71.0, 17.0], ["歇够了", "有点多", "很乱"], 2.87,
		{"today": {"errors": [{"at": 658, "where": "core", "fact": "想事情的时候脑子卡了一下"}]}}))
	await _shot("c_home_error")
	# d. 消息没发出去：红的一条；名字长的活动小一号
	await _home(TALL, _vitals("托 Claude 办事", "desk", [55.0, 50.0, 70.0], ["舒服", "舒服", "清醒"], 0.4,
		{"faults": {"send_failed": "12:40"}}))
	await _shot("d_home_unsent")
	# e. 身体没心跳
	await _home(TALL, _vitals("歇着", "rest", [28.1, 59.1, 60.0], ["有点累", "舒服", "清醒"], 1.224,
		{"alive": {"ok": false, "last": "13:02", "ago": "27分钟"}}))
	await _shot("e_home_dead")
	# f. 这台手机够不着服务器：照最后知道的画
	await _home(TALL, _vitals("歇着", "rest", [28.1, 59.1, 60.0], ["有点累", "舒服", "清醒"], 1.224), true)
	await _shot("f_home_lost")
	# g. 横着
	await _home(WIDE, _vitals("逛网页", "desk", [52.0, 44.0, 33.0], ["舒服", "舒服", "有点乱"], 3.02,
		{"today": {"errors": [{"at": 658, "where": "core", "fact": "想事情的时候脑子卡了一下"}]}}))
	home.show_update(EyeHome.Update.LOADING, 0.6)
	await _shot("g_home_wide")
	# 长屏（9:20 上下）：她那一块放大、整组往上提，顶上不空着
	await _home(Vector2i(720, 1592), _vitals("歇着", "rest", [52.0, 61.0, 66.0], ["舒服", "有点多", "清醒"], 0.9,
		{"today": {"errors": [{"at": 725, "fact": "想事情的时候脑子卡了一下"}]}}))
	await _shot("i_home_long")
	# h. 刚打开、还没问到
	await _clear()
	root.size = TALL
	home = EyeHome.new()
	host.add_child(home)
	home.show_summary(Vitals.blank(), null, false)
	await _shot("h_home_blank")

	# ---- 第二层：面对面 ----
	# 1. 刚进来：只有字，三样都关着，上面收成一条
	await _fresh(TALL)
	_here(false, false, null, false, false, false)
	view.messages.add_text("在做什么菜？闻起来好香的样子")
	_his("s1", "咖喱，快好了")
	view.messages.add_text("给我留一口")
	await _shot("1_text_only")
	# 2. 开了声音、没开画面：还是一条，右边多出熄屏；她的语音正在放
	await _fresh(TALL)
	_here(false, true, null, false, true, true)
	_his("s1", "咖喱，快好了")
	_his("s2", "你要不要也来一口", EyeMessages.Sent.ACKED, true)
	view.messages.add_voice(0, "いいなぁ、食べたい！", 2.4)
	view.messages.set_playing(0)
	await _shot("2_sound")
	# 2b. 按住输入框说话（这台有系统的听写）：平时右头一个淡的小麦克风；按着时边听边出字；手指往上移开是不发
	view.set_can_hold(true)
	await _shot("2a_can_hold")
	await _press_field(true)
	await create_timer(UiStyle.EYE_HOLD_SECONDS + 0.1).timeout
	view.show_heard("那给你留")
	await _shot("2b_holding")
	var up := InputEventMouseMotion.new()
	up.position = Vector2(40.0, -UiStyle.EYE_HOLD_CANCEL_DISTANCE - 10.0)
	view._pad._gui_input(up)
	view.show_heard("那给你留一口")
	await _shot("2c_hold_away")
	await _press_field(false)
	view.close_hold("", true)
	# 2d. 收成一条时：同样的状态画在麦克风按钮上
	for v in [0.3, 0.9, 0.6, 0.35]:
		view.show_level(v)
	view.show_pending(2)
	view.show_recording(true)
	await _shot("2d_marks_strip")
	view.show_recording(false)
	# 3. 开了画面：展开成卡片；她在看、在听
	await _fresh(TALL)
	_here()
	view.messages.add_text("在做什么菜？闻起来好香的样子")
	_his("s1", "咖喱，快好了")
	view.messages.add_voice(0, "いいなぁ、食べたい！", 2.4)
	await _shot("3_camera")
	# 3b. 他那头的输入状态（只用图形）：麦克风按钮里的小条跟着音量跳、角上挂着两段在路上的话；预览上刚送出一张、还有一张排着
	for v in [0.3, 0.9, 0.6, 0.35]:
		view.show_level(v)
	view.show_pending(2)
	view.show_sent()
	await create_timer(UiStyle.EYE_SENT_SECONDS * 0.2).timeout
	await _shot("3b_marks_sending")
	await create_timer(UiStyle.EYE_SENT_SECONDS).timeout
	view.show_waiting(true)
	view.show_pending(1)
	view.show_lost()
	view.show_seen()
	await _shot("3c_marks_seen_lost")
	# 4. 打字时：卡片收成一条，多一个小预览；还在送的一句、没送到的一句；他这头关着她的声音的那句标小喇叭
	await _fresh(TALL)
	_here(true, true, null, true, true, false)
	view.messages.add_text("在做什么菜？闻起来好香的样子")
	_his("s1", "咖喱，快好了")
	_his("s2", "今天放了苹果", EyeMessages.Sent.PENDING)
	_his("s3", "你猜猜看", EyeMessages.Sent.FAILED)
	view.messages.add_text("苹果？甜的吗", true)
	view._field.text = "要甜一点"
	view.fake_keyboard = 20  # 真机上键盘是一点点升起来的：先冒个头，再到全高（让位要跟到全高）
	await process_frame
	view.fake_keyboard = KEYBOARD_TALL
	await _shot("4_typing")
	# 5. 只有字时打字
	await _fresh(TALL)
	_here(false, false, null, false, false, false)
	view.messages.add_text("在做什么菜？闻起来好香的样子")
	_his("s1", "咖喱，快好了")
	view._field.text = "要甜一点"
	view.fake_keyboard = KEYBOARD_TALL
	await _shot("5_text_typing")
	# 6. 他在、她不在：上面一条她在做什么、敲门；之前的话淡下去
	await _fresh(TALL)
	view.show_state(EyeView.Status.OFF, "", false, false, false, null)
	view.show_her(false, false, false, UiStyle.EYE_TEXT_AWAY + " · 在刷 B 站")
	view.messages.add_text("晚点聊")
	_his("s1", "好")
	await _shot("6_away")
	view.show_knock(UiStyle.TEXT_KNOCK_WAITING, 30.0)
	await _shot("6_knocked")
	# 7. 框出一块：画在预览的画面上
	await _fresh(TALL)
	_here(true, false)
	view.messages.add_text("这个是什么？")
	view.show_point([55, 20, 90, 55], 6.0)
	await _shot("7_point")
	# 8. 横着：给着画面 / 只有字 / 打字
	await _fresh(WIDE)
	_here(true, true, _frame(320, 240))
	view.messages.add_text("在做什么菜？")
	_his("s1", "咖喱")
	await _shot("8_wide_camera")
	await _fresh(WIDE)
	_here(false, false, null, false, false, false)
	view.messages.add_text("在做什么菜？")
	_his("s1", "咖喱")
	await _shot("8_wide_text")
	await _fresh(WIDE)
	_here(true, true, _frame(320, 240))
	view.messages.add_text("在做什么菜？闻起来好香的样子")
	_his("s1", "咖喱，今天放了苹果", EyeMessages.Sent.PENDING)
	view._field.text = "要甜一点"
	view.fake_keyboard = KEYBOARD_WIDE
	await _shot("8_wide_typing")
	# 9. 缩成小窗：只剩预览（她在看 / 在听）
	await _fresh(Vector2i(300, 400))
	view.set_compact(true)
	_here()
	await _shot("9_mini")
	quit(0)
