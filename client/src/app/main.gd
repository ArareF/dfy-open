extends Control
## 桌宠主场景：一个只包住她和身旁聊天列的透明小窗口，跟着她走（11-13 起；原来是铺满屏幕的覆盖层）。
## 读设置、选形象包，把 net / avatar / ui / senses 接起来；
## 各节点的坐标仍是"在这块屏可用区域里的位置"（逻辑像素），_layout 最后把窗口挪到它们的外接框上。
## 窗口里只有形象（或房子、状态牌）和她身旁的聊天列接收鼠标，角上的空白点击穿透到下面的窗口。
## 聊天列（气泡 + 输入框）放在她朝屏幕中间那一侧，她靠哪边就翻到另一边（11-07）。
## 形象位置上画什么：被同名设备顶掉 → 状态牌；她在这台（here on）→ 形象和气泡（"我在"熄着时她淡下去：他不在跟前）；
## 她不在时画小房子，立牌显示状态，单击房子可以看屋里。
## 第 2 版（11-19，设计稿 docs/新框架/客户端设计稿.html）：
## - 他那头三个开关（给不给屏幕、开不开麦克风、放不放她的声音）在输入条左边，右键菜单也有一份，变了就报 give。
## - 她的话只从气泡出（共用的嘴 Mouth 一条条放，放完回 spoken；他插话时没放的回 dropped，断线、开隐私模式时没放的
##   不放也不回；桌面的出口是 DeskOutlet）。开着隐私模式时路上来的她的话不出（BodyLink 拦着）。
##   她头上挂她那头开着什么（HerMarks），
##   脚边一个小圆章说她现在出声说还是打字（VoiceBadge）。
## - 面对面、她开着看或听时身体发 call：画面那一路通着就按节奏截她那块屏（ScreenSampler），声音那一路通着、"我在"亮着
##   就开麦克风、录电脑里的声音（耳朵），都交给 Picker 挑着送；她框出一块（point）按她看到的那张换算到屏上，
##   画在另一层透明窗口上（PointOverlay）。隐私模式开着时只认关通话。
## 装好的版本（11-08）启动后检查一次更新，右键菜单里也能查；有新版就装上并退出，安装包装完重开。

const FALLBACK_PACK := "placeholder"

enum MenuItem { PRESENCE, PRIVACY, GIVE_SCREEN, GIVE_SOUND, GIVE_VOICE, TALK, MONITOR, SETTINGS, UPDATE, QUIT }

var _settings: Settings
var _link := BodyLink.new()
var _avatar := Avatar.new()
var _bubbles := BubbleStack.new()
var _bar := ControlBar.new()
var _tag := StatusTag.new()
var _house := AwayHouse.new()     # 她不在这台时画在她位置上的小房子
var _room := RoomView.new()       # 单击房子：看屋里的她
var _sign := HouseSign.new()      # 房子旁边的立牌
var _vitals := Vitals.new()       # 立牌上到几点、指针、花的钱：隔一阵向监视器要一次
var _vitals_view := Vitals.blank()
var _looking := false             # 屋里那一层开着
var _hover_ms := -1               # 鼠标从什么时候起停在立牌上；-1 是没停
var _knock_ms := -1               # 敲了门、还在等结果：从什么时候起；-1 是没在等
var _knock_text := ""             # 敲门的结果，临时盖在立牌那行字上
var _knock_text_until_ms := -1
var _sense := ScreenSense.new()
var _presence := PresenceSense.new()
var _sampler := ScreenSampler.new()
var _picker := Picker.new()
var _mic := MicSense.new()
var _ears := Ears.new()
var _mouth := Mouth.new()
var _outlet := DeskOutlet.new()  # 嘴在桌面上的出口：气泡、形象、放声音
var _marks := HerMarks.new()
var _badge := VoiceBadge.new()
var _overlay := PointOverlay.new()
var _hotkey := Hotkey.new()
var _updater := Updater.new()
var _probe := Probe.new()         # 每分钟往日志写一行吃了多少
var _dev: DevReload              # 从工程目录跑时才有：改了代码、素材、设置自动重启
var _update_manual := false       # 这次检查更新是不是他在菜单里点的：是才弹结果
var _menu := PopupMenu.new()
var _settings_window: SettingsWindow
var _hotkey_spec := ""
var _ui_scale := 1.0
var _screen := -1                 # 她现在在哪块屏（一次只在一块上，拖过去就换）
var _screen_rect := Rect2i()      # 那块屏当时的可用区域：屏幕拔掉、分辨率或任务栏变了时据此重算
var _area_size := Vector2.ZERO    # 那块屏可用区域的逻辑尺寸
var _screen_timer := Timer.new()
var _pressing := false
var _dragging := false
var _press_zone := ""
var _press_ms := 0
var _petting := false
var _press_pos := Vector2.ZERO
var _press_anchor := Vector2.ZERO
var _layout_queued := false
var _online := false
var _here := false
var _replaced := false
var _has_state := false   # 这次连接里身体发过 state 没有（她不在这台时，要身体广播 state 才会有）
var _awake := true
var _activity := ""
var _scene := ""        # 她不在这台时屋里画哪种样子（身体随 state 给的）
var _calling := false  # 通话开着，她那头在看或在听
var _see := false      # 她那头在看
var _hear := false     # 她那头在听


