extends Node
const Style = preload("res://style.gd")
const Bridge = preload("res://bridge.gd")
const Avatar = preload("res://avatar.gd")
const Chat = preload("res://chat.gd")
const Away = preload("res://away.gd")
const Room = preload("res://room.gd")
const Preferences = preload("res://preferences.gd")
const Speech = preload("res://speech.gd")
const Menu = preload("res://context_menu.gd")
var bridge := Bridge.new()
var avatar := Avatar.new()
var chat := Chat.new()
var away := Away.new()
var room := Room.new()
var preferences := Preferences.new()
var speech := Speech.new()
var menu := Menu.new()
var root := Control.new()
var c: Dictionary
var settings: Dictionary
var settings_file := "user://settings.json"
var state := {"here": false, "watching": false, "listening": false, "asleep": false, "doing": "正在连接", "scene": "idle", "levels": {"stamina": 0, "energy": 0, "clutter": 0}, "feeling": "", "spent": 0, "asks": [], "online": false, "fun": [], "works": []}
var online := false
var arrival := Timer.new()
var present := true
var edge := "right"
var along := 1.0
var screen := 0
var usable := Rect2i()
var watched := Rect2i()
var scale := 1.0
var left_side := false
var shape: Array[Rect2] = []
var around: Array[Rect2] = []  # 她旁边正显示的几块
var body: Dictionary = {}
var next_body := 0.0
var drag_origin := Vector2i.ZERO
var drag_window := Vector2i.ZERO
var dragging := false
var holding := false
var press_at := 0.0
var touch_kind := ""
var touch_started := 0.0
var touch_last := 0.0
var touch_release := 0.0
var touch_at := 0.0
var point_window := Window.new()
var point_until := 0.0
var hidden_from_capture := false
var initialized := false
var reviewer: RefCounted
var handle_drag := ""
var fullscreen := false
var native_left := true
var pointer_poll := 0.0
var press_wall := 0.0
var stroking := false
var knock_until := 0.0
var typing_until := 0.0

func _ready() -> void:
	get_window().transparent_bg = true
	get_viewport().gui_embed_subwindows = false
	get_window().unresizable = true
	get_window().mouse_passthrough_polygon = [Vector2.ZERO, Vector2.RIGHT, Vector2.ONE]
	get_window().close_requested.connect(func(): get_tree().quit())
	add_child(root)
	add_child(bridge)
	bridge.received.connect(_receive)
	var config_path := "res://ears/config.json" if OS.has_feature("editor") else OS.get_executable_path().get_base_dir().path_join("ears/config.json")
	c = JSON.parse_string(FileAccess.get_file_as_string(config_path))
	_build()
	bridge.start()

func _load_settings() -> void:
	if "--review" in OS.get_cmdline_user_args():
		settings_file = "res://build/review_user/settings.json"
	if FileAccess.file_exists(settings_file):
		settings = JSON.parse_string(FileAccess.get_file_as_string(settings_file))
	else:
		settings = {"server": "", "token": "", "name": "这台电脑", "device": _id(), "present": true,
			"blocked": [], "switches": {"mic": false, "sound": false, "picture": false, "voice": true, "private": false, "live": false}}
	if "--review" in OS.get_cmdline_user_args():
		settings.server = OS.get_environment("DESKTOP_REVIEW_URL")
		settings.token = "test"
		settings.name = "窗边"
		settings.switches = {"mic": false, "sound": false, "picture": false, "voice": true, "private": false, "live": false}

func _id() -> String:
	return Crypto.new().generate_random_bytes(16).hex_encode()

func _save(configure := true) -> void:
	FileAccess.open(settings_file, FileAccess.WRITE).store_string(JSON.stringify(settings))
	if configure:
		bridge.send({"type": "configure", "settings": settings})

