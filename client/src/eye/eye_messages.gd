class_name EyeMessages
extends Control
## 手机端主界面里的对话（他的话也在这里）。一条条往下排、贴着底（挨着输入条），能上下滚；人在底上时来了新的跟着滚下去。
## 她的话贴左：前面是她的头像，后面一个贴纸做的气泡（靠头像那个角是尖的）。两种：字；语音（开头一个播放图标和一段波形，
## 点一下重播，正在放的描一圈橙红；带文字版的，字在一道虚线下面，能整个关掉不显示）。
## 她出声说了、他这头关着她的声音的那句只有字，字前面一个划掉的小喇叭。
## 他的话贴右：米黄的纸（靠右下那个角是尖的）；对着麦克风说、判成对她说的那句字前面一个小麦克风；还没送到身体（没 ack）
## 底下三个点；身体没收（被拒）的前面一个橙红叹号，点一下重发。
## 她不在这台时整列淡下去（set_dim）。还没人说话时中间画一个肉垫。
## 只管画和收手指：语音的声音在 VoiceOut，这里只记它的编号；发、重发经信号交给 eye.gd。不存盘，最多留 EYE_MESSAGES_MAX 条。

signal voice_pressed(id: int)  # 点了一条语音
signal voice_dropped(id: int)  # 太早的一条语音从列表里丢掉了
signal resend(say_id: String, text: String, heard: bool)  # 点了他没送到的那一句（heard：对着麦克风说的，重发照样标）

const NO_VOICE := -1

enum Sent { PENDING, ACKED, FAILED }

var _scroll: ScrollContainer
var _list: VBoxContainer
var _rows: Array[Row] = []
var _playing := NO_VOICE
var _avatar: Texture2D


class Row:
	var his := false  # 他的话
	var heard := false  # 他对着麦克风说的
	var muted := false  # 她出声说了、他这头关着她的声音（只出了字）
	var say_id := ""  # 他的话的编号（say 的 id）
	var sent := Sent.PENDING
	var voice := NO_VOICE  # 语音的编号；只有字的是 NO_VOICE
	var text := ""
	var line: HBoxContainer  # 头像（或叹号）和气泡这一行
	var bubble: Paper.Sheet
	var icon: EyeIcons.Icon  # 语音那条开头的图标；他对着麦克风说的那句字前面的小麦克风；只出了字的那句前面的小喇叭
	var wave: Wave
	var rule: Control  # 语音和文字版之间那道虚线
	var label: Label  # 字；没有字的语音是 null
	var dots: Control  # 他的话底下"还没送到"的三个点
	var fail: Control  # 他的话前面"没送到"的叹号
	var press := Vector2.INF  # 手指按下的位置（没按着是 INF）


class Face extends Control:
	## 她的头像：一张圆的图，外面一圈线
	var picture: Texture2D

	func _init(texture: Texture2D) -> void:
		picture = texture
		custom_minimum_size = Vector2(UiStyle.EYE_AVATAR, UiStyle.EYE_AVATAR)
		size_flags_vertical = Control.SIZE_SHRINK_END
		mouse_filter = Control.MOUSE_FILTER_IGNORE

	func _draw() -> void:
		var r := minf(size.x, size.y) / 2.0
		if picture != null:
			draw_texture_rect(picture, Rect2(size / 2.0 - Vector2(r, r), Vector2(r, r) * 2.0), false)
		else:
			draw_circle(size / 2.0, r, UiStyle.EYE_COLOR_GOLD, true, -1.0, true)
		draw_arc(size / 2.0, r - UiStyle.EYE_LINE / 2.0, 0.0, TAU, 48, UiStyle.EYE_COLOR_LINE, UiStyle.EYE_LINE, true)


