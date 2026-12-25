class_name EyeSettingsSheet
extends Control
## 手机端的设置：一张从底下升起来的纸，填身体的地址、令牌、这台设备的名字（11-21 从面对面里挪出来，挂在摘要页上：
## 它是整个应用的）。后面压暗一层，点暗的地方收起来；键盘出来时整张纸往上让、里面的东西矮一点。
## 只管画和收手指：填了什么经 saved 交出去，存不存由外面定。

signal saved(url: String, token: String, device: String)

var _scrim: ColorRect
var _box: MarginContainer
var _form: VBoxContainer
var _url: LineEdit
var _token: LineEdit
var _device: LineEdit
var _tall: Array[Control] = []  # 输入框和保存按钮：键盘出来时矮一点
var _must_fill := false  # 还没填过地址：不让收起来（没地址什么都做不了）
var _keyboard := 0


func _ready() -> void:
	set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	mouse_filter = Control.MOUSE_FILTER_IGNORE
	visible = false
	_scrim = ColorRect.new()
	_scrim.color = UiStyle.EYE_COLOR_SCRIM
	_scrim.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	_scrim.gui_input.connect(func(event: InputEvent) -> void:
		if event is InputEventMouseButton and event.pressed:
			close())
	add_child(_scrim)

	_box = MarginContainer.new()
	_box.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	_box.mouse_filter = Control.MOUSE_FILTER_IGNORE
	add_child(_box)
	var pin := VBoxContainer.new()
	pin.alignment = BoxContainer.ALIGNMENT_END
	pin.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_box.add_child(pin)

	var sheet := PanelContainer.new()
	var paper := Paper.box(UiStyle.EYE_COLOR_PAPER, UiStyle.EYE_COLOR_LINE,
		[UiStyle.EYE_SHEET_RADIUS, UiStyle.EYE_SHEET_RADIUS, 0, 0]).duplicate() as StyleBoxFlat
	paper.border_width_bottom = 0
	paper.set_content_margin_all(UiStyle.EYE_SHEET_PADDING)
	sheet.add_theme_stylebox_override("panel", paper)
	pin.add_child(sheet)
	_form = VBoxContainer.new()
	_form.add_theme_constant_override("separation", UiStyle.EYE_SPACING)
	sheet.add_child(_form)

	var grip := Panel.new()  # 顶上一道小横杠：这是一张能收起来的纸
	grip.custom_minimum_size = UiStyle.EYE_GRIP_SIZE
	grip.size_flags_horizontal = Control.SIZE_SHRINK_CENTER
	grip.add_theme_stylebox_override("panel",
		Paper.box(UiStyle.EYE_COLOR_LIP, Color.TRANSPARENT, [int(UiStyle.EYE_GRIP_SIZE.y / 2.0)]))
	grip.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_form.add_child(grip)

	_url = _field("身体的地址", "wss://…")
	_token = _field("令牌", "")
	_token.secret = true
	_device = _field("这台设备的名字", "")
	_device.max_length = Protocol.DEVICE_MAX_CHARS

	var save := gold_button("保存")
	save.add_theme_font_size_override("font_size", UiStyle.EYE_FONT_SIZE)
	save.custom_minimum_size.y = UiStyle.EYE_BUTTON_HEIGHT
	save.pressed.connect(_save)
	for edit in [_url, _token, _device]:  # 键盘上的确定键也算保存：键盘出来时保存按钮可能被它挡住
		edit.text_submitted.connect(func(_text: String) -> void: _save())
	var spacer := Control.new()
	spacer.custom_minimum_size.y = UiStyle.EYE_SPACING / 2.0
	_form.add_child(spacer)
	_form.add_child(save)
	_tall.append(save)


