class_name BubbleStack
extends VBoxContainer
## 她身旁的聊天列（11-07，像微信）：按收到的顺序往下排，最新在最下（贴着输入条）；typing 指示始终在最底。
## 她贴着屏幕上边时整列倒过来（set_flipped）：输入条在上，最新的在最上、贴着它，往下排。
## 样子照 11-26 的设计稿 B：圆体字，深色描边、底下一道厚边，没有尾巴，靠她那个下角收尖（你的话收尖的是外侧）。
## 她的气泡贴着她那边；出声说的那条开头一个播放标和波形，正在放描橙红；他关了"她的声音"时她出声说的
## 只出字、角上一个划掉的小喇叭。你的话也出气泡，贴另一边、浅蓝，还没被 ack 时句尾一个小点；
## 对着麦克风说、判成对她说的那句句首一个小麦克风。每条按字数停留一段时间后淡出（出声说的放完才开始算），超过上限先收最旧的；
## 鼠标停在列上、输入框开着时不走表（set_hold）。没有纸条（客户端只管面对面），历史里的旧纸条照旧标出来。
## 按 ↑ 展开历史（show_history）：身体给的最近私聊，标来源；展开时先藏起眼前这几条，收起后再回来。

enum Kind { HER, NOTE, MINE }

var _bubbles: Array[Control] = []        # 眼前的几条（每条是一行，里面一个气泡）
var _pending: Dictionary = {}            # say 的 id -> 那一行（等 ack）
var _her_on_left := false                # 她在列的左边：她的气泡贴左
var _flipped := false                    # 整列倒过来：最新的在最上（她贴着屏幕上边）
var _hold := false
var _history := ScrollContainer.new()
var _history_box := VBoxContainer.new()
var _history_cap := UiStyle.HISTORY_MAX_HEIGHT
var _typing: Control
var _typing_label: Label
var _typing_dots := 0
var _typing_timer := Timer.new()


func _ready() -> void:
	theme = UiStyle.chat_theme()
	add_theme_constant_override("separation", UiStyle.BUBBLE_SPACING)
	alignment = BoxContainer.ALIGNMENT_END
	mouse_filter = Control.MOUSE_FILTER_IGNORE
	_history.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
	_history.mouse_filter = Control.MOUSE_FILTER_PASS  # 滚轮翻历史
	_history.visible = false
	_history_box.add_theme_constant_override("separation", UiStyle.BUBBLE_SPACING)
	_history_box.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_history_box.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_history.add_child(_history_box)
	add_child(_history)
	_typing_label = _make_label(UiStyle.TEXT_TYPING, UiStyle.TEXT_TYPING + "...")
	_typing = _row(Kind.HER, [_typing_label])
	_typing.visible = false
	add_child(_typing)
	_typing_timer.wait_time = UiStyle.TYPING_DOT_SECONDS
	_typing_timer.timeout.connect(_tick_typing)
	add_child(_typing_timer, false, Node.INTERNAL_MODE_FRONT)


## 她在列的哪一边（列翻到她另一边时跟着变）：她的气泡贴她、收尖的角朝她
func set_side(her_on_left: bool) -> void:
	if her_on_left == _her_on_left:
		return
	_her_on_left = her_on_left
	for row in get_children() + _history_box.get_children():
		if row is HBoxContainer and row.has_meta("kind"):
			_arrange(row)


## 整列倒过来（她贴着屏幕上边，输入条在列的上面）：最新的贴着上沿，往下排；typing 在最上、历史在最下
func set_flipped(on: bool) -> void:
	if on == _flipped:
		return
	_flipped = on
	alignment = BoxContainer.ALIGNMENT_BEGIN if on else BoxContainer.ALIGNMENT_END
	_reverse(self)
	_reverse(_history_box)
	_history.scroll_vertical = 0 if on else int(_history_box.get_combined_minimum_size().y)


func _reverse(box: Container) -> void:
	var kids := box.get_children()
	kids.reverse()
	for i in kids.size():
		box.move_child(kids[i], i)


func set_typing(on: bool) -> void:
	_typing.visible = on and not _history.visible
	_typing_dots = 0
	_tick_typing()
	if on:
		_typing_timer.start()
	else:
		_typing_timer.stop()


