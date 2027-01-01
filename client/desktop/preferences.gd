extends "res://card.gd"
const Style = preload("res://style.gd")
const Glyph = preload("res://glyph.gd")
signal saved(values: Dictionary)
signal switched(key: String, on: bool)
signal presence_changed(on: bool)
signal check_requested
signal install_requested
var fields: Dictionary = {}
var switches: Dictionary = {}
var presence: Button
var groups: Array[Control] = []
var error_text := Label.new()
var version: Label
var update: Button
var found := ""  # 下好了的新版
var close: Button
var scroll := ScrollContainer.new()
var stack := VBoxContainer.new()
var inset := MarginContainer.new()

func setup(config: Dictionary, settings: Dictionary) -> void:
	c = config
	custom_minimum_size.x = c.settings_width
	# 标题和保存一直看得见，中间的滚
	var frame := VBoxContainer.new()
	add_child(frame)
	scroll.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
	inset.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	inset.add_child(stack)
	scroll.add_child(inset)
	stack.add_theme_constant_override("separation", c.settings_gap)
	stack.minimum_size_changed.connect(_fit)
	var header := HBoxContainer.new()
	var title := Style.title("设置", c)
	title.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	header.add_child(title)
	version = Style.label(c.version)
	header.add_child(version)
	update = Style.button("检查更新", _check)
	header.add_child(update)
	close = Glyph.new()
	close.setup(c, "close", "收起")
	close.pressed.connect(func(): reveal(false))
	header.add_child(close)
	frame.add_child(header)
	frame.add_child(scroll)
	var connection := _group(stack, "连接")
	for entry in [["server", "地址", "ws:// 或 wss://"], ["token", "令牌", "连接令牌"]]:
		var field := LineEdit.new()
		field.text = settings[entry[0]]
		field.placeholder_text = entry[2]
		field.secret = entry[0] == "token"
		field.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		fields[entry[0]] = field
		var controls := HBoxContainer.new()
		controls.add_child(field)
		if entry[0] == "token":
			var eye := Glyph.new()
			eye.setup(c, "eye", "显示或藏起令牌")
			eye.toggle_mode = true
			eye.toggled.connect(func(on): field.secret = not on)
			controls.add_child(eye)
		_row(connection, entry[1], controls)
	var local := _group(stack, "这台")
	groups.append(local)
	var name_field := LineEdit.new()
	name_field.text = settings.name
	fields.name = name_field
	_row(local, "叫什么", name_field)
	for entry in [["avatar_scale", "她的大小"], ["text_scale", "聊天栏大小"]]:
		var slider := HSlider.new()
		slider.min_value = c.size_range[0]
		slider.max_value = c.size_range[1]
		slider.step = c.size_step
		slider.value = settings.get(entry[0], 1.0)
		fields[entry[0]] = slider
		_row(local, entry[1], slider)
	presence = _toggle(settings.present)
	presence.toggled.connect(func(on): presence_changed.emit(on))
	_row(local, "我在这台前面", presence)
	var shortcut_list := OptionButton.new()
	for item in c.input_keys:
		shortcut_list.add_item("连按两次 " + item)
	shortcut_list.add_item("组合键")
	var shortcut: String = settings.get("input_key", "Ctrl")
	var custom := LineEdit.new()
	custom.placeholder_text = "Ctrl+Alt+Q"
	custom.visible = shortcut.contains("+")
	if custom.visible:
		custom.text = shortcut
	shortcut_list.select(c.input_keys.size() if custom.visible else c.input_keys.find(shortcut))
	shortcut_list.item_selected.connect(func(i): custom.visible = i == c.input_keys.size())
	fields.custom = custom
	fields.input_key = shortcut_list
	_row(local, "说句话", shortcut_list)
	local.add_child(custom)
	_row(local, "闭麦", Style.label(c.hotkey))
	var senses := _group(stack, "她能看到、听到的")
	groups.append(senses)
	var names := {"picture": "给她看屏幕", "mic": "麦克风", "sound": "电脑里的声音", "voice": "她的声音", "private": "隐私模式", "live": "直播模式"}
	var grid := GridContainer.new()
	grid.columns = 2
	grid.add_theme_constant_override("h_separation", c.settings_label / 4)
	grid.add_theme_constant_override("v_separation", c.settings_gap)
	senses.add_child(grid)
	for key in names:
		var button := _toggle(settings.switches[key])
		button.toggled.connect(func(on): switched.emit(key, on))
		switches[key] = button
		_row(grid, names[key], button)
	var blocked := LineEdit.new()
	blocked.text = ", ".join(settings.blocked)
	blocked.placeholder_text = "进程名，用逗号隔开"
	fields.blocked = blocked
	_row(senses, "不看、不听", blocked)
	error_text.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	error_text.add_theme_color_override("font_color", Color(c.warning))
	error_text.hide()
	frame.add_child(error_text)
	frame.add_child(Style.button("保存并连接", _save))
	error_text.visibility_changed.connect(_fit)
	hide()