func _ready() -> void:
	get_tree().auto_accept_quit = false
	theme = UiStyle.build_theme()
	_settings = Settings.load_or_create()
	_use_screen(_saved_screen())
	var pack := CharacterPack.load_pack(_settings.character)
	if pack == null and _settings.character != FALLBACK_PACK:
		pack = CharacterPack.load_pack(FALLBACK_PACK)
	if pack == null:
		push_error("[app] 没有可用的形象包，退出")
		get_tree().quit(1)
		return

	_sampler.sense = _sense  # 截屏开关、"我在"、不截名单都看 ScreenSense 的
	_picker.link = _link
	_outlet.mouth = _mouth
	_outlet.bubbles = _bubbles
	_outlet.avatar = _avatar
	_mouth.outlet = _outlet
	_mic.ears = _ears  # 桌面的麦克风从耳朵子进程来（消过回声）
	for node in [_link, _sense, _presence, _sampler, _picker, _mic, _ears, _mouth, _outlet, _hotkey, _updater, _vitals, _avatar, _house, _room, _sign,
			_marks, _badge, _tag, _bubbles, _bar, _menu, _screen_timer, _overlay, _probe]:
		add_child(node)
	_probe.describe = _probe_view
	_avatar.setup(pack, UiStyle.AVATAR_HEIGHT)
	_settings_window = SettingsWindow.new(_settings)
	add_child(_settings_window)
	_menu.add_check_item(UiStyle.TEXT_MENU_PRESENCE, MenuItem.PRESENCE)
	_menu.add_check_item(UiStyle.TEXT_MENU_PRIVACY, MenuItem.PRIVACY)
	_menu.add_separator()
	_menu.add_check_item(UiStyle.TEXT_MENU_GIVE_SCREEN, MenuItem.GIVE_SCREEN)
	_menu.add_check_item(UiStyle.TEXT_MENU_GIVE_SOUND, MenuItem.GIVE_SOUND)
	_menu.add_check_item(UiStyle.TEXT_MENU_GIVE_VOICE, MenuItem.GIVE_VOICE)
	_menu.add_separator()
	_menu.add_item(UiStyle.TEXT_MENU_TALK, MenuItem.TALK)
	_menu.add_item(UiStyle.TEXT_MENU_MONITOR, MenuItem.MONITOR)
	_menu.add_item(UiStyle.TEXT_MENU_SETTINGS, MenuItem.SETTINGS)
	if Updater.installed():
		_menu.add_item(UiStyle.TEXT_MENU_UPDATE, MenuItem.UPDATE)
	_menu.add_separator()
	_menu.add_item(UiStyle.TEXT_MENU_QUIT, MenuItem.QUIT)
	_menu.about_to_popup.connect(_sync_menu)

	_link.link_up.connect(_on_link_up)
	_link.link_down.connect(_on_link_down)
	_link.here_received.connect(_on_here)
	_link.ack_received.connect(_bubbles.acked)
	_link.say_dropped.connect(_bubbles.dropped)
	_link.history_received.connect(_on_history)
	_link.knock_result_received.connect(_on_knock_result)
	_link.knock_rejected.connect(_on_knock_rejected)
	_link.state_received.connect(_on_state)
	_link.replaced.connect(_on_replaced)
	_link.typing_received.connect(_bubbles.set_typing)
	_link.bubble_received.connect(_mouth.add)
	_link.hush_received.connect(_mouth.hush)
	_link.pose_received.connect(_avatar.on_pose)
	_link.point_received.connect(_on_point)
	_link.call_received.connect(_on_call)
	_link.look_received.connect(_picker.look)
	_link.saw_received.connect(_picker.saw)
	_mouth.spoken.connect(_link.send_spoken)
	_mouth.dropped.connect(_link.send_dropped)
	_picker.saying.connect(_presence.touch)  # 他对着她说话：人在跟前，先亮"我在"再发 say（别让 say 因为没亮被拒）
	_picker.heard_him.connect(func(id: String, text: String): _bubbles.add_mine(text, id, true))
	_sampler.sampled.connect(func(img: Image): _picker.frame(img, {"rect": _sampler.last_rect}))  # 她框一块时按截的那块屏换算
	_sampler.refused.connect(_picker.refused)
	_mic.cut.connect(func(pcm: PackedByteArray, more: bool): _picker.sound(pcm, true, more))
	_mic.level_changed.connect(_marks.set_level)
	_mic.recording_changed.connect(_marks.set_recording)  # 他这句话走到哪了：在录、送出去在等、没成
	_picker.sound_pending.connect(_marks.set_pending)
	_picker.sound_lost.connect(_marks.blink_lost)
	_mic.alive_changed.connect(func(_alive: bool) -> void: _sync_give())  # 麦克风死了 / 活了：报给身体的跟着变
	_ears.cut.connect(func(pcm: PackedByteArray): _picker.sound(pcm, false))  # 电脑里放出来的：只写成字攒着
	_ears.installing_changed.connect(_refresh_view)  # 装好了就起、牌子收起
	_presence.sounding.connect(_on_sounding)
	_presence.changed.connect(_on_presence)
	_bar.say_submitted.connect(_on_say)
	_bar.give_toggled.connect(_on_give_toggled)
	_bar.history_requested.connect(_link.request_history)
	_bar.history_closed.connect(_bubbles.hide_history)
	_bubbles.minimum_size_changed.connect(_queue_layout)
	_bar.minimum_size_changed.connect(_queue_layout)
	_tag.minimum_size_changed.connect(_queue_layout)
	_marks.minimum_size_changed.connect(_queue_layout)
	_sign.minimum_size_changed.connect(_queue_layout)
	_vitals.received.connect(_on_vitals)
	_vitals.lost.connect(func(_reason: String) -> void: _on_vitals(Vitals.unreachable(_vitals_view)))
	_vitals.configure(_settings.url)
	_avatar.scene_changed.connect(_refit_avatar, CONNECT_DEFERRED)
	_hotkey.pressed.connect(_on_hotkey)
	_menu.id_pressed.connect(_on_menu)
	_settings_window.saved.connect(_apply_settings)
	_updater.finished.connect(_on_update_finished)
	_updater.installing.connect(_quit)
	_screen_timer.timeout.connect(_check_screen)
	_screen_timer.start(UiStyle.SCREEN_CHECK_SECONDS)

	_link.set_hello_actions(pack.hello_actions())
	_avatar.set_online(false)
	_bar.set_privacy(_settings.privacy)
	_link.set_privacy(_settings.privacy)  # 先于 configure：连上时据此决定发 privacy on 还是 presence
	_on_presence(_presence.is_on())       # 同上：开着软件就算在，连上时发的第一条就是亮
	_presence.start()
	_apply_settings()
	_refresh_view()
	var start := _settings.anchor
	if start == Settings.NO_ANCHOR:
		start = _area() - UiStyle.SCREEN_MARGIN - Vector2(_avatar.display_rect().size.x / 2.0, 0.0)
	_avatar.position = _clamp_anchor(start)
	_queue_layout()
	if Updater.installed():
		get_tree().create_timer(UiStyle.UPDATE_START_DELAY_SECONDS).timeout.connect(_check_update.bind(false))
	if DevReload.enabled():
		_dev = DevReload.new()
		add_child(_dev)
		_dev.restart_requested.connect(_dev_restart)
		_dev.start(_settings)