## 她说的一条，返回那一行（Mouth 拿它标正在放、放完）。voiced：出声说的，开头带播放标和波形，放完（release）才开始计时；
## muted：她出声说了、他那头不放她的声音，只出字、角上一个划掉的小喇叭。没字也没声返回 null
func add_her(text: String, voiced := false, muted := false) -> Control:
	var heads: Array[Control] = []
	if voiced:
		heads.append(_voice_head())
	elif muted:
		heads.append(_corner(DeskGlyph.Kind.SPEAKER_OFF))
	var row := _bubble_row(Kind.HER, text, "", heads)
	if row == null:
		return null
	_append(row)
	if not voiced:
		_fade_later(row)
	return row


## 出声说的那条在放 / 放完了：在放描橙红（波形也是），放完回到平常的样子
func set_playing(row: Control, on: bool) -> void:
	if row == null or not is_instance_valid(row):
		return
	row.set_meta("hot", on)
	_arrange(row)
	if row.has_meta("wave"):
		(row.get_meta("wave") as Wave).hot = on


## 出声说的那条放完了：开始计时淡出
func release(row: Control) -> void:
	if row != null and is_instance_valid(row) and not row.has_meta("tween"):
		_fade_later(row)


## 你说的一条：句尾一个小点（送出中），等 ack 才开始计时（id 为空是没发出去，直接计时）；heard：对着麦克风说的，句首一个小麦克风
func add_mine(text: String, id: String, heard := false) -> void:
	if text.strip_edges() == "":
		return
	var line := HBoxContainer.new()
	line.mouse_filter = Control.MOUSE_FILTER_IGNORE
	line.add_theme_constant_override("separation", int(UiStyle.CHAT_DOT))
	var aside := UiStyle.CHAT_DOT * 2.0
	if heard:
		var mic := DeskGlyph.new(DeskGlyph.Kind.MIC, UiStyle.COLOR_CHAT_ICON, UiStyle.CHAT_HEAD_GLYPH)
		mic.size_flags_vertical = Control.SIZE_SHRINK_CENTER
		line.add_child(mic)
		aside += UiStyle.CHAT_HEAD_GLYPH + UiStyle.CHAT_DOT
	line.add_child(_make_label(text, text, aside))
	var dot := Dot.new()
	line.add_child(dot)
	var row := _row(Kind.MINE, [line])
	row.set_meta("seconds", UiStyle.bubble_seconds(text))
	row.set_meta("dot", dot)
	_append(row)
	if id == "":
		_not_sent(row)
	else:
		_pending[id] = row


func acked(id: String) -> void:
	var row: Control = _pending.get(id)
	_pending.erase(id)
	if row != null and is_instance_valid(row):
		row.get_meta("dot").queue_free()
		_fade_later(row)


## 身体没收（rejected）：写明没送到
func dropped(id: String) -> void:
	var row: Control = _pending.get(id)
	_pending.erase(id)
	if row != null and is_instance_valid(row):
		_not_sent(row)


## 没送到：句尾的小点换成一行橙红的小字
func _not_sent(row: Control) -> void:
	row.get_meta("dot").queue_free()
	var said := _make_small(UiStyle.TEXT_NOT_SENT)
	said.add_theme_color_override("font_color", UiStyle.DESK_HOT)
	row.get_meta("box").add_child(said)
	_fade_later(row)


## 鼠标停在列上、输入框开着：都不走表
func set_hold(on: bool) -> void:
	if on == _hold:
		return
	_hold = on
	for row in _bubbles:
		var tween: Tween = row.get_meta("tween") if row.has_meta("tween") else null
		if tween != null and tween.is_valid():
			if on:
				tween.pause()
			else:
				tween.play()


## 收掉所有气泡、历史和 typing（开隐私模式时用）
func clear() -> void:
	set_typing(false)
	hide_history()
	for row in _bubbles.duplicate():
		_remove(row)


## lines：身体给的 [{who: him / her, text, via, at}]，旧的在前（倒过来时新的排在上面）
func show_history(lines: Array) -> void:
	for c in _history_box.get_children():
		c.queue_free()
	for line in lines:
		if not line is Dictionary:
			continue
		var via := str(line.get("via", ""))
		var kind := Kind.MINE if line.get("who") == "him" else (Kind.NOTE if via == "note" else Kind.HER)
		var row := _bubble_row(kind, str(line.get("text", "")), UiStyle.VIA_TAGS.get(via, ""))
		if row != null:
			_history_box.add_child(row)
			if _flipped:
				_history_box.move_child(row, 0)
	_history.visible = true
	for row in _bubbles:
		row.visible = false
	_typing.visible = false
	_fit_history.call_deferred()


