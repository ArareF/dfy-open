extends Control
const Style = preload("res://style.gd")
const Glyph = preload("res://glyph.gd")
const Card = preload("res://card.gd")
signal submitted(words: String)
signal switched(key: String, on: bool)
signal history_requested(before: float)
var c: Dictionary
var stack := VBoxContainer.new()
var live := VBoxContainer.new()
var live_scroll := ScrollContainer.new()
var history_scroll := ScrollContainer.new()
var history_list := VBoxContainer.new()
var history_bar := HBoxContainer.new()
var input_bar := Card.new()
var input := TextEdit.new()
var buttons: Dictionary = {}
var rows: Array[Dictionary] = []
var past: Array[Dictionary] = []
var before := 0.0
var history_open := false
var history_waiting := false
var history_end := false
var flipped := false
var her_left := false
var last_use := 0.0
var input_open := false
var earlier: Button
var notice := Label.new()
var notice_box := PanelContainer.new()
var marks := HBoxContainer.new()
var indicators: Dictionary = {}
var hearing: Dictionary = {}
var recording := false
var failed := false
var private := false

func setup(config: Dictionary) -> void:
	c = config
	mouse_filter = Control.MOUSE_FILTER_IGNORE
	add_child(stack)
	stack.mouse_filter = Control.MOUSE_FILTER_IGNORE
	stack.alignment = BoxContainer.ALIGNMENT_END
	marks.alignment = BoxContainer.ALIGNMENT_END
	stack.add_child(marks)
	for entry in [["picture", "screen"], ["mic", "mic"], ["sound", "speaker"]]:
		var icon := Glyph.new()
		icon.setup(c, entry[1])
		icon.mouse_filter = Control.MOUSE_FILTER_IGNORE
		icon.lit = true
		marks.add_child(icon)
		indicators[entry[0]] = icon
	notice_box.add_theme_stylebox_override("panel", Style.box(c, c.sign))
	notice_box.add_child(notice)
	notice_box.size_flags_horizontal = Control.SIZE_SHRINK_END
	stack.add_child(notice_box)
	notice.hide()
	stack.add_child(history_bar)
	earlier = Style.button("更早的", request_history)
	earlier.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	history_bar.add_child(earlier)
	history_bar.add_child(Style.button("收起", close_history))
	history_bar.hide()
	history_scroll.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
	history_scroll.custom_minimum_size.y = c.history_height
	history_list.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	history_scroll.add_child(history_list)
	stack.add_child(history_scroll)
	history_scroll.hide()
	live_scroll.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
	live_scroll.add_child(live)
	live.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	stack.add_child(live_scroll)
	live.mouse_filter = Control.MOUSE_FILTER_IGNORE
	live.minimum_size_changed.connect(_fit_live)
	stack.add_child(input_bar)
	input_bar.c = c
	var bar_style := Style.box(c, c.paper)
	bar_style.set_corner_radius_all(c.input_radius)
	bar_style.content_margin_left = c.input_padding
	bar_style.content_margin_right = c.input_padding
	bar_style.content_margin_top = c.input_vertical_padding
	bar_style.content_margin_bottom = c.input_vertical_padding + c.bottom_edge
	input_bar.add_theme_stylebox_override("panel", bar_style)
	var row := HBoxContainer.new()
	row.add_theme_constant_override("separation", c.input_gap)
	input_bar.add_child(row)
	input.placeholder_text = "说点什么…"
	input.wrap_mode = TextEdit.LINE_WRAPPING_BOUNDARY
	input.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	input.scroll_fit_content_height = false
	input.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	for kind in ["normal", "focus", "read_only"]:
		input.add_theme_stylebox_override(kind, StyleBoxEmpty.new())
	input.text_changed.connect(_edited)
	input.gui_input.connect(_key)
	input.resized.connect(_fit_input)
	row.add_child(input)
	for entry in [["picture", "screen", "给她看屏幕"], ["mic", "mic", "麦克风语音输入"], ["voice", "speaker", "她的声音"]]:
		var button := Glyph.new()
		button.setup(c, entry[1], entry[2])
		button.toggle_mode = true
		button.size_flags_vertical = Control.SIZE_SHRINK_CENTER
		button.toggled.connect(func(on): last_use = _now(); switched.emit(entry[0], on))
		row.add_child(button)
		buttons[entry[0]] = button
	input_bar.hide()
	_fit_input.call_deferred()

func tell(words: String, wrong: bool) -> void:
	notice.text = words
	_fit_words(notice, c.bubble_width)
	notice.add_theme_color_override("font_color", Color(c.warning if wrong else c.ink))
	notice.visible = not words.is_empty()

