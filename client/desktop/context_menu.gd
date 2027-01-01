extends "res://card.gd"
const Style = preload("res://style.gd")
signal chosen(which: String)
var entries: Dictionary = {}

func setup(config: Dictionary) -> void:
	c = config
	custom_minimum_size.x = c.menu_width
	var columns := HBoxContainer.new()
	add_child(columns)
	_group(columns, [["chat", "说句话"], ["knock", "敲敲门"], ["room", "屋里"], ["history", "聊过的"],
		["fun", "娱乐"], ["works", "作品集"], ["monitor", "监视器"], ["settings", "设置"], ["present", "我在这台前面"]])
	_group(columns, [["picture", "屏幕"], ["mic", "麦克风"], ["sound", "电脑里的声音"], ["voice", "她的声音"], ["private", "隐私模式"],
		["live", "直播模式"], ["check", "检查更新"], ["quit", "退出"]])
	hide()

func _group(columns: HBoxContainer, items: Array) -> void:
	var stack := VBoxContainer.new()
	stack.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	stack.add_theme_constant_override("separation", c.menu_gap)
	columns.add_child(stack)
	for entry in items:
		var button := Style.button(entry[1], func(): reveal(false); chosen.emit(entry[0]))
		button.alignment = HORIZONTAL_ALIGNMENT_LEFT
		for kind in ["normal", "disabled", "hover", "pressed", "focus"]:
			var face := StyleBoxFlat.new()
			face.bg_color = Color(c.sign) if kind in ["hover", "pressed"] else Color.TRANSPARENT
			face.set_corner_radius_all(int(c.padding[1]))
			face.content_margin_left = c.padding[0]
			face.content_margin_right = c.padding[1]
			face.content_margin_top = c.menu_padding
			face.content_margin_bottom = c.menu_padding
			button.add_theme_stylebox_override(kind, face)
		stack.add_child(button)
		entries[entry[0]] = button

func refresh(state: Dictionary) -> void:
	entries.fun.disabled = state.fun.is_empty()
	entries.works.disabled = state.works.is_empty()

func open(at: Vector2, state: Dictionary, settings: Dictionary, bounds: Vector2, updated: bool, present := true) -> void:
	refresh(state)
	entries.room.disabled = settings.switches.private or not state.online
	entries.monitor.disabled = settings.server.is_empty()
	entries.knock.visible = (not state.here or state.asleep) and state.online and not settings.switches.private
	entries.chat.disabled = settings.switches.private
	entries.check.text = "安装新版" if updated else "检查更新"
	for entry in [["picture", "屏幕", settings.switches.picture], ["mic", "麦克风", settings.switches.mic], ["sound", "电脑里的声音", settings.switches.sound], ["voice", "她的声音", settings.switches.voice], ["present", "暂时离开" if settings.present and not present else "我在这台前面", present], ["private", "隐私模式", settings.switches.private], ["live", "直播模式", settings.switches.live]]:
		var button: Button = entries[entry[0]]
		button.text = entry[1] + ("  开" if entry[2] else "")
		button.get_theme_stylebox("normal").bg_color = Color(c.mine) if entry[2] else Color.TRANSPARENT
	size = get_combined_minimum_size()
	position = at.clamp(Vector2.ONE * c.edge_margin, bounds - size - Vector2.ONE * c.edge_margin)
	reveal(true)