func hide_history() -> void:
	if not _history.visible:
		return
	_history.visible = false
	for row in _bubbles:
		row.visible = true


func history_open() -> bool:
	return _history.visible


## 历史最多占多高（app 按屏幕上还剩多少地方给）
func set_history_cap(cap: float) -> void:
	if not is_equal_approx(cap, _history_cap):
		_history_cap = cap
		_fit_history()


func _fit_history() -> void:
	if not _history.visible:
		return
	var full := _history_box.get_combined_minimum_size().y
	_history.custom_minimum_size = Vector2(UiStyle.BUBBLE_WIDTH, minf(full, _history_cap))
	_history.scroll_vertical = 0 if _flipped else int(full)  # 滚到最新（倒过来时最新的在上面）


func _append(row: Control) -> void:
	add_child(row)
	if _flipped:  # 倒过来：typing 在最上，新的一条紧挨着它
		move_child(_typing, 0)
		move_child(row, 1)
	else:
		move_child(_typing, -1)
	_bubbles.append(row)
	row.visible = not _history.visible
	while _bubbles.size() > UiStyle.BUBBLE_MAX_COUNT:
		_remove(_bubbles[0])


func _fade_later(row: Control) -> void:
	var tween := row.create_tween()
	tween.tween_interval(float(row.get_meta("seconds")))
	tween.tween_property(row, "modulate:a", 0.0, UiStyle.BUBBLE_FADE_SECONDS)
	tween.tween_callback(_remove.bind(row))
	row.set_meta("tween", tween)
	if _hold:
		tween.pause()


func _remove(row: Control) -> void:
	_bubbles.erase(row)
	for id in _pending.keys():
		if _pending[id] == row:
			_pending.erase(id)
	row.queue_free()


func _tick_typing() -> void:
	_typing_label.text = UiStyle.TEXT_TYPING + ".".repeat(_typing_dots)
	_typing_dots = (_typing_dots + 1) % (UiStyle.TYPING_DOT_MAX + 1)


## 一条气泡（一行）：来源小字、开头的标（heads）、文字；没有内容时返回 null。
func _bubble_row(kind: Kind, text: String, via_tag := "", heads: Array[Control] = []) -> HBoxContainer:
	var parts: Array[Control] = []
	if via_tag != "":
		parts.append(_make_small(via_tag))
	parts.append_array(heads)
	if text != "":
		parts.append(_make_label(text, text))
	if text == "" and heads.is_empty():
		return null
	var row := _row(kind, parts)
	row.set_meta("seconds", UiStyle.bubble_seconds(text))
	for h in heads:
		if h is VBoxContainer and h.has_meta("wave"):
			row.set_meta("wave", h.get_meta("wave"))
	return row


## 出声说的那条开头：播放标、波形，底下一道虚线隔开文字
func _voice_head() -> VBoxContainer:
	var head := VBoxContainer.new()
	head.mouse_filter = Control.MOUSE_FILTER_IGNORE
	head.add_theme_constant_override("separation", 4)
	var line := HBoxContainer.new()
	line.mouse_filter = Control.MOUSE_FILTER_IGNORE
	line.add_child(DeskGlyph.new(DeskGlyph.Kind.PLAY, UiStyle.COLOR_TEXT_MUTED, UiStyle.DESK_WAVE_SIZE.y))
	var wave := Wave.new()
	line.add_child(wave)
	head.add_child(line)
	var rule := HSeparator.new()
	rule.mouse_filter = Control.MOUSE_FILTER_IGNORE
	head.add_child(rule)
	head.set_meta("wave", wave)
	return head


## 角上的一个小图标（划掉的小喇叭）：right 为真贴右边
func _corner(kind: DeskGlyph.Kind, right := true) -> HBoxContainer:
	var line := HBoxContainer.new()
	line.mouse_filter = Control.MOUSE_FILTER_IGNORE
	line.alignment = BoxContainer.ALIGNMENT_END if right else BoxContainer.ALIGNMENT_BEGIN
	line.add_child(DeskGlyph.new(kind, UiStyle.COLOR_TEXT_MUTED, UiStyle.DESK_GLYPH_SIZE - 2.0))
	return line