func _now() -> float:
	return Time.get_ticks_msec() / 1000.0

func open_input() -> void:
	if private:
		return
	_fit_input()
	input_open = true
	last_use = _now()
	input_bar.reveal(true)
	get_window().grab_focus()
	input.grab_focus()

func close_input() -> void:
	input_open = false
	input.release_focus()
	input_bar.reveal(false)
	close_history()

func _edited() -> void:
	last_use = _now()
	_fit_input()

func _fit_input() -> void:
	var count := 0
	for line in input.get_line_count():
		count += input.get_line_wrap_count(line) + 1
	input.custom_minimum_size.y = clampi(count, 1, c.input_lines) * input.get_line_height()
	input_bar.size.y = 0

func _key(event: InputEvent) -> void:
	if not (event is InputEventKey and event.pressed):
		return
	last_use = _now()
	if input.has_ime_text():
		return
	match event.keycode:
		KEY_ENTER, KEY_KP_ENTER:
			if event.shift_pressed:
				return
			var words := input.text.strip_edges()
			if not words.is_empty() and input.editable:
				submitted.emit(words)
				input.clear()
				_fit_input()
				close_input()
		KEY_ESCAPE:
			close_input()
		KEY_UP:
			if input.get_caret_line() != 0 or input.get_caret_wrap_index() != 0:
				return
			request_history()
		KEY_DOWN:
			var line := input.get_caret_line()
			if line != input.get_line_count() - 1 or input.get_caret_wrap_index() != input.get_line_wrap_count(line):
				return
			close_history()
		_:
			return
	input.accept_event()

func sync(settings: Dictionary, watching: bool, mic: bool, sound := false) -> void:
	private = settings.switches.private
	indicators.picture.active = watching
	indicators.mic.active = mic
	indicators.sound.active = sound
	for icon in indicators.values():
		icon.queue_redraw()
	for key in buttons:
		buttons[key].set_pressed_no_signal(settings.switches[key])
		buttons[key].active = (watching if key == "picture" else mic if key == "mic" else false)
		buttons[key].queue_redraw()
	input.editable = not settings.switches.private and settings.present
	input.placeholder_text = "隐私模式" if settings.switches.private else ("已离开，右键恢复「我在」" if not settings.present else "说点什么…")

func clear() -> void:
	live_scroll.hide()
	close_input()
	input.clear()
	input_bar.hide()
	for row in rows.duplicate():
		if row.pending:
			continue
		row.holder.hide()
		_remove(row)
	hearing.clear()
	recording = false
	failed = false

func capture(message: Dictionary) -> void:
	indicators.mic.level = message.get("level", 0.0)
	buttons.mic.level = indicators.mic.level
	match message.phase:
		"recording": recording = true; failed = false
		"waiting": hearing[message.id] = message.utterance
		"failed": failed = true; recording = false
		"idle": recording = false
		"stopped": hearing.clear(); recording = false; failed = false

func heard(message: Dictionary) -> void:
	var utterance: String = hearing.get(message.id, "")
	hearing.erase(message.id)
	if not private and not message.text.is_empty():
		if message.get("join", false) and not utterance.is_empty():
			for i in range(rows.size() - 1, -1, -1):
				var row: Dictionary = rows[i]
				if row.get("utterance", "") == utterance:
					row.words += message.text
					row.label.text = row.words
					_fit_words(row.label, c.bubble_width)
					row.until = _now() + reading(row.words)
					if row.fading:
						row.fading = false
						row.panel.reveal(true)
					_scroll_live.call_deferred()
					return
		var row := add_message(message.id, message.text, true)
		row.utterance = utterance

func history_failed() -> void:
	history_waiting = false
	earlier.text = "更早的"
	earlier.disabled = false

func connection(online: bool) -> void:
	if not online:
		history_failed()
		failed = not hearing.is_empty()
	elif history_open and not history_end:
		request_history()

func reading(words: String) -> float:
	return minf(c.bubble_max_seconds, c.bubble_seconds + words.length() * c.bubble_letter_seconds)

## 占的地方由左右两头和上下两头定死，里面长高多少都不用挪
func place(left: float, top: float, bottom: float) -> void:
	position = Vector2(left, top)
	size = Vector2(c.column_width, bottom - top)
	stack.size = size

func _fit_live() -> void:
	live_scroll.custom_minimum_size.y = minf(c.chat_height, live.get_combined_minimum_size().y)

func _fit_words(label: Label, limit: float) -> void:
	var width: float = get_theme_font("font", "Label").get_string_size(label.text, HORIZONTAL_ALIGNMENT_LEFT, -1, c.font_size).x
	label.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	label.custom_minimum_size.x = minf(limit, ceilf(width) + 1)