class Wave extends Control:
	## 一条语音的波形：几根高高低低的小竖条（高低按编号定，同一条每次画出来一样）
	var color := UiStyle.EYE_COLOR_WAVE_IDLE
	var heights := PackedFloat32Array()

	func _init(seed_: int) -> void:
		var rng := RandomNumberGenerator.new()
		rng.seed = seed_ + 7
		for k in UiStyle.EYE_WAVE_BARS:
			heights.append(rng.randf_range(0.3, 1.0))
		custom_minimum_size = Vector2(UiStyle.EYE_WAVE_WIDTH, UiStyle.EYE_WAVE_BAR.y)
		size_flags_horizontal = Control.SIZE_EXPAND_FILL
		mouse_filter = Control.MOUSE_FILTER_IGNORE

	func paint(ink: Color) -> void:
		color = ink
		queue_redraw()

	func _draw() -> void:
		var step := size.x / heights.size()
		for k in heights.size():
			var tall := UiStyle.EYE_WAVE_BAR.y * heights[k]
			var x := step * (k + 0.5)
			draw_line(Vector2(x, (size.y - tall) / 2.0), Vector2(x, (size.y + tall) / 2.0), color, UiStyle.EYE_WAVE_BAR.x, true)


class Dots extends Control:
	## 他那句还没送到身体：三个小点
	func _init() -> void:
		custom_minimum_size = Vector2(UiStyle.EYE_PENDING_DOT * 8.0, UiStyle.EYE_PENDING_DOT * 2.5)
		size_flags_horizontal = Control.SIZE_SHRINK_END
		mouse_filter = Control.MOUSE_FILTER_IGNORE

	func _draw() -> void:
		var r := UiStyle.EYE_PENDING_DOT
		for k in 3:
			draw_circle(Vector2(size.x - r - k * r * 2.6, size.y / 2.0), r, UiStyle.EYE_COLOR_DIM, true, -1.0, true)


class Fail extends Control:
	## 他那句没送到：一个橙红的圆，里面一个叹号（点它重发，点的是整行）
	func _init() -> void:
		custom_minimum_size = Vector2(UiStyle.EYE_FAIL_MARK, UiStyle.EYE_FAIL_MARK) * 2.0
		size_flags_vertical = Control.SIZE_SHRINK_CENTER
		mouse_filter = Control.MOUSE_FILTER_IGNORE

	func _draw() -> void:
		var c := size / 2.0
		var r := UiStyle.EYE_FAIL_MARK
		draw_circle(c, r, UiStyle.EYE_COLOR_HOT, true, -1.0, true)
		draw_line(c + Vector2(0, -r * 0.5), c + Vector2(0, r * 0.12), UiStyle.EYE_COLOR_PAPER, UiStyle.EYE_STROKE * 1.2, true)
		draw_circle(c + Vector2(0, r * 0.45), UiStyle.EYE_STROKE * 0.7, UiStyle.EYE_COLOR_PAPER, true, -1.0, true)


func _ready() -> void:
	if ResourceLoader.exists(UiStyle.EYE_AVATAR_TEXTURE):
		_avatar = load(UiStyle.EYE_AVATAR_TEXTURE)
	_scroll = ScrollContainer.new()
	_scroll.set_anchors_preset(Control.PRESET_FULL_RECT)
	_scroll.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
	_scroll.vertical_scroll_mode = ScrollContainer.SCROLL_MODE_SHOW_NEVER  # 用手指拖着滚，不露滚动条
	add_child(_scroll)
	_list = VBoxContainer.new()
	_list.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_list.size_flags_vertical = Control.SIZE_EXPAND_FILL  # 没几条时撑满这一段、贴着底排（和聊天软件一样挨着输入条）
	_list.alignment = BoxContainer.ALIGNMENT_END
	_list.add_theme_constant_override("separation", UiStyle.EYE_MESSAGE_GAP)
	_scroll.add_child(_list)
	resized.connect(_fit)


func count() -> int:
	return _rows.size()


## 她说了一句（字）。muted：她出声说了、他这头关着她的声音，只出了字
func add_text(text: String, muted := false) -> void:
	_add(_her_row(NO_VOICE, text, muted))


## 她的一条语音：id 是 VoiceOut 给的编号，text 是文字版（可以空）
func add_voice(id: int, text: String, _seconds: float) -> void:
	_add(_her_row(id, text))