func _build() -> void:
	_load_settings()
	add_child(arrival)
	arrival.one_shot = true
	arrival.timeout.connect(_show_state)
	present = settings.present
	edge = settings.get("edge", "right")
	along = settings.get("along", 1.0)
	screen = settings.get("screen", DisplayServer.get_primary_screen())
	if settings.has("screen_origin"):
		screen = DisplayServer.get_primary_screen()
		for i in DisplayServer.get_screen_count():
			var origin := DisplayServer.screen_get_position(i)
			if origin == Vector2i(settings.screen_origin[0], settings.screen_origin[1]):
				screen = i
				break
	root.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	root.theme = Style.theme(c)
	root.mouse_filter = Control.MOUSE_FILTER_IGNORE
	root.add_child(avatar)
	avatar.setup(c)
	root.add_child(chat)
	chat.setup(c)
	chat.submitted.connect(_text)
	chat.switched.connect(_switch)
	chat.history_requested.connect(func(before): bridge.send({"type": "history", "before": before}))
	root.add_child(away)
	away.setup(c)
	away.room_requested.connect(func(): if not dragging and not state.here: _show_room("", true))
	away.knock_requested.connect(_knock)
	away.menu_requested.connect(_show_menu)
	root.add_child(room)
	room.setup(c)
	room.action.connect(_action)
	root.add_child(preferences)
	preferences.setup(c, settings)
	preferences.switched.connect(_switch)
	preferences.presence_changed.connect(_presence)
	preferences.check_requested.connect(func(): bridge.send({"type": "check"}))
	preferences.install_requested.connect(_install)
	preferences.saved.connect(func(values): settings.merge(values, true); _save(); _sizes(); _show_state(); _place())
	root.add_child(menu)
	menu.setup(c)
	menu.chosen.connect(_action)
	away.paw.gui_input.connect(_drag_handle.bind(true))
	for card in [room, preferences]:
		card.gui_input.connect(_drag_handle.bind(false))
		card.shown.connect(_place)
		card.hidden.connect(_place)
		card.resized.connect(_place)
	add_child(speech)
	speech.setup(c)
	speech.voice = settings.switches.voice
	speech.receipt.connect(bridge.send)
	speech.playback.connect(bridge.send)
	speech.failed.connect(_notice)
	speech.began.connect(func(sentence, voiced):
		bridge.send({"type": "started", "say": sentence.id})
		typing_until = 0
		knock_until = 0
		chat.tell("", false)
		avatar.say(sentence.face, sentence.moves, sentence.get("hold", 0.0))
		if not sentence.text.is_empty():
			var muted: bool = sentence.get("muted", false) or sentence.audio and not voiced
			chat.add_message(sentence.id, ("🔇 " if muted else "") + sentence.text, false)
		chat.continuation(sentence.id, speech.more)
		chat.playing(sentence.id, voiced))
	speech.ended.connect(func(id, more):
		avatar.finish_speaking()
		chat.finish(id)
		if not more:
			chat.continuation(id, false))
	_build_point()
	initialized = true
	RenderingServer.frame_pre_draw.connect(_reshape)
	_sizes()
	_place()
	if settings.server.is_empty():
		preferences.open(true)
	else:
		bridge.send({"type": "configure", "settings": settings})
	_show_state()
	if "--review" in OS.get_cmdline_user_args():
		reviewer = load("res://review.gd").new()
		reviewer.run(self)

func _build_point() -> void:
	point_window.transparent_bg = true
	point_window.transparent = true
	point_window.borderless = true
	point_window.always_on_top = true
	point_window.unfocusable = true
	point_window.mouse_passthrough = true
	point_window.visible = false
	add_child(point_window)
	var panel := Panel.new()
	point_window.add_child(panel)
	var outline := Style.box(c, "00000000")
	outline.border_color = Color(c.accent)
	panel.add_theme_stylebox_override("panel", outline)
	panel.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	panel.mouse_filter = Control.MOUSE_FILTER_IGNORE

func _switch(key: String, on: bool) -> void:
	settings.switches[key] = on
	if key == "voice":
		speech.set_voice(on)
	if key == "private" and on:
		_release(false)
		_discard(true)
		chat.clear()
		point_window.hide()
	_save()
	_show_state()

func _presence(on: bool) -> void:
	settings.present = on
	present = on
	if not on:
		_discard(true)
	_save()
	_show_state()

func _discard(all: bool) -> void:
	var ids := speech.cancel(all)
	bridge.send({"type": "discard", "ids": ids})
	avatar.finish_speaking()

