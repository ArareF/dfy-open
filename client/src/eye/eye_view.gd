class_name EyeView
extends Control
## 手机端面对面那一层的样子（11-14 定稿"晴天"；11-21 按 docs/新框架/手机端入口设计稿.html 改成默认只有字）。能用图形说的不用字。
## 三块：预览（他给她的画面，完整的、不裁）、操作那一块（他那头的开关）、对话（EyeMessages 加最底下的输入条）。
## 他那头三个开关：给不给她画面（摄像头）、麦克风、她的声音。没有再点开一层的东西。
## - 没给画面时（刚进来就是这样）：上面只有一条：返回、画面、麦克风、她的声音；三样里有一样开着，最右多一个熄屏。
## - 给着画面：展开成一张卡片，左边预览、右边操作：最大的是画面开关，下面麦克风、她的声音，再下面返回、熄屏。
##   换前后摄是点一下预览（预览右下角一个小标记）。
## - 打字时（键盘起来）卡片也收成那一条，多一个小预览。
## 预览上是她那头开着什么：她在看是一圈金边、右上角一颗星；她在听是左下角一只金色小耳朵；她框出一块是一个橙红的框。
## 对话上面一条：她不在这台时"她不在这儿 · 在做什么"加一个敲门；被顶掉、相机开不成时写一句提示。
## - 横着：给着画面时左边一列预览、底下一条卡片是操作，右边一整列对话；没给画面时只有对话那一列，那一条在它顶上。
##   横着打字时高度不够，那一条也不要了，小预览和画面开关挪进输入条最左。
## - 缩成小窗（set_compact，11-14）：只剩预览。
## 他那头的输入状态只用图形（11-22）：麦克风按钮里跟着音量跳的小条、角上正在录的红点、送出去在等的白点、没送成闪一下的叉；
## 预览（小预览同样）上送出一张闪一下的金边和小纸飞机、她看到了蹦一下的星、排着的一张挂一个白点。
## 只管画和收手指，不碰相机、连接、设置文件：状态由 eye.gd 用 show_state / show_her 喂，点了什么经信号交出去。

signal camera_pressed  # 给不给她画面
signal mic_pressed
signal speaker_pressed  # 放不放她的声音
signal flip_pressed  # 换前后摄（点了一下预览）
signal rest_pressed  # 点了熄屏
signal knock_pressed
signal typed(text: String)  # 他打了一句、点了发送
signal hold_started  # 按住了输入框：要说话
signal hold_ended(send: bool)  # 松手了；send 为假是手指往上移开了、不发
signal back_pressed  # 点了返回：回摘要页

enum Status { REPLACED, OFFLINE, STARTING, FAILED, OFF, READY }

var messages: EyeMessages  # 对话

var _status := Status.OFFLINE
var _here := true  # 她在这台
var _seeing := false  # 她那头开着看（通话里收画面）
var _hearing := false  # 她在听
var _away_text := ""  # 她不在时那一条写什么
var _hint := ""  # 被顶掉、相机开不成时那一条写的提示
var _knock_text := ""  # 敲了门、结果还在显示（空是没在显示）
var _knock_until := 0
var _wide := false  # 现在是横着摆的
var _aspect := 0.0  # 预览现在按多宽比多高摆的
var _giving := false  # 他给着画面
var _any_on := false  # 他那头三个开关有一样开着
var _compact := false  # 现在是小窗的样子
var _typing := false  # 键盘起来了、他在打字
var _point := []  # 她框出的那一块（左、上、右、下，百分比）；没有是空的
var _point_alpha := 0.0
var _point_tween: Tween
var _point_style := Paper.make_box(Color.TRANSPARENT, UiStyle.EYE_COLOR_HOT, [UiStyle.EYE_POINT_RADIUS],
	int(UiStyle.EYE_POINT_WIDTH))
var _sent_style := Paper.make_box(Color.TRANSPARENT, UiStyle.EYE_COLOR_GOLD, [UiStyle.EYE_PREVIEW_RADIUS],
	int(UiStyle.EYE_FRAME_WIDTH) * 2 + UiStyle.EYE_LINE)
var _mic_on := false  # 他开着麦克风
var _sent := 0.0  # 刚送出一张：1 淡到 0
var _pop := 0.0  # 她刚看到：1 落到 0
var _waiting := false  # 有一张画面排着等她看
var _sent_tween: Tween
var _seen_tween: Tween
var _frame: MarginContainer  # 平时的几块都在它里面
var _mini: Control  # 小窗的样子：预览铺满
# 三块
var _stage: Control  # 预览
var _side: BoxContainer  # 操作那一块：竖着时从上往下排，横着时排成一行
var _talk: VBoxContainer  # 对话：上面那一条、消息、输入条
# 两种摆法各自的架子（三块在它们之间挪）
var _tall_root: VBoxContainer
var _tall_card: Paper.Sheet
var _tall_row: HBoxContainer
var _strip_card: Paper.Sheet  # 没给画面、打字时上面那一条（在对话那一列的顶上）
var _wide_root: HBoxContainer
var _wide_left: VBoxContainer
var _wide_stage_card: Paper.Sheet  # 横着：预览自己一张卡片
var _wide_card: Paper.Sheet
var _preview: TextureRect
var _mirrored := false
var _veil: Control  # 盖在预览上的：一圈线、没画面时的图标、她那头的标记、框、没连上的标记
var _switch: TileButton  # 给不给她画面
var _mic: TileButton
var _speaker: TileButton  # 放不放她的声音
var _moon: TileButton  # 熄屏
var _back: TileButton
var _row1: HBoxContainer  # 竖着：麦克风、她的声音
var _row2: HBoxContainer  # 竖着：返回、熄屏
var _gap: Control  # 横着：她的声音和熄屏之间空着的那一段
# 那一条里的几个（和上面的同样作用）
var _strip_back: TileButton
var _strip_prev: MiniPreview
var _strip_cam: TileButton
var _strip_mic: TileButton
var _strip_spk: TileButton
var _strip_moon: TileButton
# 对话那一列
var _chip: Paper.Sheet  # 上面那一条
var _chip_label: Label
var _knock: Button
var _bar: Paper.Sheet  # 输入条
var _bar_prev: MiniPreview  # 横着打字时挪进来的小预览
var _bar_cam: TileButton
var _field: LineEdit
var _pad: HoldPad  # 盖在输入框上：点一下打字，按住说话
var _before := ""  # 按住说话前输入框里已经打好的字（听出来的接在它后面）
var _field_looks := {}  # HoldPad.Look -> 输入框的样子（StyleBoxFlat）
var _send: TileButton
var _keyboard := 0  # 键盘现在占多高（逻辑像素）
var fake_keyboard := -1  # 截图用：当键盘占这么高、他在打字（-1 是照真的）


