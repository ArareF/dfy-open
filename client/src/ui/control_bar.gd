class_name ControlBar
extends VBoxContainer
## 聊天列底下的输入框：点形象或按快捷键时呼出，发送或 Esc 后收起；按 ↑ 要历史、↓ 收起历史。
## "送出中"挂在你那条气泡上（BubbleStack）。
## 输入框和他那头的三个开关（三条线：给不给屏幕、开不开麦克风、放不放她的声音）合成一条圆条，
## 样子同气泡（11-26 设计稿 B：深色描边、底下一道厚边），开关收在右端，金色是开着，
## 点了发 give_toggled，开没开由 app 按设置喂回来（set_gives）。跟着输入框一起出来、一起收。
## "我在"、隐私模式的开关在右键菜单里（11-07 起不再常驻脚下）。手动熄了或开着隐私模式时输入框只读并提示；
## 自动熄时照样能打字，打字本身就算他回来了。
## 11-08 从 LineEdit 换成 TextEdit：字多了自动换行、框跟着长高（最多 INPUT_MAX_LINES 行）；回车照样是发送。
## 输入法正在组字时，回车、Esc、↑↓ 都留给输入法。

signal say_submitted(text: String)
signal history_requested
signal history_closed  # 按 ↓、Esc、发送后输入框收起时
signal give_toggled(which: String)  # 点了他那头的哪个开关："screen"、"sound"、"voice"

var _input := TextEdit.new()
var _pill := PanelContainer.new()  # 那一条：输入框在左、开关在右
var _row := HBoxContainer.new()
var _switches := HBoxContainer.new()
var _screen := GiveSwitch.new(DeskGlyph.Kind.SCREEN, DeskGlyph.Kind.SCREEN, UiStyle.TEXT_MENU_GIVE_SCREEN)
var _sound := GiveSwitch.new(DeskGlyph.Kind.MIC, DeskGlyph.Kind.MIC_OFF, UiStyle.TEXT_MENU_GIVE_SOUND)
var _voice := GiveSwitch.new(DeskGlyph.Kind.SPEAKER, DeskGlyph.Kind.SPEAKER_OFF, UiStyle.TEXT_MENU_GIVE_VOICE)
var _manual_off := false
var _privacy := false


func _ready() -> void:
	theme = UiStyle.chat_theme()
	add_theme_constant_override("separation", UiStyle.BAR_SPACING)
	alignment = BoxContainer.ALIGNMENT_BEGIN
	mouse_filter = Control.MOUSE_FILTER_IGNORE
	_input.theme_type_variation = UiStyle.INPUT_TYPE
	_input.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_input.wrap_mode = TextEdit.LINE_WRAPPING_BOUNDARY
	_input.caret_blink = true
	var flat := StyleBoxEmpty.new()  # 框是外面那一条，输入框自己不画
	flat.content_margin_top = UiStyle.CHAT_INPUT_PAD_Y
	flat.content_margin_bottom = UiStyle.CHAT_INPUT_PAD_Y
	for state in ["normal", "focus", "read_only"]:
		_input.add_theme_stylebox_override(state, flat)
	_input.add_theme_color_override("font_placeholder_color", UiStyle.COLOR_CHAT_HINT)
	_input.text_changed.connect(_on_text_changed)
	_input.text_set.connect(_fit_height)  # clear()、整个设 text 不发 text_changed
	_input.resized.connect(_fit_height)
	_input.gui_input.connect(_on_input_key)
	_switches.add_theme_constant_override("separation", UiStyle.DESK_SWITCH_GAP)
	_switches.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_switches.size_flags_vertical = Control.SIZE_SHRINK_END  # 字多了长高时，开关留在最后一行旁边
	for pair in [[_screen, "screen"], [_sound, "sound"], [_voice, "voice"]]:
		_switches.add_child(pair[0])
		(pair[0] as GiveSwitch).pressed.connect(func() -> void: give_toggled.emit(pair[1]))
	_row.add_theme_constant_override("separation", UiStyle.BAR_SPACING)
	_row.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_row.add_child(_input)
	_row.add_child(_switches)
	var sb := UiStyle.chat_panel(UiStyle.COLOR_CHAT_BG)
	sb.content_margin_left = UiStyle.CHAT_BORDER + UiStyle.CHAT_BAR_PAD_LEFT
	sb.content_margin_right = UiStyle.CHAT_BORDER + UiStyle.CHAT_BAR_PAD_RIGHT
	sb.content_margin_top = UiStyle.CHAT_BORDER
	sb.content_margin_bottom = UiStyle.CHAT_BORDER + UiStyle.CHAT_DEPTH
	sb.set_corner_radius_all(int(UiStyle.CHAT_BAR_HEIGHT / 2.0))
	_pill.add_theme_stylebox_override("panel", sb)
	_pill.custom_minimum_size.x = UiStyle.BUBBLE_WIDTH
	_pill.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_pill.add_child(_row)
	_pill.visible = false
	add_child(_pill)
	_refresh()