## 他说了一句：say_id 是 say 的编号（ack 回来时对上）；heard 是对着麦克风说、判成对她说的
func add_his(say_id: String, text: String, heard := false) -> void:
	var row := Row.new()
	row.his = true
	row.heard = heard
	row.say_id = say_id
	row.text = text
	row.line = HBoxContainer.new()
	row.line.alignment = BoxContainer.ALIGNMENT_END
	row.line.add_theme_constant_override("separation", UiStyle.EYE_GAP)
	row.line.mouse_filter = Control.MOUSE_FILTER_PASS
	row.fail = Fail.new()
	row.fail.visible = false
	row.line.add_child(row.fail)
	var col := VBoxContainer.new()
	col.add_theme_constant_override("separation", UiStyle.EYE_GAP / 2)
	col.mouse_filter = Control.MOUSE_FILTER_PASS
	row.line.add_child(col)
	row.bubble = _sheet(UiStyle.EYE_COLOR_HEARD if heard else UiStyle.EYE_COLOR_HIS, UiStyle.EYE_COLOR_HIS_LINE,
		UiStyle.EYE_COLOR_HIS_LIP, [UiStyle.EYE_BUBBLE_RADIUS, UiStyle.EYE_BUBBLE_RADIUS, UiStyle.EYE_BUBBLE_TAIL_RADIUS,
			UiStyle.EYE_BUBBLE_RADIUS])
	row.bubble.size_flags_horizontal = Control.SIZE_SHRINK_END
	col.add_child(row.bubble)
	var box := HBoxContainer.new()
	box.add_theme_constant_override("separation", UiStyle.EYE_GAP / 2)
	box.mouse_filter = Control.MOUSE_FILTER_IGNORE
	row.bubble.add_child(box)
	if heard:  # 对着麦克风说的：字前面一个小麦克风（折成几行时在左上角）
		row.icon = EyeIcons.Icon.new(EyeIcons.Glyph.MIC, UiStyle.EYE_HEARD_ICON, UiStyle.EYE_COLOR_MUTED)
		row.icon.size_flags_vertical = Control.SIZE_SHRINK_BEGIN  # 和第一行字一样高（_measure 里定）、画在中间
		box.add_child(row.icon)
	row.label = _label(text)
	box.add_child(row.label)
	row.dots = Dots.new()
	col.add_child(row.dots)
	row.line.gui_input.connect(_on_his_input.bind(row))
	_add(row)


## 他那句身体收下了（ack）
func his_acked(say_id: String) -> void:
	var row := _his(say_id)
	if row != null:
		_set_sent(row, Sent.ACKED)


## 他那句身体没收（被拒）：前面一个叹号，点一下重发
func his_failed(say_id: String) -> void:
	var row := _his(say_id)
	if row != null:
		_set_sent(row, Sent.FAILED)


## 他那句重发了：换成新的编号，又在等送到
func his_resent(old_id: String, new_id: String) -> void:
	var row := _his(old_id)
	if row != null:
		row.say_id = new_id
		_set_sent(row, Sent.PENDING)


## 她不在这台：整列淡下去
func set_dim(on: bool) -> void:
	_list.modulate.a = UiStyle.EYE_AWAY_ALPHA if on else 1.0


## 现在在放哪条语音（没在放是 VoiceOut.NONE）：那条亮起来
func set_playing(id: int) -> void:
	_playing = id
	for row in _rows:
		_paint(row)