class MiniPreview extends Control:
	## 打字时的小预览：同一张画面缩小、铺满这个小框（只是提醒他在给，裁掉边不要紧；大预览照旧不裁），她在看时一圈金边
	var seeing := false
	var _sent := 0.0  # 送出、看到、排着：同大预览上的那三样（EyeView.show_sent / show_seen / show_waiting）
	var _pop := 0.0
	var _waiting := false
	var _picture: TextureRect
	var _rim: Control  # 线和金边：画在裁剪外面，不被切掉
	var _sent_style := Paper.make_box(Color.TRANSPARENT, UiStyle.EYE_COLOR_GOLD, [UiStyle.EYE_TILE_RADIUS / 2],
		int(UiStyle.EYE_FRAME_WIDTH) + UiStyle.EYE_MINI_FLASH_EXTRA)

	func _init() -> void:
		custom_minimum_size = UiStyle.EYE_MINI_PREVIEW
		size_flags_vertical = Control.SIZE_SHRINK_CENTER
		mouse_filter = Control.MOUSE_FILTER_IGNORE
		var window := Panel.new()  # 画面按它的圆角裁
		window.clip_children = CanvasItem.CLIP_CHILDREN_AND_DRAW
		window.add_theme_stylebox_override("panel",
			Paper.box(UiStyle.EYE_COLOR_PREVIEW_OFF, Color.TRANSPARENT, [UiStyle.EYE_TILE_RADIUS / 2]))
		window.set_anchors_preset(Control.PRESET_FULL_RECT)
		window.mouse_filter = Control.MOUSE_FILTER_IGNORE
		add_child(window)
		_picture = TextureRect.new()
		_picture.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
		_picture.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_COVERED
		_picture.set_anchors_preset(Control.PRESET_FULL_RECT)
		_picture.mouse_filter = Control.MOUSE_FILTER_IGNORE
		window.add_child(_picture)
		_rim = Control.new()
		_rim.set_anchors_preset(Control.PRESET_FULL_RECT)
		_rim.mouse_filter = Control.MOUSE_FILTER_IGNORE
		_rim.draw.connect(func() -> void:
			var rect := Rect2(Vector2.ZERO, _rim.size)
			if seeing:
				_rim.draw_style_box(Paper.box(Color.TRANSPARENT, UiStyle.EYE_COLOR_GOLD, [UiStyle.EYE_TILE_RADIUS / 2],
					int(UiStyle.EYE_FRAME_WIDTH)), rect)
			if _sent > 0.0:
				_sent_style.border_color.a = _sent
				_rim.draw_style_box(_sent_style, rect)
			_rim.draw_style_box(Paper.box(Color.TRANSPARENT, UiStyle.EYE_COLOR_LINE, [UiStyle.EYE_TILE_RADIUS / 2]), rect)
			if _pop > 0.0:
				var star := EyeBackdrop.star(Vector2(rect.end.x - 1.0, 1.0), UiStyle.EYE_STAR * 0.6 * (1.0 + UiStyle.EYE_SEEN_POP * _pop))
				_rim.draw_colored_polygon(star, UiStyle.EYE_COLOR_GOLD)
				star.append(star[0])
				_rim.draw_polyline(star, UiStyle.EYE_COLOR_LINE, UiStyle.EYE_LINE * 0.6, true)
			if _waiting:
				var at := Vector2(1.0, 1.0)
				_rim.draw_circle(at, UiStyle.EYE_MARK_DOT, UiStyle.EYE_COLOR_PAPER, true, -1.0, true)
				_rim.draw_arc(at, UiStyle.EYE_MARK_DOT, 0.0, TAU, 20, UiStyle.EYE_COLOR_LINE, UiStyle.EYE_LINE * 0.75, true))
		add_child(_rim)

	## 换画面（mirrored 和大预览一样：前摄像照镜子）
	func show_picture(texture: Texture2D, mirrored: bool) -> void:
		_picture.texture = texture
		_picture.flip_h = mirrored

	func set_seeing(on: bool) -> void:
		seeing = on
		_rim.queue_redraw()

	func mark(sent: float, pop: float, waiting: bool) -> void:
		_sent = sent
		_pop = pop
		_waiting = waiting
		_rim.queue_redraw()