func _fit() -> void:
	scroll.custom_minimum_size.y = 0
	var room: float = c.window[1] - c.edge_margin * 2 - get_combined_minimum_size().y
	var tall := stack.get_combined_minimum_size().y
	inset.add_theme_constant_override("margin_right", c.padding[0] if tall > room else 0)  # 要滚了才给滚动条让位
	scroll.custom_minimum_size.y = minf(tall, room)

func _group(parent: VBoxContainer, words: String) -> VBoxContainer:
	var group := VBoxContainer.new()
	group.add_theme_constant_override("separation", c.settings_gap)
	var label := Style.label(words)
	label.add_theme_color_override("font_color", Color(c.section_ink))
	group.add_child(label)
	parent.add_child(group)
	return group

func _row(parent: Container, words: String, control: Control) -> void:
	var row := HBoxContainer.new()
	row.custom_minimum_size.y = c.settings_row
	row.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	var label := Style.label(words)
	label.custom_minimum_size.x = c.settings_label
	label.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	row.add_child(label)
	control.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	control.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	if control is Button:
		control.size_flags_horizontal = Control.SIZE_EXPAND | Control.SIZE_SHRINK_END
	row.add_child(control)
	parent.add_child(row)

func _toggle(on: bool) -> Button:
	var button := Glyph.new()
	button.setup(c, "toggle")
	button.toggle_mode = true
	button.set_pressed_no_signal(on)
	return button

func ready_to_install(name: String) -> void:
	found = name
	update.text = "安装新版"
	version.text = name

func _check() -> void:
	if not found.is_empty():
		install_requested.emit()
		return
	version.text = "正在查…"
	check_requested.emit()

func checked(words: String) -> void:
	version.text = words if found.is_empty() else found

func open(first: bool) -> void:
	version.text = c.version if found.is_empty() else found
	for group in groups:
		group.visible = not first
	close.visible = not first
	error_text.hide()
	size.y = 0
	reveal(true)
	fields.server.grab_focus()

func sync(settings: Dictionary) -> void:
	for key in switches:
		switches[key].set_pressed_no_signal(settings.switches[key])
		switches[key].queue_redraw()
	presence.set_pressed_no_signal(settings.present)
	presence.queue_redraw()

func _save() -> void:
	var url: String = fields.server.text.strip_edges()
	if not (url.begins_with("ws://") or url.begins_with("wss://")) or fields.token.text.is_empty():
		error_text.text = "请填连接地址和令牌。"
		error_text.show()
		return
	var shortcut: String
	if fields.custom.visible:
		var key: String = fields.custom.text.strip_edges().to_upper()
		shortcut = key.replace("CTRL", "Ctrl").replace("ALT", "Alt").replace("SHIFT", "Shift")
		if not RegEx.create_from_string("^((Ctrl|Alt|Shift)[+]){1,3}[A-Z0-9]$").search(shortcut) or shortcut == c.hotkey:
			error_text.text = "请输入组合键，例如 Ctrl+Alt+Q。"
			error_text.show()
			return
	else:
		shortcut = c.input_keys[fields.input_key.selected]
	saved.emit({"server": url, "token": fields.token.text, "name": fields.name.text.strip_edges(),
		"input_key": shortcut, "avatar_scale": fields.avatar_scale.value, "text_scale": fields.text_scale.value,
		"blocked": Array(fields.blocked.text.to_lower().replace("，", ",").split(",", false)).map(func(s): return s.strip_edges().trim_suffix(".exe"))})
	reveal(false)