func _notification(what: int) -> void:
	if what == NOTIFICATION_WM_CLOSE_REQUEST:
		_quit()
	elif what == NOTIFICATION_WM_WINDOW_FOCUS_OUT and is_node_ready():
		_cancel_press()


func _unhandled_input(event: InputEvent) -> void:
	if event is InputEventMouseButton:
		var on_avatar := _hit(_local_mouse())  # 事件坐标是窗口里的，这里要的是屏上的
		if event.button_index == MOUSE_BUTTON_LEFT and event.double_click and _away() and on_avatar:
			_pressing = false
			_knock()
		elif event.button_index == MOUSE_BUTTON_LEFT:
			if event.pressed and on_avatar:
				_pressing = true
				_dragging = false
				_press_pos = _local_mouse()
				_press_anchor = _avatar.position
				_press_zone = _avatar.touch_zone(_press_pos) if _avatar.visible else ""
				_press_ms = Time.get_ticks_msec()
				_petting = false
			elif not event.pressed and _pressing:
				_pressing = false
				if _dragging:
					_drop()
					_save_place()
				elif _press_zone != "":
					if not _petting and _avatar.touch_zone(_local_mouse()) == _press_zone:
						_avatar.touch(_press_pos, false)
				elif _avatar.visible:  # 单击身体或道具呼出输入框
					_toggle_input()
				elif _away():  # 单击房子：看屋里；再单击收回去（双击是敲门）
					_looking = not _looking
					_refresh_view()
		elif event.button_index == MOUSE_BUTTON_RIGHT and event.pressed and on_avatar:
			_menu.popup(Rect2i(DisplayServer.mouse_get_position(), Vector2i.ZERO))


func _cancel_press() -> void:
	_pressing = false
	_petting = false
	_press_zone = ""
	_avatar.cancel_touch()
	if _avatar.held():
		_drop()


## 头顶横揉或按住进入抚摸；一旦开始，这次按下就不再变成拖动。
func _pet(mouse: Vector2) -> bool:
	var diff := mouse - _press_pos
	if not _petting:
		if diff.length() > UiStyle.DRAG_THRESHOLD:
			_petting = absf(diff.x) >= absf(diff.y)
		else:
			_petting = Time.get_ticks_msec() - _press_ms >= UiStyle.PET_HOLD_MS
	if _petting and _avatar.touch_zone(mouse) == "head":
		_avatar.touch(mouse, true)
	return _petting


## 按着她拖：每帧按全局鼠标位置算，不等鼠标移动事件。
## 窗口跟着鼠标走，鼠标在窗口里的位置可能一直不变，事件不一定来
func _drag() -> void:
	if not _dragging and _press_zone == "head" and _pet(_local_mouse()):
		return
	if not _dragging and _local_mouse().distance_to(_press_pos) > UiStyle.DRAG_THRESHOLD:
		_dragging = true
	if not _dragging:
		return
	_follow_mouse_screen()
	var anchor: Vector2
	if _avatar.visible and _avatar.can_hold():  # 她在这台：从背上拎起来，拎着的那一点跟着鼠标，不贴边
		_avatar.set_held(true)
		anchor = _local_mouse() - _avatar.grip()
	else:
		anchor = _clamp_anchor(_press_anchor + _local_mouse() - _press_pos)
	if anchor != _avatar.position:
		_avatar.position = anchor
		_layout()


## 松手：被拎着的她放下，贴到离鼠标最近的那条边上，落在拎着时身子所在的地方，从边后面探出来。
## 鼠标拎的是后颈，身子挂在鼠标下面，所以按身子的中心放，不按鼠标
func _drop() -> void:
	if not _avatar.held():
		return
	var mouse := _local_mouse()
	var body := _avatar.content_rect().get_center()
	var area := _area()
	if _avatar.can_peek():
		var far := {"left": mouse.x, "right": area.x - mouse.x, "top": mouse.y, "bottom": area.y - mouse.y}
		var edge: String = CharacterPack.EDGES[0]
		for e: String in CharacterPack.EDGES:
			if far[e] < far[edge]:
				edge = e
		_avatar.set_edge(edge)  # 先定好贴哪条边再放下：放下那一下直接换成那条边的画面，不走过场
		_avatar.set_held(false)
		var rect := _avatar.edge_rect(edge)
		_avatar.position = DeskLayout.along_edge(edge, rect, body - rect.get_center(), area)
		_avatar.play_enter(UiStyle.ENTER_SECONDS)
	else:
		_avatar.set_held(false)
		_avatar.position = _clamp_anchor(_avatar.position)
	_layout()