class HoldPad extends Control:
	## 盖在输入框上（没在打字时，11-22）：点一下是打字，按住 EYE_HOLD_SECONDS 是说话，松手发；
	## 按着时手指往上移出 EYE_HOLD_CANCEL_DISTANCE 就不发。右头一个小麦克风：平时淡的，按着是橙红，移开了变成叉。
	## 这台不能听写（enabled 为假）就只认点一下，不画麦克风。
	signal tapped
	signal held
	signal moved(away: bool)
	signal released(send: bool)

	enum Look { IDLE, HOLDING, AWAY }

	var enabled := false:
		set(on):
			enabled = on
			queue_redraw()
	var _down := false
	var _holding := false
	var _away := false
	var _round := 0  # 第几次按下：到点时只认自己这一次

	func _init() -> void:
		set_anchors_preset(Control.PRESET_FULL_RECT)
		mouse_filter = Control.MOUSE_FILTER_STOP

	func look() -> Look:
		if not _holding:
			return Look.IDLE
		return Look.AWAY if _away else Look.HOLDING

	## 外面叫停（没成、退到后台）：回到平时的样子，不发信号
	func drop() -> void:
		_down = false
		_holding = false
		_away = false
		queue_redraw()

	func _gui_input(event: InputEvent) -> void:
		if event is InputEventMouseButton and event.button_index == MOUSE_BUTTON_LEFT:
			accept_event()
			if event.pressed:
				_down = true
				_round += 1
				if enabled:
					get_tree().create_timer(UiStyle.EYE_HOLD_SECONDS).timeout.connect(_on_long.bind(_round))
			elif _down:
				_down = false
				if not _holding:
					tapped.emit()
					return
				var send := not _away
				_holding = false
				_away = false
				queue_redraw()
				released.emit(send)
		elif event is InputEventMouseMotion and _holding:
			var away: bool = event.position.y < -UiStyle.EYE_HOLD_CANCEL_DISTANCE
			if away != _away:
				_away = away
				queue_redraw()
				moved.emit(away)

	func _on_long(which: int) -> void:
		if not _down or which != _round or _holding:
			return
		_holding = true
		queue_redraw()
		held.emit()

	func _draw() -> void:
		if not enabled:
			return
		var at := Vector2(size.x - UiStyle.EYE_FIELD_PADDING - UiStyle.EYE_HOLD_GLYPH, size.y / 2.0)
		match look():
			Look.HOLDING:
				EyeIcons.draw(self, EyeIcons.Glyph.MIC, at, UiStyle.EYE_HOLD_GLYPH, UiStyle.EYE_COLOR_HOT, UiStyle.EYE_STROKE)
			Look.AWAY:
				EyeIcons.draw(self, EyeIcons.Glyph.CLOSE, at, UiStyle.EYE_HOLD_GLYPH, UiStyle.EYE_COLOR_BAD_INK, UiStyle.EYE_STROKE)
			_:
				EyeIcons.draw(self, EyeIcons.Glyph.MIC, at, UiStyle.EYE_HOLD_GLYPH, UiStyle.EYE_COLOR_DIM, UiStyle.EYE_STROKE)


func _ready() -> void:
	set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	add_child(EyeBackdrop.new())
	var frame := MarginContainer.new()
	_frame = frame
	frame.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	for edge in ["margin_left", "margin_top", "margin_right", "margin_bottom"]:
		frame.add_theme_constant_override(edge, UiStyle.EYE_MARGIN)
	add_child(frame)

	_tall_root = _shelf(VBoxContainer.new(), frame, UiStyle.EYE_MARGIN)
	_tall_card = Paper.Sheet.new()
	_tall_root.add_child(_tall_card)
	_tall_row = _shelf(HBoxContainer.new(), _tall_card, UiStyle.EYE_CARD_PADDING)
	_wide_root = _shelf(HBoxContainer.new(), frame, UiStyle.EYE_MARGIN)
	_wide_left = _shelf(VBoxContainer.new(), _wide_root, UiStyle.EYE_MARGIN)
	_wide_stage_card = Paper.Sheet.new()
	_wide_stage_card.size_flags_vertical = Control.SIZE_EXPAND_FILL
	_wide_left.add_child(_wide_stage_card)
	_wide_card = Paper.Sheet.new(Vector2(UiStyle.EYE_GAP, UiStyle.EYE_GAP))
	_wide_left.add_child(_wide_card)

	_build_stage()
	_build_side()
	_build_strip()
	_build_talk()
	_build_mini()
	_arrange(size.x > size.y)
	resized.connect(_fit)
	_fit()


## 一个只管排队的架子
func _shelf(box: BoxContainer, parent: Control, gap: int) -> BoxContainer:
	box.add_theme_constant_override("separation", gap)
	parent.add_child(box)
	return box


## 把三块摆成竖着的 / 横着的样子
func _arrange(wide: bool) -> void:
	_wide = wide
	for block: Control in [_stage, _side, _talk]:
		if block.get_parent() != null:
			block.get_parent().remove_child(block)
	_side.vertical = not wide
	if wide:
		_wide_stage_card.add_child(_stage)
		_wide_card.add_child(_side)
		_wide_root.add_child(_talk)
	else:
		_tall_row.add_child(_stage)
		_tall_row.add_child(_side)
		_tall_root.add_child(_talk)
	_stage.size_flags_vertical = Control.SIZE_EXPAND_FILL
	_wide_root.visible = wide
	_tall_root.visible = not wide
	_place()
	_show_fold()


## 操作那一块里的东西按横着 / 竖着摆：
## - 竖着：画面开关一整行；下面麦克风、她的声音并排；再下面返回、熄屏并排。
## - 横着：返回、画面开关、麦克风、她的声音、空着、熄屏排成一行。
func _place() -> void:
	for part: Control in [_switch, _mic, _speaker, _back, _moon, _row1, _row2, _gap]:
		if part.get_parent() != null:
			part.get_parent().remove_child(part)
	var fill := Control.SIZE_FILL
	var spread := Control.SIZE_EXPAND_FILL
	# 另一种方向才用的容器也挂在它那一层，离开面对面时随页面一起释放。
	if _wide:
		_tall_row.add_child(_row1)
		_tall_row.add_child(_row2)
		_switch.size_flags_horizontal = fill
		_switch.custom_minimum_size = Vector2(UiStyle.EYE_SWITCH_WIDE, UiStyle.EYE_WIDE_STRIP)
		for b: TileButton in [_back, _mic, _speaker, _moon]:
			b.size_flags_horizontal = fill
			b.size_flags_vertical = fill
			b.custom_minimum_size = Vector2(UiStyle.EYE_GEAR_WIDTH, UiStyle.EYE_WIDE_STRIP)
		for part: Control in [_back, _switch, _mic, _speaker, _gap, _moon]:
			_side.add_child(part)
		return
	_wide_card.add_child(_gap)
	_switch.size_flags_horizontal = spread
	_switch.custom_minimum_size = Vector2(UiStyle.EYE_TILE_MIN.x, UiStyle.EYE_SWITCH_HEIGHT)
	for b: TileButton in [_mic, _speaker, _back, _moon]:
		b.size_flags_horizontal = spread
		b.size_flags_vertical = fill
		b.custom_minimum_size = Vector2(UiStyle.EYE_TILE_MIN.x, UiStyle.EYE_PAIR_HEIGHT)
	_row1.add_child(_mic)
	_row1.add_child(_speaker)
	for b in [_back, _moon]:
		_row2.add_child(b)
	_side.add_child(_switch)
	_side.add_child(_row1)
	_side.add_child(_row2)