func _her_row(voice: int, text: String, muted := false) -> Row:
	var row := Row.new()
	row.voice = voice
	row.muted = muted and voice == NO_VOICE
	row.text = text
	row.line = HBoxContainer.new()
	row.line.add_theme_constant_override("separation", UiStyle.EYE_GAP)
	row.line.mouse_filter = Control.MOUSE_FILTER_PASS  # 不拦：在这一行上拖也能滚
	row.line.add_child(Face.new(_avatar))
	row.bubble = _sheet(UiStyle.EYE_COLOR_PAPER, UiStyle.EYE_COLOR_LINE, UiStyle.EYE_COLOR_SHADE,
		[UiStyle.EYE_BUBBLE_RADIUS, UiStyle.EYE_BUBBLE_RADIUS, UiStyle.EYE_BUBBLE_RADIUS, UiStyle.EYE_BUBBLE_TAIL_RADIUS])
	row.bubble.size_flags_horizontal = Control.SIZE_SHRINK_BEGIN
	row.line.add_child(row.bubble)
	var box := VBoxContainer.new()
	box.add_theme_constant_override("separation", UiStyle.EYE_GAP / 2)
	box.mouse_filter = Control.MOUSE_FILTER_IGNORE
	row.bubble.add_child(box)
	if voice != NO_VOICE:
		var head := HBoxContainer.new()
		head.add_theme_constant_override("separation", UiStyle.EYE_GAP)
		head.mouse_filter = Control.MOUSE_FILTER_IGNORE
		row.icon = EyeIcons.Icon.new(EyeIcons.Glyph.PLAY, UiStyle.EYE_VOICE_ICON, UiStyle.EYE_COLOR_INK)
		head.add_child(row.icon)
		row.wave = Wave.new(voice)
		head.add_child(row.wave)
		box.add_child(head)
		row.bubble.gui_input.connect(_on_bubble_input.bind(row))
	if text != "":
		if voice != NO_VOICE:
			var rule := Control.new()
			rule.custom_minimum_size.y = UiStyle.EYE_LINE
			rule.mouse_filter = Control.MOUSE_FILTER_IGNORE
			rule.draw.connect(func() -> void:
				rule.draw_dashed_line(Vector2(0.0, rule.size.y / 2.0), Vector2(rule.size.x, rule.size.y / 2.0),
					UiStyle.EYE_COLOR_RULE, UiStyle.EYE_LINE, UiStyle.EYE_GAP / 2.0))
			box.add_child(rule)
			row.rule = rule
		row.label = _label(text)
		if row.muted:  # 字前面一个划掉的小喇叭（折成几行时在左上角）
			var line := HBoxContainer.new()
			line.add_theme_constant_override("separation", UiStyle.EYE_GAP / 2)
			line.mouse_filter = Control.MOUSE_FILTER_IGNORE
			row.icon = EyeIcons.Icon.new(EyeIcons.Glyph.SPEAKER_OFF, UiStyle.EYE_HEARD_ICON, UiStyle.EYE_COLOR_MUTED)
			row.icon.size_flags_vertical = Control.SIZE_SHRINK_BEGIN
			line.add_child(row.icon)
			line.add_child(row.label)
			box.add_child(line)
		else:
			box.add_child(row.label)
	return row


func _sheet(fill: Color, line: Color, lip_color: Color, radius: Array) -> Paper.Sheet:
	var sheet := Paper.Sheet.new()
	sheet.fill = fill
	sheet.line = line
	sheet.lip_color = lip_color
	sheet.lip = UiStyle.EYE_BUBBLE_LIP
	sheet.pad(UiStyle.EYE_BUBBLE_PAD)
	sheet.radius = radius
	sheet.mouse_filter = Control.MOUSE_FILTER_PASS
	return sheet


func _label(text: String) -> Label:
	var label := Label.new()
	label.text = text
	label.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART  # 按断行规矩折（标点不掉到行首）；一个词放不下才硬断
	label.add_theme_color_override("font_color", UiStyle.EYE_COLOR_INK)
	return label


func _add(row: Row) -> void:
	var follow := _at_bottom()
	_rows.append(row)
	_list.add_child(row.line)
	_measure(row)
	_paint(row)
	while _rows.size() > UiStyle.EYE_MESSAGES_MAX:
		var old: Row = _rows.pop_front()
		old.line.queue_free()
		if old.voice != NO_VOICE:
			voice_dropped.emit(old.voice)
	queue_redraw()
	if follow:
		_to_bottom()


func _his(say_id: String) -> Row:
	for row in _rows:
		if row.his and row.say_id == say_id:
			return row
	return null


func _set_sent(row: Row, sent: Sent) -> void:
	row.sent = sent
	row.dots.visible = sent == Sent.PENDING
	row.fail.visible = sent == Sent.FAILED