## 她待在这块屏的可用区域里（不进任务栏），界面按这块屏的 DPI 缩放；窗口本身由 _layout 摆
func _use_screen(screen: int) -> void:
	_screen = screen
	_screen_rect = DisplayServer.screen_get_usable_rect(screen)
	_ui_scale = DisplayServer.screen_get_dpi(screen) / UiStyle.BASE_DPI
	_area_size = Vector2(Vector2i(Vector2(_screen_rect.size) / _ui_scale))
	_sense.screen = screen
	_sampler.screen = screen


## 上次在的那块屏（按屏幕左上角认），找不到就用主屏
func _saved_screen() -> int:
	for i in DisplayServer.get_screen_count():
		if DisplayServer.screen_get_position(i) == _settings.screen_origin:
			return i
	return DisplayServer.get_primary_screen()


func _screen_at(point: Vector2i) -> int:
	for i in DisplayServer.get_screen_count():
		if Rect2i(DisplayServer.screen_get_position(i), DisplayServer.screen_get_size(i)).has_point(point):
			return i
	return -1


## 拖动中鼠标到了另一块屏：窗口换过去，拖动的偏移按逻辑像素保持
func _follow_mouse_screen() -> void:
	var target := _screen_at(DisplayServer.mouse_get_position())
	if target == -1 or target == _screen:
		return
	var offset := _press_anchor - _press_pos
	_use_screen(target)
	_press_pos = _local_mouse()
	_press_anchor = _press_pos + offset


## 屏幕拔掉、分辨率或任务栏变了：重算；这块屏没了就回主屏
func _check_screen() -> void:
	if _pressing:
		return
	var screen := _screen
	if screen >= DisplayServer.get_screen_count():
		screen = DisplayServer.get_primary_screen()
	elif DisplayServer.screen_get_usable_rect(screen) == _screen_rect:
		return
	_use_screen(screen)
	_avatar.position = _clamp_anchor(_avatar.position)
	_queue_layout()


func _save_place() -> void:
	_settings.screen_origin = DisplayServer.screen_get_position(_screen)
	_settings.anchor = _avatar.position
	_settings.save()


## 鼠标在这块屏可用区域里的逻辑坐标（按全局位置算，鼠标常在窗口外）
func _local_mouse() -> Vector2:
	return Vector2(DisplayServer.mouse_get_position() - _screen_rect.position) / _ui_scale


## 这块屏可用区域的逻辑尺寸
func _area() -> Vector2:
	return _area_size


func _apply_settings() -> void:
	_replaced = false  # configure 会清掉"被顶掉"，按新设置重新连
	_apply_sizes()
	_sense.blocklist = _settings.blocklist
	_sync_give()  # 先于 configure：连上时报的 give 就是现在的
	_link.configure(_settings.url, _settings.token, _settings.device)
	_refresh_sign()
	if _settings.hotkey != _hotkey_spec:
		_hotkey_spec = _settings.hotkey
		_hotkey.start(_hotkey_spec)


## 设置里的两条滑条：形象大小（她、房子、屋里一起放大缩小，房子和屋里画成和她靠墙站着一样高）、聊天列大小
func _apply_sizes() -> void:
	var figure := _settings.figure_scale
	_avatar.set_display_height(UiStyle.AVATAR_HEIGHT * figure)  # 她换了大小会自己重新贴边（_refit_avatar）
	_house.scale = Vector2.ONE * UiStyle.HOUSE_HEIGHT * figure / UiStyle.HOUSE_SIZE.y
	_room.scale = Vector2.ONE * UiStyle.HOUSE_HEIGHT * figure / UiStyle.ROOM_SIZE.y
	_bubbles.scale = Vector2.ONE * _settings.column_scale
	_bar.scale = _bubbles.scale
	_queue_layout()


func _on_link_up() -> void:
	_online = true
	_here = false  # 身体收下 hello 后马上发当前的 here
	_has_state = false
	_avatar.set_online(true)
	_refresh_view()


## 断了：通话自己停（宽限内连回来、通话还开着身体会补发），没放的话不放了（身体那边算成不确定）
func _on_link_down() -> void:
	_online = false
	_here = false
	_has_state = false
	_avatar.set_online(false)
	_bubbles.set_typing(false)
	_mouth.clear()
	_on_call(false, false, false)


func _on_state(awake: bool, activity: String, voice: bool, scene: String) -> void:
	_has_state = true
	_awake = awake
	_activity = activity
	_scene = scene
	_badge.voice = voice
	_refresh_view()


func _on_replaced() -> void:
	_replaced = true
	_refresh_view()


func _on_here(on: bool) -> void:
	if on and not _here:
		_avatar.play_enter(UiStyle.ENTER_SECONDS)  # 她来了：跳出来那一下
	_here = on
	if not on:
		_bubbles.set_typing(false)
	_refresh_view()


func _on_privacy(on: bool) -> void:
	_settings.privacy = on
	_settings.save()
	_link.set_privacy(on)
	if on:
		_mouth.clear()
		_bubbles.clear()
		_on_call(false, false, false)  # 这台对她来说不存在了：通话当场停
	_refresh_view()