func add_message(id: String, words: String, mine: bool, pending := false, historical := false, muted := false) -> Dictionary:
	var holder := HBoxContainer.new()
	holder.mouse_filter = Control.MOUSE_FILTER_IGNORE
	var spacer := Control.new()
	spacer.mouse_filter = Control.MOUSE_FILTER_IGNORE
	spacer.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	var panel := Card.new()
	panel.c = c
	var box := Style.box(c, c.mine if mine else c.paper)
	var body := HBoxContainer.new()
	panel.add_child(body)
	var limit: float = c.bubble_width
	if muted:
		var icon := Glyph.new()
		icon.setup(c, "muted")
		icon.mouse_filter = Control.MOUSE_FILTER_IGNORE
		icon.custom_minimum_size = Vector2.ONE * c.font_size
		icon.size_flags_vertical = Control.SIZE_SHRINK_CENTER
		body.add_child(icon)
		limit -= c.font_size + c.spacing
	var label := Style.label(words)
	_fit_words(label, limit)
	body.add_child(label)
	var mark := Mark.new()
	mark.c = c
	mark.custom_minimum_size = Vector2(c.wave_width, c.font_size)
	mark.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	mark.mouse_filter = Control.MOUSE_FILTER_IGNORE
	holder.add_child(spacer)
	holder.add_child(mark)
	holder.add_child(panel)
	var row := {"id": id, "words": words, "mine": mine, "pending": pending, "more": false,
		"done": historical or mine, "until": _now() + reading(words), "holder": holder, "panel": panel, "label": label,
		"spacer": spacer, "box": box, "mark": mark, "fading": false}
	if historical:
		past.append(row)
		history_list.add_child(holder)
	else:
		rows.append(row)
		live.add_child(holder)
		panel.modulate.a = 0
		panel.reveal(true)
	_align(row)
	_order()
	_trim()
	_scroll_live.call_deferred()
	return row

func _align(row: Dictionary) -> void:
	var left_side: bool = her_left != row.mine
	row.holder.move_child(row.panel, 0 if left_side else 2)
	row.holder.move_child(row.mark, 1)
	row.box.set_corner_radius_all(c.radius)
	row.box.corner_radius_bottom_left = c.tail_radius if left_side else c.radius
	row.box.corner_radius_bottom_right = c.radius if left_side else c.tail_radius
	row.panel.add_theme_stylebox_override("panel", row.box)

func set_direction(top: bool, left_side: bool) -> void:
	if top == flipped and left_side == her_left:
		return
	flipped = top
	her_left = left_side
	stack.alignment = BoxContainer.ALIGNMENT_BEGIN if top else BoxContainer.ALIGNMENT_END
	marks.alignment = BoxContainer.ALIGNMENT_BEGIN if left_side else BoxContainer.ALIGNMENT_END
	notice_box.size_flags_horizontal = Control.SIZE_SHRINK_BEGIN if left_side else Control.SIZE_SHRINK_END
	for row in rows + past:
		_align(row)
	_order()

func _order() -> void:
	for pair in [[live, rows], [history_list, past]]:
		var items: Array = pair[1].duplicate()
		if flipped:
			items.reverse()
		for i in items.size():
			pair[0].move_child(items[i].holder, i)
	var parts := [marks, notice_box, history_bar, history_scroll, live_scroll, input_bar]
	if flipped:
		parts.reverse()
	for i in parts.size():
		stack.move_child(parts[i], i)
	_scroll_live.call_deferred()

func ack(id: String) -> void:
	for row in rows:
		if row.id == id:
			row.pending = false
			row.until = _now() + reading(row.words)
			_trim()
			return

func playing(id: String, on: bool) -> void:
	for row in rows:
		if row.id == id:
			row.mark.playing = on
			row.box.border_color = Color(c.accent if on else c.ink)

func continuation(id: String, on: bool) -> void:
	for row in rows:
		row.more = on and row.id == id

func finish(id: String) -> void:
	for row in rows:
		if row.id == id:
			row.done = true
			row.until = _now() + reading(row.words)
	playing(id, false)

func _trim() -> void:
	while rows.size() > c.bubble_count:
		var index := -1
		for i in rows.size():
			if rows[i].done and not rows[i].more and not rows[i].pending:
				index = i
				break
		if index < 0:
			break
		_remove(rows[index])

func _remove(row: Dictionary) -> void:
	rows.erase(row)
	row.holder.queue_free()

