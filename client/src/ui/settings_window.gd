class_name SettingsWindow
extends Window
## 本机设置面板：身体地址、令牌、设备名、形象包、形象大小和聊天列大小两条滑条、他那头的三个开关（给不给屏幕、开不开麦克风、放不放她的声音）、
## 开着麦克风时听不听电脑里的声音、不截名单、一直显示小窗、呼出快捷键。
## 保存后写 user://settings.cfg 并发 saved 信号，由 app 应用到各模块。
## 开关只写在这里拨过的：开着窗口时他在输入条、右键菜单上拨了别的开关，保存不会把它拨回去。

signal saved

const TEXT_TITLE := "桌宠设置"
const TEXT_RESTART_HINT := "换形象包重启后生效"

var _settings: Settings
var _url := LineEdit.new()
var _token := LineEdit.new()
var _device := LineEdit.new()
var _character := OptionButton.new()
var _screen := CheckButton.new()
var _sound := CheckButton.new()
var _voice := CheckButton.new()
var _audio := CheckButton.new()
var _blocklist := TextEdit.new()
var _hotkey := LineEdit.new()
var _figure := HSlider.new()
var _column := HSlider.new()
var _switches := {}  # 开关 -> 它管的那项设置（Settings 里的名字）
var _opened := {}  # 打开窗口时各开关的样子：保存时只写拨过的


func _init(settings: Settings) -> void:
	_settings = settings
	_switches = {_screen: "screen_enabled", _sound: "sound_enabled", _voice: "voice_enabled", _audio: "audio_enabled"}
	title = TEXT_TITLE
	size = UiStyle.SETTINGS_SIZE
	transient = false
	exclusive = false
	visible = false
	close_requested.connect(hide)


func _ready() -> void:
	theme = UiStyle.build_theme()
	var bg := PanelContainer.new()
	bg.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	bg.add_theme_stylebox_override("panel", UiStyle.window_panel())
	add_child(bg)
	var box := VBoxContainer.new()
	box.add_theme_constant_override("separation", UiStyle.BAR_SPACING)
	bg.add_child(box)

	_url.placeholder_text = "wss://…"
	_token.secret = true
	_device.max_length = Protocol.DEVICE_MAX_CHARS
	_screen.text = "给她看屏幕（面对面、她开着看时；截她所在的那块屏）"
	_sound.text = "开麦克风（面对面、她开着听、「我在」亮着时）"
	_voice.text = "放她的声音（关了她出声说的只出字）"
	_audio.text = "开着麦克风时也让她听电脑里的声音（不录名单里的程序）"
	_blocklist.custom_minimum_size.y = UiStyle.SETTINGS_BLOCKLIST_HEIGHT
	_blocklist.placeholder_text = "Weixin.exe\nQQ.exe\nKeePass.exe"
	_hotkey.placeholder_text = "Ctrl+Ctrl（连按两次）或 Ctrl+Alt+Q"
	_add_row(box, "身体地址", _url)
	_add_row(box, "令牌", _token)
	_add_row(box, "设备名（她看到的这台电脑的名字，改名等于换一台新设备）", _device)
	_add_row(box, "形象包（%s）" % TEXT_RESTART_HINT, _character)
	_add_scale_row(box, "形象大小（她、房子、屋里）", _figure)
	_add_scale_row(box, "聊天列大小（气泡、输入框）", _column)
	box.add_child(_screen)
	box.add_child(_sound)
	box.add_child(_voice)
	box.add_child(_audio)
	_add_row(box, "不截屏的程序（前台进程名，一行一个）", _blocklist)
	_add_row(box, "呼出输入框的快捷键", _hotkey)

	var buttons := HBoxContainer.new()
	buttons.alignment = BoxContainer.ALIGNMENT_END
	var cancel := Button.new()
	cancel.text = "取消"
	cancel.pressed.connect(hide)
	var ok := Button.new()
	ok.text = "保存"
	ok.pressed.connect(_on_save)
	buttons.add_child(cancel)
	buttons.add_child(ok)
	box.add_child(buttons)


func open() -> void:
	_url.text = _settings.url
	_token.text = _settings.token
	_device.text = _settings.device
	_character.clear()
	for pack_name in CharacterPack.list_packs():
		_character.add_item(pack_name)
		if pack_name == _settings.character:
			_character.select(_character.item_count - 1)
	for button: CheckButton in _switches:
		button.button_pressed = bool(_settings.get(_switches[button]))
		_opened[button] = button.button_pressed
	_blocklist.text = "\n".join(_settings.blocklist)
	_hotkey.text = _settings.hotkey
	_figure.value = _settings.figure_scale
	_column.value = _settings.column_scale
	popup_centered()


func _on_save() -> void:
	_settings.url = _url.text.strip_edges()
	_settings.token = _token.text.strip_edges()
	var device := Settings.clean_device(_device.text)
	if device != "":
		_settings.device = device
	if _character.selected >= 0:
		_settings.character = _character.get_item_text(_character.selected)
	for button: CheckButton in _switches:
		if button.button_pressed != _opened.get(button, button.button_pressed):
			_settings.set(_switches[button], button.button_pressed)
	var names := PackedStringArray()
	for line in _blocklist.text.split("\n", false):
		if line.strip_edges() != "":
			names.append(line.strip_edges())
	_settings.blocklist = names
	_settings.hotkey = _hotkey.text.strip_edges()
	_settings.figure_scale = Settings.clean_scale(_figure.value)
	_settings.column_scale = Settings.clean_scale(_column.value)
	_settings.save()
	hide()
	saved.emit()


func _add_row(box: VBoxContainer, label_text: String, field: Control) -> void:
	var label := Label.new()
	label.text = label_text
	label.add_theme_font_size_override("font_size", UiStyle.FONT_SIZE_SMALL)
	box.add_child(label)
	box.add_child(field)


## 一条滑条，标题后面跟着现在是百分之几
func _add_scale_row(box: VBoxContainer, label_text: String, slider: HSlider) -> void:
	var label := Label.new()
	label.add_theme_font_size_override("font_size", UiStyle.FONT_SIZE_SMALL)
	slider.min_value = UiStyle.SCALE_MIN
	slider.max_value = UiStyle.SCALE_MAX
	slider.step = UiStyle.SCALE_STEP
	slider.value_changed.connect(func(v: float) -> void: label.text = "%s：%d%%" % [label_text, roundi(v * 100.0)])
	slider.value = 1.0
	label.text = "%s：100%%" % label_text
	box.add_child(label)
	box.add_child(slider)