func _process(_delta: float) -> void:
	var keyboard := EyeKeyboard.height(get_window()) if visible else 0
	if keyboard == _keyboard:
		return
	_keyboard = keyboard
	_box.add_theme_constant_override("margin_bottom", keyboard)
	_form.add_theme_constant_override("separation", UiStyle.EYE_SPACING / 2 if keyboard > 0 else UiStyle.EYE_SPACING)
	for control in _tall:
		control.custom_minimum_size.y = UiStyle.EYE_BUTTON_HEIGHT_TIGHT if keyboard > 0 else UiStyle.EYE_BUTTON_HEIGHT


func fill(url: String, token: String, device: String) -> void:
	_url.text = url
	_token.text = token
	_device.text = device
	_must_fill = url == ""


func open() -> void:
	visible = true
	_box.modulate.a = 0.0
	create_tween().tween_property(_box, "modulate:a", 1.0, UiStyle.EYE_SHEET_SECONDS)


## 收起来；还没填过地址时不收。返回收没收
func close() -> bool:
	if not visible or _must_fill:
		return false
	visible = false
	DisplayServer.virtual_keyboard_hide()
	return true


func _save() -> void:
	saved.emit(_url.text.strip_edges(), _token.text.strip_edges(), _device.text)


func _field(title: String, hint: String) -> LineEdit:
	var label := Label.new()
	label.text = title
	label.add_theme_font_size_override("font_size", UiStyle.EYE_FONT_SIZE_SMALL)
	label.add_theme_color_override("font_color", UiStyle.EYE_COLOR_MUTED)
	_form.add_child(label)
	var edit := LineEdit.new()
	edit.placeholder_text = hint
	edit.custom_minimum_size.y = UiStyle.EYE_BUTTON_HEIGHT
	var normal := Paper.box(Color.WHITE, UiStyle.EYE_COLOR_RULE, [UiStyle.EYE_FIELD_RADIUS]).duplicate() as StyleBoxFlat
	normal.set_content_margin_all(UiStyle.EYE_FIELD_PADDING)
	var focus := normal.duplicate() as StyleBoxFlat
	focus.border_color = UiStyle.EYE_COLOR_GOLD_DEEP
	edit.add_theme_stylebox_override("normal", normal)
	edit.add_theme_stylebox_override("focus", focus)
	edit.add_theme_color_override("font_color", UiStyle.EYE_COLOR_INK)
	edit.add_theme_color_override("caret_color", UiStyle.EYE_COLOR_HOT)
	_form.add_child(edit)
	_tall.append(edit)
	return edit


## 一颗金色的、写着字的按钮（保存、敲门）
static func gold_button(text: String) -> Button:
	var b := Button.new()
	b.text = text
	var gold := _padded(Paper.box(UiStyle.EYE_COLOR_GOLD, UiStyle.EYE_COLOR_LINE, [UiStyle.EYE_FIELD_RADIUS]))
	b.add_theme_stylebox_override("normal", gold)
	b.add_theme_stylebox_override("hover", gold)
	b.add_theme_stylebox_override("pressed", _padded(Paper.box(UiStyle.EYE_COLOR_GOLD_DEEP, UiStyle.EYE_COLOR_LINE,
		[UiStyle.EYE_FIELD_RADIUS])))
	b.add_theme_stylebox_override("focus", StyleBoxEmpty.new())
	for state in ["font_color", "font_hover_color", "font_pressed_color", "font_focus_color"]:
		b.add_theme_color_override(state, UiStyle.EYE_COLOR_INK)
	b.add_theme_font_size_override("font_size", UiStyle.EYE_FONT_SIZE_SMALL)
	return b


## 按钮上的字四周留点地方
static func _padded(box: StyleBoxFlat) -> StyleBoxFlat:
	var room := box.duplicate() as StyleBoxFlat
	room.content_margin_left = UiStyle.EYE_FIELD_PADDING
	room.content_margin_right = UiStyle.EYE_FIELD_PADDING
	room.content_margin_top = UiStyle.EYE_GAP / 2.0
	room.content_margin_bottom = UiStyle.EYE_GAP / 2.0
	return room