func request_history() -> void:
	if private:
		return
	open_input()
	if history_waiting or (history_open and history_end):
		return
	if not history_open:
		before = Time.get_unix_time_from_system()
		history_end = false
	history_open = true
	history_waiting = true
	earlier.text = "读取中"
	earlier.disabled = true
	history_bar.show()
	history_scroll.show()
	live_scroll.hide()
	history_requested.emit(before)

func show_history(items: Array) -> void:
	if not history_open:
		return
	history_waiting = false
	history_end = items.is_empty()
	earlier.text = "没有更早的了" if history_end else "更早的"
	earlier.disabled = history_end
	var existing := past.duplicate()
	past.clear()
	for item in items:
		var source: String = item.get("from", "")
		var tag: String = {"qq": "QQ", "discord": "Discord"}.get(source.to_lower(), "")
		add_message("", (tag + " · " if not tag.is_empty() else "") + item.text, item.who == "他", false, true)
	past.append_array(existing)
	_order()
	if not items.is_empty():
		before = items[0].at
	_scroll_history.call_deferred(existing.is_empty())

func _scroll_history(first: bool) -> void:
	await get_tree().process_frame
	history_scroll.scroll_vertical = int(history_list.size.y) if first != flipped else 0

func close_history() -> void:
	history_open = false
	history_waiting = false
	history_bar.hide()
	history_scroll.hide()
	live_scroll.show()
	for row in past:
		row.holder.queue_free()
	past.clear()

## 现在看得见的几块
func parts() -> Array:
	return [marks, notice_box, history_bar, history_scroll, input_bar] + ([live_scroll] if not rows.is_empty() else [])

func _hovered() -> bool:
	var mouse := get_global_mouse_position()
	return parts().any(func(part): return part.is_visible_in_tree() and part.get_global_rect().has_point(mouse))

func _process(_delta: float) -> void:
	if c.is_empty():
		return
	var now := _now()
	indicators.mic.status = "failed" if failed else "recording" if recording else "waiting" if not hearing.is_empty() else ""
	indicators.picture.visible = indicators.picture.active
	indicators.sound.visible = indicators.sound.active
	indicators.mic.visible = indicators.mic.active or not indicators.mic.status.is_empty()
	marks.visible = not private and not input_open and (indicators.picture.visible or indicators.mic.visible or indicators.sound.visible)
	buttons.mic.status = indicators.mic.status
	buttons.mic.queue_redraw()
	indicators.mic.queue_redraw()
	var hovered := _hovered()
	if input_open and now - last_use > c.input_idle and input.text.is_empty() and not input.has_ime_text() and not hovered:
		close_input()
	for row in rows.duplicate():
		row.mark.waiting = row.pending or row.more
		if hovered or input_open or history_open or not row.done or row.pending or row.more:
			row.until = now + reading(row.words)
			if row.fading:
				row.fading = false
				row.panel.reveal(true)
		elif now > row.until and not row.fading:
			row.fading = true
			row.panel.reveal(false)
			row.panel.transition.tween_callback(_remove.bind(row))
	notice_box.visible = notice.visible
	live_scroll.visible = not private and not history_open and not rows.is_empty()
	history_scroll.custom_minimum_size.y = minf(c.history_height, history_list.get_combined_minimum_size().y)

func _scroll_live() -> void:
	await get_tree().process_frame
	live_scroll.scroll_vertical = 0 if flipped else int(live.size.y)

## 气泡外侧的记号：在出声画声波，后面还有或等回执画三个点。一直占着位置
class Mark extends Control:
	var c: Dictionary
	var playing := false
	var waiting := false
	func _process(_delta: float) -> void:
		if is_visible_in_tree():
			queue_redraw()
	func _draw() -> void:
		var now := Time.get_ticks_msec() / 1000.0
		if not playing and not waiting:
			return
		var paper := StyleBoxFlat.new()
		paper.bg_color = Color(c.paper)
		paper.set_corner_radius_all(int(size.y / 2))
		draw_style_box(paper, Rect2(Vector2.ZERO, size))
		if playing:
			for i in range(3):
				var x := (i + 1) * size.x / 4
				var height: float = size.y * (0.2 + 0.5 * absf(sin(now * c.wave_speed + i)))
				draw_line(Vector2(x, (size.y - height) / 2), Vector2(x, (size.y + height) / 2), Color(c.accent), c.outline, true)
		else:
			for i in range(3):
				var at := Vector2((i + 1) * size.x / 4, size.y / 2)
				draw_circle(at, c.outline * 0.8, Color(c.accent, 0.4 + 0.6 * absf(sin(now * PI / c.ellipsis_period - i * 0.6))), true, -1, true)