## 画面的宽比高；没画面时按竖着的相机算
func _preview_aspect() -> float:
	var picture := _preview.texture
	if picture == null or picture.get_height() <= 0:
		return UiStyle.EYE_PREVIEW_ASPECT
	return float(picture.get_width()) / picture.get_height()


## 预览占多大。竖着：卡片占屏高的固定一份，预览按画面的比例贴着左边（最宽到屏宽的一份）；
## 横着：左边那一列的宽度按画面的比例给（在屏宽的两份之间），高度是除去底下那条卡片、预览那张卡片的边剩下的
func _fit() -> void:
	if _compact:
		return
	if (size.x > size.y) != _wide:
		_arrange(size.x > size.y)
	_aspect = _preview_aspect()
	if _wide:
		var edge := UiStyle.EYE_CARD_PADDING * 2.0
		var room := size.y - UiStyle.EYE_MARGIN * 3.0 - _wide_card.get_combined_minimum_size().y - edge - UiStyle.EYE_LIP
		_stage.custom_minimum_size = Vector2.ZERO
		_wide_left.custom_minimum_size.x = roundf(clampf(room * _aspect + edge,
			size.x * UiStyle.EYE_WIDE_PREVIEW_MIN_RATIO, size.x * UiStyle.EYE_WIDE_PREVIEW_MAX_RATIO))
	else:
		var tall := roundf(size.y * UiStyle.EYE_STAGE_RATIO)
		var inner := tall - UiStyle.EYE_CARD_PADDING * 2.0 - UiStyle.EYE_LIP
		_tall_card.custom_minimum_size.y = tall
		_stage.custom_minimum_size = Vector2(roundf(minf(inner * _aspect, size.x * UiStyle.EYE_PREVIEW_MAX_RATIO)), 0.0)


func _process(_delta: float) -> void:
	if _preview_aspect() != _aspect:  # 转了 90°、换了摄像头：画面的比例变了
		_fit()
	var keyboard := fake_keyboard if fake_keyboard >= 0 else EyeKeyboard.height(get_window())
	var typing := keyboard > 0 and (fake_keyboard >= 0 or _field.has_focus())
	# 键盘起来、收下去：卡片收成一条，输入条跟着往上让。键盘是一点点升起来的，高度每变一次都要跟
	# （11-21 以前只在"在不在打字"变的那一下跟一次，让出来的是刚冒头时那一点点高，输入条被键盘盖住）
	if typing != _typing or keyboard != _keyboard:
		_keyboard = keyboard
		_typing = typing
		_show_fold()
	_pad.visible = not _typing  # 打字时输入框照常用（点哪儿光标到哪儿）
	if _knock_text != "" and Time.get_ticks_msec() >= _knock_until:
		_knock_text = ""
		_show_chip()


# ---- 搭界面 ----

## 预览：一个圆角的窗，里面是画面；上面盖一层线和标记。点一下换前后摄
func _build_stage() -> void:
	_stage = Control.new()
	_stage.gui_input.connect(func(event: InputEvent) -> void:  # 点一下预览：换前后摄
		if event is InputEventMouseButton and event.button_index == MOUSE_BUTTON_LEFT and not event.pressed \
				and _preview.texture != null and not _compact:
			flip_pressed.emit())
	var window := Panel.new()  # 画面按它的圆角裁
	window.clip_children = CanvasItem.CLIP_CHILDREN_AND_DRAW
	window.add_theme_stylebox_override("panel",
		Paper.box(UiStyle.EYE_COLOR_PREVIEW_OFF, Color.TRANSPARENT, [UiStyle.EYE_PREVIEW_RADIUS]))
	window.set_anchors_preset(Control.PRESET_FULL_RECT)
	window.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_stage.add_child(window)
	_preview = TextureRect.new()
	_preview.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
	_preview.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_CENTERED  # 她看到的整张都在，不裁
	_preview.set_anchors_preset(Control.PRESET_FULL_RECT)
	_preview.mouse_filter = Control.MOUSE_FILTER_IGNORE
	window.add_child(_preview)
	_veil = Control.new()
	_veil.set_anchors_preset(Control.PRESET_FULL_RECT)
	_veil.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_veil.draw.connect(_draw_veil)
	_stage.add_child(_veil)


## 操作那一块：他那头的开关，返回、熄屏
func _build_side() -> void:
	_side = BoxContainer.new()
	_side.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_side.add_theme_constant_override("separation", UiStyle.EYE_GAP)
	_row1 = HBoxContainer.new()
	_row1.add_theme_constant_override("separation", UiStyle.EYE_GAP)
	_row2 = HBoxContainer.new()
	_row2.add_theme_constant_override("separation", UiStyle.EYE_GAP)
	_gap = Control.new()
	_gap.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_gap.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_switch = _button(func() -> void: camera_pressed.emit())
	_mic = _button(func() -> void: mic_pressed.emit())
	_speaker = _button(func() -> void: speaker_pressed.emit())
	_back = _button(func() -> void: back_pressed.emit())
	_back.look(EyeIcons.Glyph.BACK, UiStyle.EYE_COLOR_PAPER, UiStyle.EYE_COLOR_INK)
	_moon = _button(func() -> void: rest_pressed.emit())
	_moon.look(EyeIcons.Glyph.MOON, UiStyle.EYE_COLOR_PAPER, UiStyle.EYE_COLOR_INK)


func _button(on_press: Callable) -> TileButton:
	var b := TileButton.new()
	b.pressed.connect(on_press)
	return b