## 一条的字多宽：一行放得下就贴着字，放不下就到最宽、往下折
func _measure(row: Row) -> void:
	if row.label == null:
		return
	var room := size.x - UiStyle.EYE_AVATAR - UiStyle.EYE_GAP
	var widest := room * UiStyle.EYE_MESSAGE_WIDTH_RATIO - UiStyle.EYE_BUBBLE_PAD.x * 2.0
	if row.heard or row.muted:
		widest -= UiStyle.EYE_HEARD_ICON + UiStyle.EYE_GAP / 2.0
	var font := row.label.get_theme_default_font()
	if row.heard or row.muted:
		row.icon.custom_minimum_size.y = font.get_height(row.label.get_theme_default_font_size())
	var natural := font.get_multiline_string_size(row.text, HORIZONTAL_ALIGNMENT_LEFT, -1,
		row.label.get_theme_default_font_size()).x + UiStyle.BUBBLE_TEXT_SLACK
	row.label.custom_minimum_size.x = maxf(1.0, minf(natural, widest))


## 这一段的大小变了（手机横过来 / 竖回去）：每条重新量宽，回到最新的一条
func _fit() -> void:
	for row in _rows:
		_measure(row)
	queue_redraw()
	if not _rows.is_empty() and is_inside_tree():
		_to_bottom()


## 语音那条的样子：正在放的图标换成暂停、波形和线变成橙红
func _paint(row: Row) -> void:
	if row.voice == NO_VOICE:
		return
	var on := row.voice == _playing
	row.icon.paint(EyeIcons.Glyph.PAUSE if on else EyeIcons.Glyph.PLAY, UiStyle.EYE_COLOR_HOT if on else UiStyle.EYE_COLOR_INK)
	row.wave.paint(UiStyle.EYE_COLOR_HOT if on else UiStyle.EYE_COLOR_WAVE_IDLE)
	row.bubble.outline(UiStyle.EYE_COLOR_HOT if on else UiStyle.EYE_COLOR_LINE)


## 点一条语音：按下、抬起都在它上面、中间没怎么挪才算（挪了是在滚）
func _on_bubble_input(event: InputEvent, row: Row) -> void:
	if _tapped(event, row):
		voice_pressed.emit(row.voice)


## 点他没送到的那一句：重发
func _on_his_input(event: InputEvent, row: Row) -> void:
	if _tapped(event, row) and row.sent == Sent.FAILED:
		resend.emit(row.say_id, row.text, row.heard)


func _tapped(event: InputEvent, row: Row) -> bool:
	if not (event is InputEventMouseButton and event.button_index == MOUSE_BUTTON_LEFT):
		return false
	if event.pressed:
		row.press = event.global_position
		return false
	var tap := row.press.distance_to(event.global_position) <= UiStyle.EYE_TAP_SLOP
	row.press = Vector2.INF
	return tap


## 还没人说话：中间一个肉垫（一块掌心、四个趾）
func _draw() -> void:
	if not _rows.is_empty():
		return
	var c := size / 2.0
	var s := UiStyle.EYE_PAW
	draw_set_transform(c + Vector2(0.0, s * 0.35), 0.0, Vector2(1.0, 0.82))
	draw_circle(Vector2.ZERO, s, UiStyle.EYE_COLOR_PAW, true, -1.0, true)
	draw_set_transform(Vector2.ZERO)
	for toe: Vector2 in [Vector2(-1.3, -0.55), Vector2(-0.45, -1.2), Vector2(0.45, -1.2), Vector2(1.3, -0.55)]:
		draw_circle(c + toe * s, s * 0.36, UiStyle.EYE_COLOR_PAW, true, -1.0, true)


func _at_bottom() -> bool:
	var bar := _scroll.get_v_scroll_bar()
	return bar.value >= bar.max_value - bar.page - UiStyle.EYE_FOLLOW_SLOP


## 滚到底：新的一条排好版要等一两帧
func _to_bottom() -> void:
	if not is_inside_tree() or not is_instance_valid(_scroll):
		return
	for wait in 2:
		await get_tree().process_frame
		if not is_inside_tree() or not is_instance_valid(_scroll):
			return
	_scroll.scroll_vertical = int(_scroll.get_v_scroll_bar().max_value)