func _sizes() -> void:
	body.clear()
	avatar.resize(settings.get("avatar_scale", 1.0))
	var text_style := c.duplicate(true)
	var factor: float = settings.get("text_scale", 1.0)
	for key in ["font_size", "column_width", "bubble_width", "bubble_min_width", "input_padding", "input_gap", "icon_size", "icon_button", "input_vertical_padding", "message_mark_width"]:
		text_style[key] = roundi(c[key] * factor)
	for icon in chat.buttons.values() + chat.indicators.values():
		icon.c = text_style
		icon.custom_minimum_size = Vector2.ONE * text_style.icon_button
		icon.queue_redraw()
	chat.input_bar.c = text_style
	chat.theme = Style.theme(text_style)
	chat.c = text_style

func _hide_from_capture(on: bool) -> void:
	# 她看屏幕的那一下不拍到自己；别的时候他截得到她。
	hidden_from_capture = on
	DisplayServer.window_set_flag(DisplayServer.WINDOW_FLAG_EXCLUDE_FROM_CAPTURE, on)
	if point_window.visible:
		DisplayServer.window_set_flag(DisplayServer.WINDOW_FLAG_EXCLUDE_FROM_CAPTURE, on, point_window.get_window_id())

func _text(words: String) -> void:
	if words.strip_edges().is_empty() or settings.switches.private or not settings.present:
		return
	if not present:
		present = true
		_show_state()
	var id := _id()
	chat.add_message(id, words, true, true)
	bridge.send({"type": "text", "id": id, "at": Time.get_unix_time_from_system(), "text": words})

func _knock() -> void:
	if not online or not state.online or settings.switches.private or (state.here and not state.asleep) or knock_until > 0:
		return
	if not present:
		_presence(true)
	knock_until = Time.get_ticks_msec() / 1000.0 + c.knock_wait
	bridge.send({"type": "knock", "at": Time.get_unix_time_from_system()})
	chat.tell("敲了敲门…", false)

func _action(which: String) -> void:
	match which:
		"room": _show_room()
		"knock": _knock()
		"check":
			if preferences.found.is_empty():
				preferences.open(false)
				bridge.send({"type": "check"})
			else:
				_install()
		"chat": room.reveal(false); chat.open_input()
		"history": room.reveal(false); chat.request_history()
		"fun", "works": _show_room(which)
		"settings": room.reveal(false); preferences.open(settings.server.is_empty())
		"monitor": OS.shell_open("https://" + settings.server.split("://", true, 1)[1].get_slice("/", 0) + "/")
		"present": _presence(not settings.present)
		"picture", "mic", "sound", "voice", "private", "live": _switch(which, not settings.switches[which])
		"quit": get_tree().quit()

func _show_room(page := "", compact := false) -> void:
	if not online or not state.online or settings.switches.private:
		return
	preferences.reveal(false)
	_show_state()
	room.open(page, compact)

func _show_menu() -> void:
	menu.open(root.get_global_mouse_position(), state, settings, Vector2(c.window[0], c.window[1]), not preferences.found.is_empty(), present)

func _show_state() -> void:
	if not initialized:
		return
	var here: bool = online and state.online and state.here and not settings.switches.private
	if not online or not state.online or settings.switches.private or here:
		away.click.stop()
		knock_until = 0
		if room.opened and (not online or not state.online or settings.switches.private or room.peek):
			room.reveal(false)
	avatar.modulate.a = 1.0 if present else c.disabled_alpha
	avatar.visible = here
	away.visible = not here
	var look: bool = here and present and not state.asleep and state.watching and settings.switches.picture
	var mic: bool = online and present and settings.present and not settings.switches.private and settings.switches.mic
	chat.sync(settings, look, mic, here and present and not state.asleep and state.listening and settings.switches.sound)
	if here and not state.asleep and present:
		chat.buttons.picture.active = state.get("see", look)
	preferences.sync(settings)
	menu.refresh(state)
	if not here or not present or state.asleep or dragging:
		arrival.stop()
	var entering := not arrival.is_stopped()
	var focus: String = state.get("focus", "") if look else ""
	var focused := focus == "盯着" and not entering
	var posture := "awake"
	if state.asleep:
		posture = "asleep"
	elif entering or focus in ["跟着", "盯着"]:
		posture = "peek_" + edge
	elif edge in ["left", "right"]:
		posture = ("lean_phone_" if state.scene == "phone" and not look else "lean_idle_") + edge
	if not dragging and (posture != avatar.state_name or focused != avatar.focused):
		body.clear()
		avatar.show_state(posture, entering, focused)
		if OS.has_feature("editor"):
			print("桌面姿势 ", posture, " 在这台=", here, " 正在观看=", look)
		_place()
	away.refresh(state, settings, online, present)
	var room_state := state.duplicate()
	room_state.online = online and state.online
	room.refresh(room_state)
	var lost: bool = not online or not state.online
	if lost or settings.switches.private:
		typing_until = 0
	if not knock_until and not typing_until:
		chat.tell("她现在连不上" if lost and not settings.switches.private else "", lost)
	_layout()