func set_privacy(on: bool) -> void:
	_privacy = on
	_refresh()


func set_manual_off(on: bool) -> void:
	_manual_off = on
	_refresh()


## 他那头三个开关现在开没开（app 按设置喂）
func set_gives(screen: bool, sound: bool, voice: bool) -> void:
	_screen.on = screen
	_sound.on = sound
	_voice.on = voice


func input_visible() -> bool:
	return _pill.visible


func show_input() -> void:
	_pill.visible = true
	_input.grab_focus()


func hide_input() -> void:
	_input.release_focus()
	_pill.visible = false
	history_closed.emit()


func _can_say() -> bool:
	return not _manual_off and not _privacy


func _refresh() -> void:
	_input.editable = _can_say()
	if _privacy:
		_input.placeholder_text = UiStyle.TEXT_INPUT_PRIVACY
	elif _manual_off:
		_input.placeholder_text = UiStyle.TEXT_INPUT_NEED_PRESENCE
	else:
		_input.placeholder_text = UiStyle.TEXT_INPUT_HINT


## 框高跟着折出来的行数走，最多 INPUT_MAX_LINES 行
func _fit_height() -> void:
	var rows := 0
	for i in _input.get_line_count():
		rows += _input.get_line_wrap_count(i) + 1
	rows = clampi(rows, 1, UiStyle.INPUT_MAX_LINES)
	var pad := _input.get_theme_stylebox("normal").get_minimum_size().y
	_input.custom_minimum_size.y = rows * _input.get_line_height() + pad


## TextEdit 没有 max_length：超了就截掉，光标放回最后
func _on_text_changed() -> void:
	if _input.text.length() > Protocol.SAY_MAX_CHARS:
		_input.text = _input.text.left(Protocol.SAY_MAX_CHARS)
		_input.set_caret_line(_input.get_line_count() - 1)
		_input.set_caret_column(_input.get_line(_input.get_line_count() - 1).length())
	_fit_height()


## 光标在第一 / 最后一个折出来的行上（↑ 要历史、↓ 收起历史只在这时；别的时候是在框里上下挪光标）
func _caret_on_first_row() -> bool:
	return _input.get_caret_line() == 0 and _input.get_caret_wrap_index() == 0


func _caret_on_last_row() -> bool:
	var line := _input.get_caret_line()
	return line == _input.get_line_count() - 1 and _input.get_caret_wrap_index() == _input.get_line_wrap_count(line)


func _on_submitted(text: String) -> void:
	text = text.strip_edges()
	if text == "" or not _can_say():
		return
	_input.clear()
	say_submitted.emit(text)
	hide_input()


func _on_input_key(event: InputEvent) -> void:
	if not (event is InputEventKey and event.pressed) or _input.has_ime_text():
		return
	match event.keycode:
		KEY_ENTER, KEY_KP_ENTER:
			_on_submitted(_input.text)
		KEY_ESCAPE:
			hide_input()
		KEY_UP when _caret_on_first_row():
			history_requested.emit()
		KEY_DOWN when _caret_on_last_row():
			history_closed.emit()
		_:
			return
	accept_event()