func _refresh_view() -> void:
	var was_here := _avatar.visible
	_avatar.visible = false
	_house.visible = false
	_room.visible = false
	_tag.visible = false
	_sync_capture()
	if _replaced:
		_tag.show_text(UiStyle.TEXT_STATUS_REPLACED)
	elif _online and _here and not _settings.privacy:
		_avatar.visible = true
		if not _avatar.held():
			_avatar.position = _clamp_anchor(_avatar.position)  # 探头的包：贴到最近的那条边上
		_avatar.modulate.a = 1.0 if _presence.is_on() else UiStyle.DESK_AWAY_ALPHA  # 他不在跟前：她淡下去
		if _ears.installing():
			_tag.show_text(UiStyle.TEXT_EARS_INSTALLING)
	else:
		# 屋里要连着、没开隐私才看得到（断开、隐私时不知道她在干什么）
		_looking = _looking and _online and not _settings.privacy
		_room.visible = _looking
		_house.visible = not _looking
		_house.set_look(_house_look())
		_sync_daylight()
	if was_here != _avatar.visible:
		_cancel_press()
	_looking = _looking and _room.visible  # 她过来了：屋里那一层收掉
	_marks.visible = _avatar.visible and _calling  # 她在看、在听才挂（通话关着她那头什么都没开）
	_badge.visible = _avatar.visible and _has_state
	_sign.visible = _away() and _online and not _settings.privacy
	_vitals.set_active(_sign.visible)
	_refresh_sign()
	_queue_layout()


## 她不在这台：她的位置上画的是房子（或屋里那一层）
func _away() -> bool:
	return _house.visible or _room.visible


## 房子和屋里画白天还是夜里：照这台的钟。两边都是变了才换图，所以房子在的时候每帧问一次，过了那个钟点自己换
func _sync_daylight() -> void:
	var night := Daylight.night()
	_house.set_night(night)
	_room.show_scene(_scene, night)


func _house_look() -> AwayHouse.Look:
	if _settings.privacy:
		return AwayHouse.Look.PRIVACY
	if not _online:
		return AwayHouse.Look.OFFLINE
	if _presence.is_on():
		return AwayHouse.Look.ON
	return AwayHouse.Look.MANUAL if _presence.manual_off else AwayHouse.Look.AWAY


## 监视器那一份到了（或者这一次没要到）：立牌的第二行、展开的那一截照它画
func _on_vitals(view: Dictionary) -> void:
	_vitals_view = view
	_sign.show_vitals(view)


## 立牌上那行字（敲门的结果临时盖在上面），鼠标停够久、正在显示敲门的结果时展开
func _refresh_sign() -> void:
	var now := Time.get_ticks_msec()
	if _knock_ms != -1 and now - _knock_ms >= int(UiStyle.KNOCK_TIMEOUT_SECONDS * 1000):
		_knock_ms = -1
		_show_knock(UiStyle.TEXT_KNOCK_SLOW)
	var knocking := _knock_ms != -1 or now < _knock_text_until_ms
	_sign.set_text(_knock_text if knocking else _sign_text())
	_sign.set_open(_sign.visible and _hover_ms != -1 and now - _hover_ms >= int(UiStyle.PEEK_HOVER_SECONDS * 1000))


func _process(_delta: float) -> void:
	if _pressing:
		if Input.is_mouse_button_pressed(MOUSE_BUTTON_LEFT):
			_drag()
		else:  # 在输入框等会截获事件的控件上松开
			_cancel_press()
	if _away():
		_sync_daylight()
	# 悬停按全局鼠标位置判：鼠标离开穿透区域后窗口收不到移动事件
	var mouse := _local_mouse()
	_avatar.set_mouse(mouse)  # 探头时鼠标靠近，她朝它歪过去
	var over := _sign.visible and _sign.get_rect().has_point(mouse)
	if over and _hover_ms == -1:
		_hover_ms = Time.get_ticks_msec()
	elif not over:
		_hover_ms = -1
	_refresh_sign()
	# 鼠标停在聊天列上、输入框开着：气泡不走表
	_bubbles.set_hold(_bar.input_visible() or DeskLayout.shown(_bubbles).has_point(mouse))


## 立牌上写什么：她在干什么的那个说法；睡着写睡觉；还没收到 state 写外出
func _sign_text() -> String:
	if not _has_state:
		return UiStyle.TEXT_SIGN_OUT
	if not _awake and _activity in ["", UiStyle.TEXT_SIGN_ASLEEP]:
		return UiStyle.TEXT_SIGN_ASLEEP
	return _activity if _activity != "" else UiStyle.TEXT_SIGN_OUT


## 敲门的结果里怎么说她在干什么：没收到 state 只说不在；睡着说在睡觉；有活动说在做什么
func _away_text() -> String:
	if not _has_state:
		return UiStyle.TEXT_STATUS_AWAY
	if not _awake and _activity in ["", "睡觉"]:
		return UiStyle.TEXT_STATUS_ASLEEP
	if _activity != "":
		return UiStyle.TEXT_STATUS_DOING % _activity
	return UiStyle.TEXT_STATUS_AWAY


## 形象位置上实际接收鼠标的那块：画形象时是形象外框，她不在时是房子（或屋里那一层），否则是状态牌
func _body_rect() -> Rect2:
	if _avatar.visible and _avatar.held():  # 被拎着：四周多留一圈，晃起来不被窗口边切掉
		return _avatar.content_rect().grow(UiStyle.HELD_MARGIN)
	if _avatar.visible:  # 探头的画面只占画布的一角：只算她有像素的地方（多留一圈给她伸、歪），别挡着底下的窗口
		return _avatar.content_rect().grow(UiStyle.PEEK_MARGIN) if _avatar.can_peek() else _avatar.display_rect()
	if _room.visible:
		return DeskLayout.shown(_room)
	if _house.visible:
		return DeskLayout.shown(_house)
	return Rect2(_tag.position, _tag.size)


## 点到形象（含场景道具）、房子，或不画形象时的状态牌
func _hit(point: Vector2) -> bool:
	if _body_rect().has_point(point):
		return true
	if _avatar.visible:
		for r in _avatar.prop_rects():
			if r.has_point(point):
				return true
	return false


func _on_presence(on: bool) -> void:
	_sense.presence = on
	_bar.set_manual_off(_presence.manual_off)
	_link.send_presence(on)
	_refresh_view()