func _layout() -> void:
	var foot: float = avatar.position.y + avatar.area.size.y
	var gap: float = c.column_gap if avatar.asleep else c.column_gap - c.chat_avatar_overlap
	var x: float = avatar.position.x + avatar.area.size.x + gap if left_side else avatar.position.x - gap - chat.c.column_width
	var lowest: float = c.window[1] - c.edge_margin
	chat.position = Vector2(clampf(x, c.edge_margin, c.window[0] - c.edge_margin - chat.c.column_width),
		avatar.position.y + c.edge_margin if edge == "top" else clampf(foot + c.avatar_margin[2] - c.edge_margin - chat.size.y, c.edge_margin, maxf(c.edge_margin, lowest - chat.size.y)))
	chat.set_direction(edge == "top", left_side)
	away.position = Vector2(clampf(avatar.position.x if left_side else avatar.position.x + avatar.area.size.x - c.paw_size, c.edge_margin, c.window[0] - c.edge_margin - c.paw_size), clampf(foot, c.edge_margin + c.paw_size, lowest) if edge != "top" else c.edge_margin + c.paw_size)
	away.layout(left_side, edge == "top")
	room.position = Vector2((c.window[0] - room.custom_minimum_size.x) / 2, c.edge_margin)
	preferences.position = Vector2((c.window[0] - c.settings_width) / 2, c.edge_margin)

## 开着的那张卡片；都关了就是还在淡出的那张。
func _card() -> Control:
	for card in [room, preferences]:
		if card.opened:
			return card
	for card in [room, preferences]:
		if card.visible:
			return card
	return null

func _card_place() -> Dictionary:
	return settings.get({room: "room_position", preferences: "preferences_position"}.get(_card(), ""), {})

func _present_screen(which: int) -> int:
	return which if which < DisplayServer.get_screen_count() else DisplayServer.get_primary_screen()

## 卡片只约束自己的边界，窗口的透明部分可以留在屏幕外。
func _place() -> void:
	var saved := _card_place()
	var target := _present_screen(saved.get("screen", screen))
	usable = DisplayServer.screen_get_usable_rect(target)
	var window := Vector2(c.window[0], c.window[1])
	scale = 1.0 if reviewer else minf(DisplayServer.screen_get_dpi(target) / 96.0, minf(usable.size.x / window.x, usable.size.y / window.y))
	get_window().content_scale_factor = scale
	get_window().size = Vector2i(window * scale)
	var body := avatar.area.size
	var bounds := Vector2(usable.size) / scale
	var first := Vector2(c.avatar_margin[0], 0)
	var last := bounds - body - Vector2(c.avatar_margin[1], c.avatar_margin[2])
	var at := (bounds * along - avatar.content_rect().get_center()).clamp(first, last)
	match edge:
		"left": at.x = first.x
		"right": at.x = last.x
		"top": at.y = first.y
		"bottom": at.y = last.y
	left_side = edge == "left" or edge != "right" and at.x + body.x / 2 < bounds.x / 2
	var corner := (at - Vector2(first.x if left_side else window.x - body.x - c.avatar_margin[1], first.y if edge == "top" else window.y - body.y - c.avatar_margin[2])).clamp(Vector2.ZERO, bounds - window)
	avatar.position = at - corner
	_layout()
	if not saved.is_empty():
		var card := _card()
		var card_size := card.size.max(card.get_combined_minimum_size())
		corner = Vector2(saved.x, saved.y).clamp(Vector2.ZERO, (bounds - card_size).max(Vector2.ZERO)) - card.position
	get_window().position = usable.position + Vector2i(corner * scale)
	var hers := _present_screen(screen)  # 她看的一直是她待的那块屏
	var full := Rect2i(DisplayServer.screen_get_position(hers), DisplayServer.screen_get_size(hers))
	if full != watched:
		watched = full
		bridge.send({"type": "screen", "rect": [full.position.x, full.position.y, full.size.x, full.size.y]})