## 没给画面、打字时上面那一条：返回、小预览（给着画面才有）、画面、麦克风、她的声音，最右熄屏（有一样开着才有）
func _build_strip() -> void:
	_strip_card = Paper.Sheet.new(Vector2(UiStyle.EYE_GAP, UiStyle.EYE_GAP))
	var row := HBoxContainer.new()
	row.add_theme_constant_override("separation", UiStyle.EYE_GAP)
	_strip_card.add_child(row)
	_strip_back = _button(func() -> void: back_pressed.emit())
	_strip_back.radius = int(UiStyle.EYE_STRIP_HEIGHT / 2.0)  # 返回是圆的，和开关分得开
	_strip_back.look(EyeIcons.Glyph.BACK, UiStyle.EYE_COLOR_PAPER, UiStyle.EYE_COLOR_INK)
	_strip_prev = MiniPreview.new()
	_strip_cam = _button(func() -> void: camera_pressed.emit())
	_strip_mic = _button(func() -> void: mic_pressed.emit())
	_strip_spk = _button(func() -> void: speaker_pressed.emit())
	var gap := Control.new()
	gap.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	gap.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_strip_moon = _button(func() -> void: rest_pressed.emit())
	_strip_moon.look(EyeIcons.Glyph.MOON, UiStyle.EYE_COLOR_PAPER, UiStyle.EYE_COLOR_INK)
	for b: TileButton in [_strip_back, _strip_cam, _strip_mic, _strip_spk, _strip_moon]:
		b.custom_minimum_size = Vector2(UiStyle.EYE_STRIP_BUTTON, UiStyle.EYE_STRIP_HEIGHT)
		b.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	for part: Control in [_strip_back, _strip_prev, _strip_cam, _strip_mic, _strip_spk, gap, _strip_moon]:
		row.add_child(part)


## 对话那一列：上面那一条（她不在 / 提示）、消息、输入条
func _build_talk() -> void:
	_talk = VBoxContainer.new()
	_talk.add_theme_constant_override("separation", UiStyle.EYE_GAP)
	_talk.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_talk.size_flags_vertical = Control.SIZE_EXPAND_FILL
	_talk.add_child(_strip_card)

	_chip = Paper.Sheet.new(Vector2(UiStyle.EYE_GAP, UiStyle.EYE_GAP / 2.0))
	var chip_row := HBoxContainer.new()
	chip_row.add_theme_constant_override("separation", UiStyle.EYE_GAP)
	_chip.add_child(chip_row)
	var face := EyeMessages.Face.new(load(UiStyle.EYE_AVATAR_TEXTURE) if ResourceLoader.exists(UiStyle.EYE_AVATAR_TEXTURE) else null)
	face.modulate = Color(1, 1, 1, UiStyle.EYE_AWAY_ALPHA)
	face.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	chip_row.add_child(face)
	_chip_label = Label.new()
	_chip_label.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	_chip_label.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_chip_label.add_theme_color_override("font_color", UiStyle.EYE_COLOR_MUTED)
	_chip_label.add_theme_font_size_override("font_size", UiStyle.EYE_FONT_SIZE_SMALL)
	chip_row.add_child(_chip_label)
	_knock = EyeSettingsSheet.gold_button("敲门")
	_knock.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	_knock.pressed.connect(func() -> void: knock_pressed.emit())
	chip_row.add_child(_knock)
	_talk.add_child(_chip)

	messages = EyeMessages.new()
	messages.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	messages.size_flags_vertical = Control.SIZE_EXPAND_FILL
	_talk.add_child(messages)

	_bar = Paper.Sheet.new(Vector2(UiStyle.EYE_GAP / 2.0, UiStyle.EYE_GAP / 2.0))
	var row := HBoxContainer.new()
	row.add_theme_constant_override("separation", UiStyle.EYE_GAP)
	_bar.add_child(row)
	_bar_prev = MiniPreview.new()
	_bar_prev.custom_minimum_size = Vector2(UiStyle.EYE_MINI_PREVIEW.x * 0.85, UiStyle.EYE_INPUT_HEIGHT)
	row.add_child(_bar_prev)
	_bar_cam = _button(func() -> void: camera_pressed.emit())
	_bar_cam.custom_minimum_size = Vector2(UiStyle.EYE_GEAR_WIDTH, UiStyle.EYE_INPUT_HEIGHT)
	row.add_child(_bar_cam)
	_field = LineEdit.new()
	_field.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_field.custom_minimum_size.y = UiStyle.EYE_INPUT_HEIGHT
	_field.max_length = Protocol.SAY_MAX_CHARS
	var normal := Paper.box(UiStyle.EYE_COLOR_FIELD, UiStyle.EYE_COLOR_LIP, [UiStyle.EYE_FIELD_RADIUS]).duplicate() as StyleBoxFlat
	normal.set_content_margin_all(UiStyle.EYE_FIELD_PADDING / 1.5)
	normal.content_margin_right = UiStyle.EYE_FIELD_PADDING * 1.5 + UiStyle.EYE_HOLD_GLYPH * 2.0  # 右头让出小麦克风
	var focus := normal.duplicate() as StyleBoxFlat
	focus.border_color = UiStyle.EYE_COLOR_HOT
	var holding := normal.duplicate() as StyleBoxFlat  # 按着说：橙红的边、他的话那种米黄
	holding.border_color = UiStyle.EYE_COLOR_HOT
	holding.bg_color = UiStyle.EYE_COLOR_HIS
	var away := normal.duplicate() as StyleBoxFlat  # 手指移开了：不发
	away.border_color = UiStyle.EYE_COLOR_BAD_INK
	away.bg_color = UiStyle.EYE_COLOR_BAD_FILL
	_field_looks = {HoldPad.Look.IDLE: normal, HoldPad.Look.HOLDING: holding, HoldPad.Look.AWAY: away}
	_field.add_theme_stylebox_override("normal", normal)
	_field.add_theme_stylebox_override("focus", focus)
	_field.add_theme_color_override("font_color", UiStyle.EYE_COLOR_INK)
	_field.add_theme_color_override("caret_color", UiStyle.EYE_COLOR_HOT)
	_field.text_submitted.connect(func(_text: String) -> void: _submit())
	row.add_child(_field)
	_pad = HoldPad.new()
	_field.add_child(_pad)
	_pad.tapped.connect(_focus_field)
	_pad.held.connect(func() -> void:
		_before = _field.text
		_show_hold()
		hold_started.emit())
	_pad.moved.connect(func(_away: bool) -> void: _show_hold())
	_pad.released.connect(func(send: bool) -> void:
		_show_hold()
		hold_ended.emit(send))
	_send = _button(_submit)
	_send.custom_minimum_size = Vector2(UiStyle.EYE_SEND_WIDTH, UiStyle.EYE_INPUT_HEIGHT)
	_send.look(EyeIcons.Glyph.SEND, UiStyle.EYE_COLOR_GOLD, UiStyle.EYE_COLOR_INK, UiStyle.EYE_COLOR_LINE, UiStyle.EYE_COLOR_GOLD_DEEP)
	row.add_child(_send)
	_talk.add_child(_bar)
	_show_chip()