func _on_say(text: String) -> void:
	_presence.touch()  # 先亮、再发 say，别让 say 因为没亮被拒
	_bubbles.add_mine(text, _link.send_say(text, _picker.say_parts()))  # 通话开着就带上当下的画面和攒着的


## 双击房子：敲门（11-07）。他来了，先亮再敲（身体不收没亮信号的；手动熄着的也打开，敲门就是说他在这儿）；
## 来不来她定，结果按她这一轮想完回来
func _knock() -> void:
	if not _online or _settings.privacy:
		return
	if _presence.manual_off:
		_presence.set_manual(true)
	else:
		_presence.touch()
	_link.send_knock()
	_house.knock()
	_knock_ms = Time.get_ticks_msec()
	_knock_text = UiStyle.TEXT_KNOCK_WAITING


func _on_knock_result(result: String) -> void:
	_knock_ms = -1
	match result:
		Protocol.KNOCK_STAYED:
			_show_knock(UiStyle.TEXT_KNOCK_STAYED % _away_text() if _has_state else UiStyle.TEXT_KNOCK_SLOW)
		Protocol.KNOCK_ASLEEP:
			_show_knock(UiStyle.TEXT_STATUS_ASLEEP)
		Protocol.KNOCK_RESTING:
			_show_knock(UiStyle.TEXT_KNOCK_RESTING)
		Protocol.KNOCK_SAID:  # 没过来，用聊天软件跟他说了
			_show_knock(UiStyle.TEXT_KNOCK_SAID)
		_:  # 来了：随后有 here on，形象出来
			_knock_text_until_ms = -1


## 身体没收这次敲门：别接着等结果
func _on_knock_rejected(_reason: String) -> void:
	_knock_ms = -1
	_show_knock(UiStyle.TEXT_KNOCK_REJECTED)


func _show_knock(text: String) -> void:
	_knock_text = text
	_knock_text_until_ms = Time.get_ticks_msec() + int(UiStyle.KNOCK_RESULT_SECONDS * 1000)


## 身体开 / 关通话（call）：see / hear 是她那头在不在看、在不在听。挑什么、送什么由 Picker 定，这里只开关源头。
## 隐私模式开着时这台对她不存在，只认关
func _on_call(on: bool, see: bool, hear: bool, min_gap := Protocol.CALL_MIN_GAP, max_gap := Protocol.CALL_MAX_GAP) -> void:
	if on and _settings.privacy:
		return
	_calling = on and (see or hear)
	_see = on and see
	_hear = on and hear
	_picker.set_call(on, see, hear, min_gap, max_gap)
	_refresh_view()


## 他那头的三个开关报给身体、交给 Picker，开关的样子、她的嘴跟着。不截名单也交给 Picker（画面从哪来）：
## 改了名单，之前按旧名单截的都不算数
func _sync_give() -> void:
	var image := Protocol.GIVE_SCREEN if _settings.screen_enabled else ""
	_sense.enabled = _settings.screen_enabled
	# 报给身体的"开着麦克风"要麦克风真有数据进来；开不开麦克风仍按他的开关（不然死了就再也看不出它好了）。
	# 电脑里的声音跟着同一个开关走、再看设置，单独报：没有麦克风的电脑也照实说她能听电脑里放的（11-26）
	_link.send_give(image, _settings.sound_enabled and _mic.alive, _settings.voice_enabled,
		_settings.sound_enabled and _settings.audio_enabled)
	_picker.set_gives(image, _settings.sound_enabled, "\n".join(_settings.blocklist))
	_bar.set_gives(_settings.screen_enabled, _settings.sound_enabled, _settings.voice_enabled)
	_mouth.play_voice = _settings.voice_enabled
	_sync_capture()


## 他拨了一个开关（输入条左边、右键菜单）：记进本机设置，马上报
func _on_give_toggled(which: String) -> void:
	match which:
		"screen":
			_settings.screen_enabled = not _settings.screen_enabled
		"sound":
			_settings.sound_enabled = not _settings.sound_enabled
		"voice":
			_settings.voice_enabled = not _settings.voice_enabled
	_settings.save()
	_sync_give()


## 源头开不开：两头都开着的那一路才取（还要连着、她在这台、没开隐私）。声音还要"我在"亮着：他不在跟前就不录，熄了当场停
## （截屏那边 ScreenSense 自己看"我在"，熄着照实回没拍成）。她出声时两样都照收（11-28）：电脑里的声音，耳朵录的时候
## 排除了这个客户端，她的声音录不进来；麦克风里漏进来的她的声音，耳朵拿音箱放的声音当参照消掉了。
## 耳朵子进程跟着声音那一路起停（麦克风也从它来）；电脑里的声音再看设置里"也让她听电脑里的声音"。
## 画面这一路通不通也告诉形象：她贴着左右边时，通着探头看，不通靠着墙
func _sync_capture() -> void:
	var live := _online and _here and not _settings.privacy
	var seeing := live and _picker.wants_frames()
	_sampler.set_active(seeing)
	_avatar.set_doing(seeing, _scene)  # 没在看他屏幕时，贴着左右边的她靠着墙
	var sound := live and _picker.wants_sound() and _presence.is_on()
	if sound:
		_ears.start(_ears_dir())  # 环境没装时先装，装好了（installing_changed）再来一次
	_mic.set_listening(sound)
	_ears.set_listening(sound and _settings.audio_enabled)
	if not sound:
		_ears.stop()
	_marks.set_marks(_see, _hear, sound)


func _ears_dir() -> String:
	if Updater.installed():
		return OS.get_executable_path().get_base_dir().path_join(UiStyle.EARS_INSTALLED_DIR)
	return ProjectSettings.globalize_path(UiStyle.EARS_DIR)