## 她这会儿占着哪些地方。站定了按画出来的样子一格格认，做动作时留宽一点，免得切到她。
func _body(others: Array[Rect2]) -> Array[Rect2]:
	var reach := Rect2(avatar.position, avatar.area.size)
	if not avatar.asleep:
		reach = reach.grow_individual(c.body_reach[0], 0, c.body_reach[0], c.body_reach[1])
		reach = reach.intersection(Rect2(0, 0, c.window[0], c.window[1]))
	if dragging or not avatar.steady():
		body.clear()
		return [reach]
	var cell: float = c.body_cell
	var now := Time.get_ticks_msec() / 1000.0
	if now >= next_body:
		next_body = now + c.body_poll
		var image := get_viewport().get_texture().get_image().get_region(Rect2i(reach.position * scale, reach.size * scale))
		image.generate_mipmaps()
		image.resize(ceili(reach.size.x / cell), ceili(reach.size.y / cell), Image.INTERPOLATE_TRILINEAR)
		for y in image.get_height():
			for x in image.get_width():
				var spot := Rect2(reach.position + Vector2(x, y) * cell, Vector2.ONE * cell)
				if image.get_pixel(x, y).a > 0 and not others.any(func(r): return r.intersects(spot)):
					body[spot.position - avatar.position] = true
	if body.is_empty():
		return [reach]
	var result: Array[Rect2] = []
	for spot in body:
		result.append(Rect2(avatar.position + spot, Vector2.ONE * cell).grow(cell))
	return result

func _on_her(point: Vector2) -> bool:
	return avatar.visible and _body([]).any(func(r): return r.has_point(point))

## 窗口只留正在显示的这几块，别处根本没有窗口，鼠标直接落到后面的软件上。
## 排好版、正要画的时候才算，跟画出来的是同一帧
func _reshape() -> void:
	var rects: Array[Rect2] = []
	for control in chat.parts() + [away.paw, away.sign, room, preferences, menu]:
		if control.is_visible_in_tree():
			rects.append(control.get_global_rect())
	if rects != around or not avatar.visible:
		around = rects.duplicate()
		body.clear()  # 旁边变了，上一帧认的不算数，等画好了再认
		next_body = Time.get_ticks_msec() / 1000.0 + c.body_poll
	if avatar.visible:
		rects.append_array(_body(rects))
	if rects == shape:
		return
	shape = rects
	get_window().mouse_passthrough_polygon = _outline(rects)

## 一横条一横条地拼，互不重叠；每块画完回到左上角，连线来回重合就不占地方
func _outline(rects: Array[Rect2]) -> PackedVector2Array:
	var bands := {}
	var pieces: Array[Rect2i] = []
	for rect in rects:
		var from := Vector2i((rect.position * scale - Vector2.ONE).floor())
		var piece := Rect2i(from, Vector2i((rect.end * scale + Vector2.ONE).ceil()) - from).intersection(Rect2i(Vector2i.ZERO, get_window().size))
		if piece.has_area():
			pieces.append(piece)
			bands[piece.position.y] = true
			bands[piece.end.y] = true
	var rows := bands.keys()
	rows.sort()
	var outline := PackedVector2Array([Vector2.ZERO])
	for i in range(rows.size() - 1):
		var spans: Array = []
		for piece in pieces:
			if piece.position.y <= rows[i] and piece.end.y >= rows[i + 1]:
				spans.append([piece.position.x, piece.end.x])
		spans.sort()
		var merged: Array = []
		for span in spans:
			if not merged.is_empty() and span[0] <= merged[-1][1]:
				merged[-1][1] = maxi(merged[-1][1], span[1])
			else:
				merged.append(span)
		for span in merged:
			var start := Vector2(span[0], rows[i])
			outline.append_array([start, Vector2(span[1], rows[i]), Vector2(span[1], rows[i + 1]), Vector2(span[0], rows[i + 1]), start, Vector2.ZERO])
	return outline if outline.size() > 1 else PackedVector2Array([Vector2.ZERO, Vector2.RIGHT, Vector2.ONE])