## 点了发送（或者键盘上的确定）：空的不发
func _submit() -> void:
	var text := _field.text.strip_edges()
	if text == "":
		return
	_field.clear()
	typed.emit(text)


## 点了一下输入框：打字。焦点还在、键盘被收起来过的，放掉再拿一次，键盘才会再出来
func _focus_field() -> void:
	if _field.has_focus():
		_field.release_focus()
	_field.grab_focus()
	_field.caret_column = _field.text.length()


## 这台能不能按住说话（有没有系统的听写）
func set_can_hold(on: bool) -> void:
	_pad.enabled = on


## 输入框照按住说话现在的情形换样子
func _show_hold() -> void:
	var look := _pad.look()
	_field.add_theme_stylebox_override("normal", _field_looks[look])
	_field.add_theme_color_override("font_color", UiStyle.EYE_COLOR_DIM if look == HoldPad.Look.AWAY else UiStyle.EYE_COLOR_INK)


## 按着说话时听出来的（到现在为止的整句）：接在原来打好的字后面，显示在输入框里
func show_heard(text: String) -> void:
	_field.text = _before + text
	_field.caret_column = _field.text.length()


## 按住说话这一次结束了：交回整句（原来打好的字加 text）。keep 为真时整句留在输入框里（没发成、不发：他还能改、能点发送），
## 为假时清空（发出去了）
func close_hold(text: String, keep: bool) -> String:
	var full := (_before + text).strip_edges()
	_before = ""
	_pad.drop()
	_show_hold()
	_field.text = full if keep else ""
	_field.caret_column = _field.text.length()
	return full


## 上面是展开的卡片还是收成一条：没给画面、打字时收成一条。横着打字时那一条也不要了，小预览和画面开关挪进输入条
func _show_fold() -> void:
	var folded := not _giving or _typing
	var in_bar := _typing and _wide
	_tall_card.visible = not folded
	_wide_left.visible = not folded
	_strip_card.visible = folded and not in_bar
	_strip_prev.visible = _giving
	_strip_moon.visible = _any_on
	_bar_prev.visible = in_bar and _giving
	_bar_cam.visible = in_bar
	_frame.add_theme_constant_override("margin_bottom", UiStyle.EYE_MARGIN + (_keyboard if _typing else 0))


## 小窗的样子：预览铺满（平时摆在卡片里的那一块挪过来）
func _build_mini() -> void:
	_mini = Control.new()
	_mini.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	_mini.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_mini.visible = false
	add_child(_mini)


## 缩成小窗 / 回到整屏
func set_compact(on: bool) -> void:
	if on == _compact:
		return
	_compact = on
	_frame.visible = not on
	_mini.visible = on
	if on:
		_stage.get_parent().remove_child(_stage)
		_mini.add_child(_stage)
		_stage.custom_minimum_size = Vector2.ZERO
		_stage.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	else:
		_arrange(size.x > size.y)
		_fit()
	_veil.queue_redraw()


# ---- 喂状态 ----

## 这台的情形和他那头的开关。detail：FAILED 时是没开成的原因。giving / mic_on / voice_on 是他那头的三个开关
## （给不给画面、开没开麦克风、放不放她的声音）；preview 是相机的画面（没有是 null）；mirrored 是预览左右反过来画（前摄）
func show_state(status: Status, detail: String, giving: bool, mic_on: bool, voice_on: bool,
		preview: Texture2D, mirrored := false) -> void:
	_status = status
	_preview.texture = preview
	_mirrored = mirrored
	# 前摄的预览像照镜子：不镜像的话，手机转过去、界面还没跟着转的那一下，画面是倒的
	# （手机往一头转，前摄画面里的人往另一头转，叠起来 180°）。只是预览这样画，送给她的不镜像
	_preview.flip_h = mirrored
	for mini: MiniPreview in [_strip_prev, _bar_prev]:
		mini.show_picture(preview, mirrored)
	_hint = detail if status == Status.FAILED else HINT_TEXT.get(status, "")
	_switch_look([_switch, _strip_cam, _bar_cam], giving, EyeIcons.Glyph.CAMERA, EyeIcons.Glyph.CAMERA_OFF)
	_switch_look([_mic, _strip_mic], mic_on, EyeIcons.Glyph.MIC, EyeIcons.Glyph.MIC_OFF)
	_mic_on = mic_on
	if not mic_on:
		for b: TileButton in [_mic, _strip_mic]:
			b.clear_level()
	_switch_look([_speaker, _strip_spk], voice_on, EyeIcons.Glyph.SPEAKER, EyeIcons.Glyph.SPEAKER_OFF)
	_giving = giving
	_any_on = giving or mic_on or voice_on
	_show_fold()
	_show_chip()
	_veil.queue_redraw()


# ---- 他那头的输入状态（只用图形，11-22） ----

## 麦克风这一小块的音量（0～1）：开着麦克风时按钮里的小条跟着跳
func show_level(level: float) -> void:
	for b: TileButton in [_mic, _strip_mic]:
		if _mic_on:
			b.set_level(level)