## 名单里的程序在出声：耳朵和这一刻挨着的那一段不要
func _on_sounding(names: PackedStringArray) -> void:
	if not _ears.running():
		return
	for name in names:
		if ScreenSense.listed(_settings.blocklist, name):
			_ears.taint()
			return


## 她框出一块（point）：按她看到的那张截的是哪块屏换算（之后换了屏也对得上），画在另一层透明窗口上，停 seconds 秒淡掉
func _on_point(box: Array, seconds: float) -> void:
	var screen: Rect2i = _picker.shown_meta().get("rect", Rect2i())
	var rect := ScreenSampler.box_on_screen(box, screen)
	if not rect.has_area():
		return
	var at := _screen_at(screen.get_center())
	var dpi := DisplayServer.screen_get_dpi(at) / UiStyle.BASE_DPI if at != -1 else _ui_scale
	_overlay.show_box(screen, rect, seconds, dpi)


func _on_history(lines: Array) -> void:
	if _bar.input_visible():  # 回来前输入框收起了就不展开
		_bubbles.show_history(lines)


func _on_hotkey() -> void:
	DisplayServer.window_move_to_foreground()
	_bar.show_input()


func _toggle_input() -> void:
	if _bar.input_visible():
		_bar.hide_input()
	else:
		_bar.show_input()


## 菜单打开前对上现在的状态
func _sync_menu() -> void:
	var at := _menu.get_item_index(MenuItem.PRESENCE)
	_menu.set_item_checked(at, _presence.is_on())
	_menu.set_item_text(at, UiStyle.TEXT_MENU_PRESENCE_MANUAL if _presence.manual_off else UiStyle.TEXT_MENU_PRESENCE)
	_menu.set_item_disabled(at, _settings.privacy)  # 隐私模式下不发 presence，开关暂时不起作用
	_menu.set_item_checked(_menu.get_item_index(MenuItem.PRIVACY), _settings.privacy)
	_menu.set_item_checked(_menu.get_item_index(MenuItem.GIVE_SCREEN), _settings.screen_enabled)
	_menu.set_item_checked(_menu.get_item_index(MenuItem.GIVE_SOUND), _settings.sound_enabled)
	_menu.set_item_checked(_menu.get_item_index(MenuItem.GIVE_VOICE), _settings.voice_enabled)
	var update := _menu.get_item_index(MenuItem.UPDATE)
	if update >= 0:
		_menu.set_item_text(update, UiStyle.TEXT_MENU_UPDATING if _updater.busy() else UiStyle.TEXT_MENU_UPDATE)
		_menu.set_item_disabled(update, _updater.busy())


func _on_menu(id: int) -> void:
	match id:
		MenuItem.PRESENCE:
			_presence.set_manual(not _presence.is_on())
		MenuItem.PRIVACY:
			_bar.set_privacy(not _settings.privacy)
			_on_privacy(not _settings.privacy)
		MenuItem.GIVE_SCREEN:
			_on_give_toggled("screen")
		MenuItem.GIVE_SOUND:
			_on_give_toggled("sound")
		MenuItem.GIVE_VOICE:
			_on_give_toggled("voice")
		MenuItem.TALK:
			_bar.show_input()
		MenuItem.MONITOR:
			OS.shell_open(Protocol.site(_settings.url))
		MenuItem.SETTINGS:
			_settings_window.open()
		MenuItem.UPDATE:
			_check_update(true)
		MenuItem.QUIT:
			_quit()


func _check_update(manual: bool) -> void:
	if _updater.busy():
		return
	_update_manual = manual
	_updater.check(_settings.url)


func _on_update_finished(result: String, detail: String) -> void:
	if not _update_manual:
		return
	var text := UiStyle.TEXT_UPDATE_LATEST if result == Updater.RESULT_LATEST else UiStyle.TEXT_UPDATE_FAILED
	OS.alert(text % detail, UiStyle.TEXT_UPDATE_TITLE)


func _quit() -> void:
	_link.shutdown()
	_hotkey.stop()
	get_tree().quit()


func _dev_restart() -> void:
	_link.shutdown(false)
	_hotkey.stop()  # 先放掉快捷键，新进程才注册得上
	_dev.relaunch()
	get_tree().quit()


## 形象脚底中点限制在屏幕内，头顶给形象留出位置（聊天列在身旁，翻边放得下）。
## 她在这台、包里有探头的画面时：贴到最近的那条屏幕边上，顺着边还能挪（11-24）
func _clamp_anchor(anchor: Vector2) -> Vector2:
	var area := _area()
	if _avatar.visible and _avatar.can_peek():
		var edge := DeskLayout.nearest_edge(_avatar, anchor, area)
		_avatar.set_edge(edge)
		return DeskLayout.along_edge(edge, _avatar.edge_rect(edge), anchor, area)
	var avatar := _avatar.display_rect().size
	return Vector2(clampf(anchor.x, avatar.x / 2.0, area.x - avatar.x / 2.0),
		clampf(anchor.y, avatar.y, area.y - UiStyle.SCREEN_MARGIN.y))


## 她换了画面（探头换成靠墙、换了道具……），有像素的范围跟着变：贴边的照新画面重新贴好、不出屏，再重新布局
func _refit_avatar() -> void:
	if _pressing and not _dragging and _press_zone != "":
		_cancel_press()
	if _avatar.visible and not _avatar.held():
		_avatar.position = _clamp_anchor(_avatar.position)
	_queue_layout()


func _queue_layout() -> void:
	if not _layout_queued:
		_layout_queued = true
		_layout.call_deferred()