func _grab() -> void:
	dragging = false
	press_wall = Time.get_unix_time_from_system()
	drag_origin = DisplayServer.mouse_get_position()
	drag_window = get_window().position

func _drag() -> bool:
	var offset := DisplayServer.mouse_get_position() - drag_origin
	if not dragging and offset.length() < c.drag_distance * scale:
		return false
	dragging = true
	var target := DisplayServer.get_screen_from_rect(Rect2(DisplayServer.mouse_get_position(), Vector2.ONE))
	if target >= 0:
		var bounds := DisplayServer.screen_get_usable_rect(target)
		var size := Vector2(c.window[0], c.window[1])
		var next_scale := minf(DisplayServer.screen_get_dpi(target) / 96.0, minf(bounds.size.x / size.x, bounds.size.y / size.y))
		if not is_equal_approx(scale, next_scale):
			drag_window = drag_origin - Vector2i(Vector2(drag_origin - drag_window) * next_scale / scale)
			scale = next_scale
			get_window().content_scale_factor = scale
			get_window().size = Vector2i(size * scale)
	get_window().position = drag_window + offset
	return true

## 松手时贴到最近的一条边，停在松手的那个位置。
func _drop() -> void:
	var mouse := DisplayServer.mouse_get_position()
	var center := Vector2(get_window().position) + (avatar.position + avatar.content_rect().get_center()) * scale
	dragging = false
	screen = DisplayServer.get_screen_from_rect(Rect2(mouse, Vector2.ONE))
	var rect := DisplayServer.screen_get_usable_rect(screen)
	var distances := [abs(mouse.x - rect.position.x), abs(mouse.x - rect.end.x), abs(mouse.y - rect.position.y), abs(mouse.y - rect.end.y)]
	edge = ["left", "right", "top", "bottom"][distances.find(distances.min())]
	var spot := (center - Vector2(rect.position)) / Vector2(rect.size)
	along = clampf(spot.y if edge in ["left", "right"] else spot.x, 0, 1)
	var origin := DisplayServer.screen_get_position(screen)
	settings.merge({"edge": edge, "along": along, "screen": screen, "screen_origin": [origin.x, origin.y]}, true)
	_save(false)
	_show_state()
	_place()

func _drag_handle(event: InputEvent, home: bool) -> void:
	if event is InputEventMouseButton and event.button_index == MOUSE_BUTTON_LEFT:
		if event.pressed:
			_grab()
			handle_drag = "home" if home else "card"
			press_at = Time.get_ticks_msec() / 1000.0
			native_left = true
		else:
			_release(true)

func _notification(what: int) -> void:
	# 点了别的软件：菜单收起，没写字的输入条也收起
	if what == NOTIFICATION_APPLICATION_FOCUS_OUT and initialized and not reviewer:
		_release(false)
		menu.reveal(false)
		if chat.input_open and not chat.history_open and chat.input.text.is_empty():
			chat.close_input()

func _notice(words: String) -> void:
	chat.tell(words, true)
	preferences.error_text.text = words
	preferences.error_text.show()