## 正在录一段：麦克风按钮角上一个红点（他停下以后还亮着，等静够了才切）
func show_recording(on: bool) -> void:
	for b: TileButton in [_mic, _strip_mic]:
		b.set_recording(on and _mic_on)


## 还有几段话在路上（切下来了、还没到她那儿）：麦克风按钮角上挂几个白点
func show_pending(count: int) -> void:
	for b: TileButton in [_mic, _strip_mic]:
		b.set_dots(count)


## 有一段没送成：麦克风按钮角上一个叉闪一下
func show_lost() -> void:
	for b: TileButton in [_mic, _strip_mic]:
		b.blink_bad()


## 送出了一张画面：预览的金边和一只小纸飞机闪一下
func show_sent() -> void:
	if _sent_tween != null:
		_sent_tween.kill()
	_sent_tween = create_tween()
	_sent_tween.tween_method(func(v: float) -> void:
		_sent = v
		_redraw_marks(), 1.0, 0.0, UiStyle.EYE_SENT_SECONDS)


## 她看到了：角上的星蹦一下
func show_seen() -> void:
	if _seen_tween != null:
		_seen_tween.kill()
	_seen_tween = create_tween()
	_seen_tween.tween_method(func(v: float) -> void:
		_pop = v
		_redraw_marks(), 1.0, 0.0, UiStyle.EYE_SEEN_SECONDS)


## 有一张画面排着、等她看完上一张：预览角上挂一个白点
func show_waiting(on: bool) -> void:
	_waiting = on
	_redraw_marks()


func _redraw_marks() -> void:
	_veil.queue_redraw()
	for mini: MiniPreview in [_strip_prev, _bar_prev]:
		mini.mark(_sent, _pop, _waiting)


## 一个开关的样子：开着是金色的，关着是白纸上一个划掉的淡图标
func _switch_look(buttons: Array, on: bool, glyph: EyeIcons.Glyph, glyph_off: EyeIcons.Glyph) -> void:
	for b: TileButton in buttons:
		if on:
			b.look(glyph, UiStyle.EYE_COLOR_GOLD, UiStyle.EYE_COLOR_INK, UiStyle.EYE_COLOR_LINE, UiStyle.EYE_COLOR_GOLD_DEEP)
		else:
			b.look(glyph_off, UiStyle.EYE_COLOR_PAPER, UiStyle.EYE_COLOR_DIM)


## 她那头：在不在这台、开没开着看、开没开着听（通话里收不收画面、声音，不看他给没给）；
## away 是她不在时那一条写的
## （"她不在这儿 · 在刷 B 站"）
func show_her(here: bool, seeing: bool, hearing: bool, away: String) -> void:
	_here = here
	_seeing = seeing and here
	_hearing = hearing and here
	_away_text = away
	for mini: MiniPreview in [_strip_prev, _bar_prev]:
		mini.set_seeing(_seeing)
	messages.set_dim(not here)
	_show_chip()
	_veil.queue_redraw()


## 敲了门 / 敲门有结果了：那一条上写 seconds 秒（空的是不写了，回到"她不在这儿"）
func show_knock(text: String, seconds := UiStyle.KNOCK_RESULT_SECONDS) -> void:
	_knock_text = text
	_knock_until = Time.get_ticks_msec() + int(seconds * 1000.0)
	_show_chip()


## 她框出一块：box 是她看到的那张画面上的左、上、右、下（百分比），停 seconds 秒淡掉
func show_point(box: Array, seconds: float) -> void:
	if box.size() != 4:
		return
	_point = box.map(func(v) -> float: return clampf(float(v), 0.0, 100.0))
	_point_alpha = 1.0
	if _point_tween != null:
		_point_tween.kill()
	_point_tween = create_tween()
	_point_tween.tween_interval(maxf(0.0, seconds - UiStyle.EYE_POINT_FADE_SECONDS))
	_point_tween.tween_method(func(a: float) -> void:
		_point_alpha = a
		_veil.queue_redraw(), 1.0, 0.0, UiStyle.EYE_POINT_FADE_SECONDS)
	_point_tween.tween_callback(func() -> void: _point = [])
	_veil.queue_redraw()


## 上面那一条：提示 > 敲门的结果 > 她不在这儿。没连上时不说她在不在（不知道），只有预览上那个标记
func _show_chip() -> void:
	var text := _hint
	var away := text == "" and not _here and not _status in UNLINKED
	if away:
		text = _knock_text if _knock_text != "" else _away_text
	_chip_label.text = text
	_knock.visible = away and _knock_text == ""
	_chip.visible = text != ""


## 没画面时预览中间画什么
const PLACEHOLDER := {
	Status.REPLACED: EyeIcons.Glyph.LINK_OFF, Status.OFFLINE: EyeIcons.Glyph.LINK_OFF,
	Status.STARTING: EyeIcons.Glyph.DOT, Status.FAILED: EyeIcons.Glyph.CAMERA_OFF, Status.OFF: EyeIcons.Glyph.CAMERA_OFF,
	Status.READY: EyeIcons.Glyph.CAMERA_OFF,
}
## 没连上的几种情形：有画面时在预览角上打个标记
const UNLINKED := [Status.REPLACED, Status.OFFLINE]
const HINT_TEXT := {
	Status.REPLACED: "这个设备名在别处连上了",
}