func _row(kind: Kind, parts: Array) -> HBoxContainer:
	var panel := PanelContainer.new()
	panel.mouse_filter = Control.MOUSE_FILTER_IGNORE
	var box := VBoxContainer.new()
	box.add_theme_constant_override("separation", UiStyle.BUBBLE_SPACING)
	box.mouse_filter = Control.MOUSE_FILTER_IGNORE
	panel.add_child(box)
	for c in parts:
		box.add_child(c)
	var row := HBoxContainer.new()
	row.add_theme_constant_override("separation", 0)
	row.mouse_filter = Control.MOUSE_FILTER_IGNORE
	row.set_meta("kind", kind)
	row.set_meta("box", box)
	row.set_meta("panel", panel)
	row.add_child(panel)
	_arrange(row)
	return row


## 她的气泡贴着她那边、靠她的下角收尖；你的贴另一边、外侧的下角收尖。正在放的那条描橙红
func _arrange(row: HBoxContainer) -> void:
	var to_left: bool = _her_on_left != (row.get_meta("kind") == Kind.MINE)
	row.alignment = BoxContainer.ALIGNMENT_BEGIN if to_left else BoxContainer.ALIGNMENT_END
	var line := UiStyle.DESK_HOT if row.get_meta("hot", false) else UiStyle.CHAT_LINE
	(row.get_meta("panel") as PanelContainer).add_theme_stylebox_override("panel",
		UiStyle.chat_panel(UiStyle.BUBBLE_COLORS[row.get_meta("kind")], "left" if to_left else "right", line))


## 文字：按自然宽度收窄，长了换行（measure 是量宽度用的文字；aside 是同一行里别的东西占的宽）
func _make_label(text: String, measure: String, aside := 0.0) -> Label:
	var label := Label.new()
	label.text = text
	label.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	var widest := UiStyle.BUBBLE_WIDTH - UiStyle.BUBBLE_INSET - (UiStyle.CHAT_BORDER + UiStyle.CHAT_PAD.x) * 2.0 - aside
	var natural := widest
	var font := get_theme_default_font()
	if font != null:
		natural = font.get_string_size(measure, HORIZONTAL_ALIGNMENT_LEFT, -1, UiStyle.CHAT_FONT_SIZE).x + UiStyle.BUBBLE_TEXT_SLACK
	label.custom_minimum_size.x = minf(natural, widest)
	return label


func _make_small(text: String) -> Label:
	var label := Label.new()
	label.text = text
	label.add_theme_color_override("font_color", UiStyle.COLOR_TEXT_MUTED)
	label.add_theme_font_size_override("font_size", UiStyle.FONT_SIZE_SMALL)
	return label


## 出声说的那条上的波形：几根竖条，中间高两边低；正在放时是橙红
class Wave extends Control:
	var hot := false:
		set(v):
			hot = v
			queue_redraw()

	func _init() -> void:
		mouse_filter = Control.MOUSE_FILTER_IGNORE
		var bar := UiStyle.DESK_WAVE_SIZE
		custom_minimum_size = Vector2(UiStyle.DESK_WAVE_BARS * (bar.x + 2.0), bar.y)

	func _draw() -> void:
		var bar := UiStyle.DESK_WAVE_SIZE
		var color := UiStyle.DESK_HOT if hot else UiStyle.COLOR_TEXT_MUTED
		for i in UiStyle.DESK_WAVE_BARS:
			var h := bar.y * (0.3 + 0.7 * absf(sin(i * 1.7 + 0.6)) * (1.0 - absf(i - UiStyle.DESK_WAVE_BARS / 2.0) / UiStyle.DESK_WAVE_BARS))
			draw_rect(Rect2(i * (bar.x + 2.0), (bar.y - h) / 2.0, bar.x, h), color)


## 你那条还在送出时句尾的小点：落在最后一行的中间
class Dot extends Control:
	func _init() -> void:
		mouse_filter = Control.MOUSE_FILTER_IGNORE
		custom_minimum_size = Vector2(UiStyle.CHAT_DOT, UiStyle.CHAT_FONT_SIZE * 1.4)
		size_flags_vertical = Control.SIZE_SHRINK_END

	func _draw() -> void:
		draw_circle(size / 2.0, UiStyle.CHAT_DOT / 2.0, UiStyle.COLOR_CHAT_HINT, true, -1.0, true)