func _receive(message: Dictionary, data: PackedByteArray) -> void:
	match message.type:
		"ready": bridge.connected()
		"voice_ready": speech.voice_ready(message.id)
		"activate": get_window().show(); get_window().grab_focus(); _action("room")
		"state":
			if state.here and not message.here:
				_discard(true)
			if not state.here and message.here:
				if room.opened:
					room.reveal(false)
				# 首次连接和重连先收状态、后报连接成功，不能把已有位置当作刚到。
				if online and state.online and message.online:
					arrival.start(c.arrival_seconds)
			state = message
			_show_state()
		"connection": online = message.online; chat.connection(online); _show_state()
		"presence":
			present = message.present
			if not present:
				_discard(true)
			_show_state()
		"hush":
			typing_until = 0
			chat.tell("", false)
			if not speech.current.is_empty() and speech.current.id == message.keep:
				speech.queue.clear()
				speech.current.more = false
				speech.more = false
				chat.continuation(message.keep, false)
			else:
				_discard(true)
		"typing":
			if not settings.switches.private and present:
				if state.here and not state.asleep:
					avatar.hear()
				typing_until = Time.get_ticks_msec() / 1000.0 + c.knock_wait
				chat.tell("···", false)
		"typing_stop":
			typing_until = 0
			if not knock_until:
				chat.tell("", false)
		"knocked":
			knock_until = 0
			var result: String = message.get("result", "asleep" if message.asleep else "came")
			var hint: String = {"stayed": "她还在忙", "rejected": "没敲成", "said": "她回话了", "asleep": "没醒"}.get(result, "")
			typing_until = Time.get_ticks_msec() / 1000.0 + c.face_seconds if not hint.is_empty() else 0
			chat.tell(hint, false)
		"say":
			if not settings.switches.private and present:
				speech.receive(message, data)
		"ack": chat.ack(message.id)
		"heard":
			if message.has("id"):
				chat.heard(message)
		"capture":
			chat.capture(message)
			if message.phase == "recording":
				avatar.hear()
		"desktop":
			fullscreen = message.fullscreen
			native_left = message.left
			pointer_poll = message.at
		"mute": _switch("mic", not settings.switches.mic)
		"input": chat.open_input()
		"history": chat.show_history(message.items)
		"history_failed": chat.history_failed()
		"note", "error":
			if initialized:
				_notice(message.text)
			else:
				push_error(message.text)
		"hide":
			_hide_from_capture(message.on)
			if message.on:
				bridge.send({"type": "hidden"})
		"update": preferences.ready_to_install(message.version)
		"checked": preferences.checked(message.text)
		"quit": get_tree().quit()
		"point":
			if settings.switches.private:
				return
			var frame: Array = message.get("screen", [watched.position.x, watched.position.y, watched.size.x, watched.size.y])
			var screen_size := Vector2i(frame[2], frame[3])
			point_window.position = Vector2i(frame[0], frame[1]) + Vector2i(screen_size.x * clampf(message.x, 0, 1), screen_size.y * clampf(message.y, 0, 1))
			point_window.size = Vector2i(maxi(1, screen_size.x * clampf(message.w, 0, 1)), maxi(1, screen_size.y * clampf(message.h, 0, 1)))
			point_window.show()
			DisplayServer.window_set_flag(DisplayServer.WINDOW_FLAG_EXCLUDE_FROM_CAPTURE, hidden_from_capture, point_window.get_window_id())
			point_until = Time.get_ticks_msec() / 1000.0 + c.point_seconds

func _process(delta: float) -> void:
	if not initialized:
		return
	var now := Time.get_ticks_msec() / 1000.0
	if knock_until > 0 and now >= knock_until:
		knock_until = 0
		chat.tell("还没收到回应", false)
		typing_until = now + c.face_seconds
	if typing_until > 0 and now >= typing_until:
		typing_until = 0
		chat.tell("", false)
	var mouse := DisplayServer.mouse_get_position()
	avatar.mouse = (Vector2(mouse) - Vector2(get_window().position)) / scale
	if holding or not handle_drag.is_empty():
		if not Input.is_mouse_button_pressed(MOUSE_BUTTON_LEFT) or not native_left and pointer_poll > press_wall:
			_release(true)
		elif holding:
			_follow(mouse, delta)
		else:
			_drag()
	Engine.max_fps = c.drag_fps if dragging else c.idle_fps if not avatar.visible or fullscreen or get_window().mode == Window.MODE_MINIMIZED else c.fps
	avatar.mouth = speech.mouth
	chat.visible = not room.visible and not preferences.visible
	away.visible = not avatar.visible and not room.visible and not preferences.visible
	_layout()
	if touch_release > 0 and now >= touch_release:
		_send_touch()
	if point_window.visible and now >= point_until:
		point_window.hide()
	if not holding and usable != DisplayServer.screen_get_usable_rect(_present_screen(_card_place().get("screen", screen))):
		_place()  # 换了分辨率、拔了屏幕、挪了任务栏

func _input(event: InputEvent) -> void:
	if initialized and event is InputEventMouseButton and event.button_index == MOUSE_BUTTON_LEFT and not event.pressed:
		_release(true)
	if initialized and event is InputEventMouseButton and event.pressed and menu.visible and not menu.get_global_rect().has_point(event.position):
		menu.reveal(false)