## 预览上盖的一层：一圈线；没画面时中间一个图标；她开着看时一圈金边、右上角一颗星；她开着听时左下角一只小耳朵；
## 她框出的那一块；有画面但没连上时左上角一个标记；有画面时右下角一个小的转向标记（点预览能转）
func _draw_veil() -> void:
	var rect := Rect2(Vector2.ZERO, _veil.size)
	var radius := UiStyle.EYE_PREVIEW_RADIUS
	if _preview.texture == null:
		EyeIcons.draw(_veil, PLACEHOLDER[_status], rect.get_center(), UiStyle.EYE_PLACEHOLDER,
			UiStyle.EYE_COLOR_PREVIEW_ICON, UiStyle.EYE_STROKE * 1.5)
	if not _point.is_empty() and _preview.texture != null:
		_draw_point()
	if _seeing:
		_veil.draw_style_box(Paper.box(Color.TRANSPARENT, UiStyle.EYE_COLOR_GOLD, [radius],
			int(UiStyle.EYE_FRAME_WIDTH) + UiStyle.EYE_LINE), rect)
	if _sent > 0.0:  # 刚送出一张：金边加厚闪一下
		_sent_style.border_color.a = _sent
		_veil.draw_style_box(_sent_style, rect)
	_veil.draw_style_box(Paper.box(Color.TRANSPARENT, UiStyle.EYE_COLOR_LINE, [radius]), rect)
	if _seeing:
		# 平时那颗星骑在预览的角上、探出去一点；小窗里探出去就被窗口切掉了，收进来
		var corner := Vector2(rect.end.x - 2.0, 2.0)
		if _compact:
			corner += Vector2(-UiStyle.EYE_STAR, UiStyle.EYE_STAR)
		var star := EyeBackdrop.star(corner, UiStyle.EYE_STAR * (1.0 + UiStyle.EYE_SEEN_POP * _pop))  # 她刚看到：蹦一下
		_veil.draw_colored_polygon(star, UiStyle.EYE_COLOR_GOLD)
		star.append(star[0])
		_veil.draw_polyline(star, UiStyle.EYE_COLOR_LINE, UiStyle.EYE_LINE * 0.75, true)
	if _sent > 0.0 or _waiting:  # 左上角：刚送出的小纸飞机（淡掉），或者排着的一张（白点）
		var at := Vector2(4.0, 4.0)
		if _sent > 0.0:
			at += Vector2(UiStyle.EYE_BADGE, UiStyle.EYE_BADGE) * 0.7
			_veil.draw_circle(at, UiStyle.EYE_BADGE * 0.8, Color(UiStyle.EYE_COLOR_GOLD, _sent), true, -1.0, true)
			_veil.draw_arc(at, UiStyle.EYE_BADGE * 0.8, 0.0, TAU, 32, Color(UiStyle.EYE_COLOR_LINE, _sent), UiStyle.EYE_LINE, true)
			EyeIcons.draw(_veil, EyeIcons.Glyph.SEND, at, UiStyle.EYE_BADGE * 0.45, Color(UiStyle.EYE_COLOR_INK, _sent), UiStyle.EYE_STROKE * 0.8)
		else:
			_veil.draw_circle(at, UiStyle.EYE_MARK_DOT, UiStyle.EYE_COLOR_PAPER, true, -1.0, true)
			_veil.draw_arc(at, UiStyle.EYE_MARK_DOT, 0.0, TAU, 20, UiStyle.EYE_COLOR_LINE, UiStyle.EYE_LINE * 0.75, true)
	if _hearing:
		var ear := Vector2(UiStyle.EYE_EAR_BADGE + 6.0, rect.end.y - UiStyle.EYE_EAR_BADGE - 6.0)
		_veil.draw_circle(ear, UiStyle.EYE_EAR_BADGE, UiStyle.EYE_COLOR_GOLD, true, -1.0, true)
		_veil.draw_arc(ear, UiStyle.EYE_EAR_BADGE, 0.0, TAU, 32, UiStyle.EYE_COLOR_LINE, UiStyle.EYE_LINE, true)
		EyeIcons.draw(_veil, EyeIcons.Glyph.EAR, ear, UiStyle.EYE_EAR_BADGE * 0.6, UiStyle.EYE_COLOR_INK, UiStyle.EYE_STROKE)
	if _preview.texture != null and not _compact:
		var flip := rect.end - Vector2(UiStyle.EYE_FLIP_MARK, UiStyle.EYE_FLIP_MARK) - Vector2(5.0, 5.0)
		_veil.draw_circle(flip, UiStyle.EYE_FLIP_MARK, Color(UiStyle.EYE_COLOR_PAPER, 0.8), true, -1.0, true)
		EyeIcons.draw(_veil, EyeIcons.Glyph.FLIP, flip, UiStyle.EYE_FLIP_MARK * 0.6, UiStyle.EYE_COLOR_INK, UiStyle.EYE_STROKE * 0.8)
	if _preview.texture != null and _status in UNLINKED:
		var at := Vector2(UiStyle.EYE_BADGE, UiStyle.EYE_BADGE) + Vector2(4.0, 4.0)
		_veil.draw_circle(at, UiStyle.EYE_BADGE, UiStyle.EYE_COLOR_PAPER, true, -1.0, true)
		_veil.draw_arc(at, UiStyle.EYE_BADGE, 0.0, TAU, 32, UiStyle.EYE_COLOR_HOT, UiStyle.EYE_LINE, true)
		EyeIcons.draw(_veil, EyeIcons.Glyph.LINK_OFF, at, UiStyle.EYE_BADGE * 0.6, UiStyle.EYE_COLOR_HOT, UiStyle.EYE_STROKE)


## 她框出的那一块：按画面在预览里实际摆的位置（等比、居中）换算；前摄的预览是镜像的，框也跟着翻
func _draw_point() -> void:
	var tex := _preview.texture
	var area := _veil.size
	var k := minf(area.x / tex.get_width(), area.y / tex.get_height())
	var shown := Vector2(tex.get_width(), tex.get_height()) * k
	var at := (area - shown) / 2.0
	var left: float = _point[0] / 100.0
	var right: float = _point[2] / 100.0
	if _mirrored:
		var l := left
		left = 1.0 - right
		right = 1.0 - l
	var box := Rect2(at + Vector2(left * shown.x, _point[1] / 100.0 * shown.y),
		Vector2((right - left) * shown.x, (_point[3] - _point[1]) / 100.0 * shown.y))
	var hot := UiStyle.EYE_COLOR_HOT
	_veil.draw_rect(box, Color(hot, UiStyle.EYE_POINT_FILL * _point_alpha))
	_point_style.border_color.a = _point_alpha
	_veil.draw_style_box(_point_style, box)