## 探针那一行里"这会儿开着什么"：画的是她（哪张）、房子还是屋里，"我在"，通话那头看不看、听不听，耳朵录哪路
func _probe_view() -> String:
	var shown := "她 %s" % (_avatar.edge() if _avatar.edge() != "" else "站着") if _avatar.visible \
		else "屋里" if _room.visible else "房子" if _house.visible else "牌子"
	if _avatar.visible and _avatar.held():
		shown += " 拎着"
	return "%s 我在%s 通话%s 耳朵%s%s" % [shown, "亮" if _presence.is_on() else "熄",
		("看" if _see else "") + ("听" if _hear else "") if _calling else "关",
		"电脑" if _ears.listening() else "", "麦" if _ears.mic_on() else ""]


func _layout() -> void:
	_layout_queued = false
	Probe.count("排版")
	var anchor := _avatar.position
	var area := _area()
	# 房子、屋里画在她待过的位置上：她贴着边待过，照脚底中点摆会出屏，收回屏里
	for picture: Control in [_house, _room]:
		var shown := picture.size * picture.scale
		picture.position = (anchor - Vector2(shown.x / 2.0, shown.y)).clamp(Vector2.ZERO, (area - shown).max(Vector2.ZERO))
	_tag.size = _tag.get_combined_minimum_size()
	_tag.position = Vector2(anchor.x - _tag.size.x / 2.0, anchor.y - _tag.size.y)  # 不画形象时占在脚下
	var body := _body_rect()
	var content := _avatar.content_rect()
	var head := content.get_center().x
	# 头顶往上挂的东西从这里起：她那头开着什么，再上面是牌子。她贴着屏幕上边时头顶没地方，改成从她下面往下挂
	var hang_down := _avatar.visible and _avatar.edge() == "top"
	var over_head := content.end.y if hang_down else content.position.y
	if _marks.visible:
		_marks.size = _marks.get_combined_minimum_size()
		_marks.position = Vector2(clampf(head - _marks.size.x / 2.0, 0.0, maxf(0.0, area.x - _marks.size.x)),
			over_head + UiStyle.PEEK_GAP if hang_down else over_head - UiStyle.PEEK_GAP - _marks.size.y)
		over_head = _marks.position.y + _marks.size.y if hang_down else _marks.position.y
	if _avatar.visible and _tag.visible:  # 画着形象（在装耳朵）：牌子挂在头顶，跟着她有像素的地方，不出屏
		_tag.position = Vector2(clampf(head - _tag.size.x / 2.0, 0.0, maxf(0.0, area.x - _tag.size.x)),
			over_head + UiStyle.PEEK_GAP if hang_down else over_head - UiStyle.PEEK_GAP - _tag.size.y)
	# 聊天列放在她朝屏幕中间那一侧；底对齐脚底，输入框在最下
	var her_on_left := body.get_center().x < area.x / 2.0
	var beside := body  # 贴着她有像素的地方（画布两侧有透明边），连道具一起躲开（坐垫这种比形象宽）
	if _sign.visible:  # 立牌插在房子朝屏幕中间那一侧的脚边，压着图的边；聊天列连它一起躲开
		_sign.size = _sign.get_combined_minimum_size()
		var overlap := UiStyle.HOUSE_SIGN_OVERLAP * _house.scale.x  # 房子的笔触边跟着房子一起放大
		var sx := body.end.x - overlap if her_on_left else body.position.x + overlap - _sign.size.x
		_sign.position = Vector2(clampf(sx, 0.0, maxf(0.0, area.x - _sign.size.x)), anchor.y - _sign.size.y)
		beside = body.merge(_sign.get_rect())
	if _avatar.visible:
		beside = _avatar.content_rect()
		for r in _avatar.prop_rects():
			beside = beside.merge(r)
	# 聊天列整列按"聊天列大小"缩放（Control.scale）：气泡、输入条自己的尺寸是缩放前的，摆的时候乘上 col
	var col := _bubbles.scale.x
	var width := UiStyle.BUBBLE_WIDTH * col
	var x := beside.end.x + UiStyle.COLUMN_GAP if her_on_left else beside.position.x - UiStyle.COLUMN_GAP - width
	x = clampf(x, 0.0, area.x - width)
	_bubbles.set_side(her_on_left)
	if _badge.visible:  # 小圆章贴在她脚边，朝聊天列那一侧
		var foot := content.size.x * UiStyle.DESK_BADGE_FOOT
		var bx := anchor.x + foot + UiStyle.DESK_BADGE_GAP if her_on_left else anchor.x - foot - UiStyle.DESK_BADGE_GAP - _badge.size.x
		_badge.position = Vector2(clampf(bx, 0.0, maxf(0.0, area.x - _badge.size.x)), anchor.y - _badge.size.y)
	# 聊天列的底对齐她脚底，输入条在最下、气泡往上长。她贴着屏幕上边时倒挂着、脚在最上（anchor 是画布的脚底中点，
	# 倒挂时不在她身上，看她有像素的地方）：整列跟着倒过来，输入条的顶对齐她的上沿，最新的气泡贴着它往下长
	var reserve := DeskLayout.place_chat(_bar, _bubbles, x, content.position.y, anchor.y, area, hang_down)

	var rows: Array[Rect2] = []
	if _bubbles.size.y > 0.0:
		rows.append(DeskLayout.shown(_bubbles))
	if _sign.visible:
		rows.append(_sign.get_rect())
	if _avatar.visible and _tag.visible:
		rows.append(Rect2(_tag.position, _tag.size))
	if _marks.visible:
		rows.append(Rect2(_marks.position, _marks.size))
	rows.append(body)
	if _avatar.visible:
		rows.append_array(_avatar.prop_rects())
	if _badge.visible:
		rows.append(Rect2(_badge.position, _badge.size))
	rows.append(DeskLayout.shown(_bar))
	DeskLayout.fit_window(self, rows, reserve, area, _screen_rect.position, _ui_scale)