func _unhandled_input(event: InputEvent) -> void:
	if not initialized:
		return
	if event is InputEventKey and event.pressed and event.keycode == KEY_ESCAPE:
		menu.reveal(false)
		if room.opened and not room.page.is_empty():
			room.show_page("")
		elif room.opened and not room.peek and not state.here:
			room.open("", true)
		else:
			room.reveal(false)
		if not settings.server.is_empty():
			preferences.reveal(false)
		chat.close_input()
		return
	if not avatar.visible or preferences.visible or room.visible:
		return
	var now := Time.get_ticks_msec() / 1000.0
	if event is InputEventMouseButton and event.button_index == MOUSE_BUTTON_RIGHT and event.pressed and _on_her(event.position):
		_show_menu()
	elif event is InputEventMouseButton and event.button_index == MOUSE_BUTTON_LEFT:
		if event.pressed and _on_her(event.position):
			holding = true
			press_at = now
			_grab()
			native_left = true
			var hit: String = avatar.hit(event.position)
			if touch_release > 0 and touch_kind != hit:
				_send_touch()
			if not hit.is_empty():
				if touch_kind != hit or touch_release == 0:
					touch_started = now
				touch_kind = hit
				touch_release = 0
				avatar.touched = hit
				avatar.touch_at(event.position)

func _follow(mouse: Vector2i, delta: float) -> void:
	var offset := Vector2(mouse - drag_origin) / scale
	var local := (Vector2(mouse) - Vector2(get_window().position)) / scale
	if not dragging and touch_kind == "head":
		if Time.get_ticks_msec() / 1000.0 - press_at >= c.stroke_seconds or absf(offset.x) >= c.drag_distance and absf(offset.y) < c.drag_distance:
			stroking = true
		if stroking or avatar.hit(local) == "head" and absf(offset.y) < c.drag_distance:
			avatar.touch_at(local)
			return
	if not dragging and offset.length() >= c.drag_distance:
		arrival.stop()
		touch_kind = ""
		touch_release = 0
		avatar.touched = ""
		if not avatar.asleep:
			avatar.show_state("held_phone" if state.scene == "phone" else "held")
			drag_window = drag_origin - Vector2i((avatar.position + avatar.grip()) * scale)
		dragging = true
	if dragging:
		var previous := get_window().position
		_drag()
		avatar.drag_speed = (get_window().position.x - previous.x) / scale / maxf(delta, 0.001)
	elif not touch_kind.is_empty():
		avatar.touch_at(local)

func _release(clicked: bool) -> void:
	if not holding and handle_drag.is_empty():
		return
	var was_holding := holding
	stroking = false
	holding = false
	avatar.touched = ""
	if dragging:
		if was_holding or handle_drag == "home":
			_drop()
		else:
			var card := _card()
			var target := DisplayServer.get_screen_from_rect(Rect2(get_window().position + Vector2i(card.position * scale), Vector2.ONE))
			var at := Vector2(get_window().position - DisplayServer.screen_get_usable_rect(target).position) / scale + card.position
			settings["room_position" if card == room else "preferences_position"] = {"screen": target, "x": at.x, "y": at.y}
			_save(false)
			_place()
	elif handle_drag == "home" and clicked and away.tapped:
		away.click.start()
	elif was_holding and clicked:
		if not touch_kind.is_empty():
			touch_last = Time.get_ticks_msec() / 1000.0
			touch_at = Time.get_unix_time_from_system()
			touch_release = touch_last + c.touch_pause
		elif Time.get_ticks_msec() / 1000.0 - press_at < c.tap_seconds:
			if chat.input_open:
				chat.close_input()
			else:
				chat.open_input()
	else:
		touch_kind = ""
		touch_release = 0
	dragging = false
	handle_drag = ""

func _install() -> void:
	if OS.has_feature("editor"):
		_notice("请从打包后的程序安装新版。")
		return
	bridge.send({"type": "install", "directory": OS.get_executable_path().get_base_dir()})

func _send_touch() -> void:
	bridge.send({"type": "touch", "id": _id(), "at": touch_at, "what": touch_kind, "seconds": touch_last - touch_started})
	touch_release = 0
	touch_kind = ""
