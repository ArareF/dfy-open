extends "res://card.gd"
const Style = preload("res://style.gd")
const Glyph = preload("res://glyph.gd")
const Vitals = preload("res://vitals.gd")
signal action(which: String)
var picture := TextureRect.new()
var doing := Label.new()
var feeling := Label.new()
var vitals := Vitals.new()
var actions: Dictionary = {}
var image_path := ""
var image_fade: Tween
var title: Label
var back := Glyph.new()
var header := HBoxContainer.new()
var home := VBoxContainer.new()
var scroll := ScrollContainer.new()
var rows := VBoxContainer.new()
var page := ""
var lists: Dictionary = {}
var peek := false
var row := HBoxContainer.new()
var expand := Button.new()

func setup(config: Dictionary) -> void:
	c = config
	custom_minimum_size.x = c.room_width
	var stack := VBoxContainer.new()
	stack.add_theme_constant_override("separation", c.room_spacing)
	add_child(stack)
	back.setup(c, "back", "返回")
	back.pressed.connect(func(): show_page(""))
	header.add_child(back)
	back.hide()
	title = Style.title("她的屋里", c)
	title.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	header.add_child(title)
	var close := Glyph.new()
	close.setup(c, "close", "收起")
	close.pressed.connect(func(): reveal(false))
	header.add_child(close)
	stack.add_child(header)
	home.add_theme_constant_override("separation", c.room_spacing)
	stack.add_child(home)
	picture.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
	picture.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_CENTERED
	home.add_child(picture)
	var sign := PanelContainer.new()
	sign.mouse_filter = Control.MOUSE_FILTER_PASS
	sign.add_theme_stylebox_override("panel", Style.box(c, c.sign))
	var content := VBoxContainer.new()
	content.add_theme_constant_override("separation", c.room_spacing)
	sign.add_child(content)
	doing.add_theme_font_size_override("font_size", c.title_size)
	doing.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	feeling.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	content.add_child(doing)
	content.add_child(feeling)
	vitals.setup(c)
	vitals.add_theme_constant_override("separation", c.room_spacing)
	content.add_child(vitals)
	home.add_child(sign)
	expand = Style.button("进屋看看", func(): open())
	home.add_child(expand)
	for entry in [["chat", "说句话"], ["fun", "娱乐"], ["works", "作品集"], ["settings", "设置"]]:
		var button := Button.new()
		button.custom_minimum_size.y = c.action_height
		button.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		var parts := VBoxContainer.new()
		parts.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
		parts.mouse_filter = Control.MOUSE_FILTER_IGNORE
		parts.alignment = BoxContainer.ALIGNMENT_CENTER
		parts.add_theme_constant_override("separation", c.menu_gap)
		var icon := Glyph.new()
		icon.setup(c, entry[0])
		icon.mouse_filter = Control.MOUSE_FILTER_IGNORE
		icon.size_flags_horizontal = Control.SIZE_SHRINK_CENTER
		parts.add_child(icon)
		var label := Style.label(entry[1])
		label.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
		label.add_theme_font_size_override("font_size", c.small_size)
		parts.add_child(label)
		button.add_child(parts)
		button.pressed.connect(func(): action.emit(entry[0]))
		row.add_child(button)
		actions[entry[0]] = button
	home.add_child(row)
	scroll.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
	scroll.mouse_filter = Control.MOUSE_FILTER_PASS
	rows.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	rows.add_theme_constant_override("separation", c.room_spacing)
	scroll.add_child(rows)
	stack.add_child(scroll)
	scroll.hide()
	hide()

func open(which := "", compact := false) -> void:
	peek = compact
	custom_minimum_size.x = c.glimpse_width if peek else c.room_width
	header.visible = not peek
	row.visible = not peek
	vitals.visible = not peek
	expand.visible = peek
	_fit_image()
	size.x = custom_minimum_size.x
	show_page(which)
	reveal(true)

func show_page(which: String) -> void:
	page = which
	title.text = {"": "她的屋里", "fun": "娱乐", "works": "作品集"}[page]
	back.visible = not page.is_empty()
	home.visible = page.is_empty()
	scroll.visible = not page.is_empty()
	if not page.is_empty():
		_update_list()
		scroll.scroll_vertical = 0
	size.y = 0

func _update_list() -> void:
	var items: Array = lists[page]
	while rows.get_child_count() > items.size():
		var row := rows.get_child(-1)
		rows.remove_child(row)
		row.queue_free()
	for i in items.size():
		if i == rows.get_child_count():
			var button := Button.new()
			button.custom_minimum_size.y = c.action_height
			var parts := HBoxContainer.new()
			parts.mouse_filter = Control.MOUSE_FILTER_IGNORE
			button.add_child(parts)
			parts.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
			parts.offset_left = c.padding[0]
			parts.offset_right = -c.padding[0]
			for column in ["title", "detail"]:
				var label := Style.label("")
				label.size_flags_horizontal = Control.SIZE_EXPAND_FILL
				label.clip_text = true
				if column == "detail":
					label.horizontal_alignment = HORIZONTAL_ALIGNMENT_RIGHT
					label.add_theme_font_size_override("font_size", c.small_size)
					label.add_theme_color_override("font_color", Color(c.muted))
				parts.add_child(label)
			button.pressed.connect(func(): OS.shell_open(button.get_meta("url")))
			rows.add_child(button)
		var row := rows.get_child(i)
		row.get_child(0).get_child(0).text = items[i].title
		row.get_child(0).get_child(1).text = items[i].detail
		row.set_meta("url", items[i].url)

func _process(delta: float) -> void:
	if not page.is_empty():
		var frame := get_theme_stylebox("panel").get_minimum_size().y
		var available: float = c.window[1] - c.edge_margin * 2 - frame - header.get_combined_minimum_size().y - c.room_spacing
		scroll.custom_minimum_size.y = minf(rows.get_combined_minimum_size().y, available)
	super._process(delta)

func _fit_image() -> void:
	if picture.texture:
		picture.custom_minimum_size.y = (c.glimpse_width if peek else c.room_picture) * picture.texture.get_height() / picture.texture.get_width()

func _is_night() -> bool:
	var hour: int = Time.get_datetime_dict_from_system().hour
	return hour < 6 or hour >= 18

func refresh(state: Dictionary) -> void:
	var night := _is_night()
	var asset: String = ("asleep" if night else "asleep_day") if state.scene == "asleep" else ("%s_night" % state.scene if night else state.scene)
	var path := "res://assets/ui/house/room_%s.webp" % asset
	if not ResourceLoader.exists(path):
		path = "res://assets/ui/house/room_%s.webp" % state.scene
	if not ResourceLoader.exists(path):
		path = "res://assets/ui/house/room_%s.webp" % ("idle_night" if night else "idle")
	if not ResourceLoader.exists(path):
		path = "res://assets/ui/house/room_idle.webp"
	if path != image_path:
		image_path = path
		picture.texture = load(path)
		_fit_image()
		if image_fade:
			image_fade.kill()
		picture.modulate.a = 0
		image_fade = create_tween()
		image_fade.tween_property(picture, "modulate:a", 1.0, c.image_seconds)
	doing.text = "她现在连不上" if not state.online else ("她睡着了" if state.asleep else state.doing)
	feeling.text = state.feeling
	feeling.visible = not state.feeling.is_empty()
	vitals.refresh(state)
	lists = {"fun": state.fun, "works": state.works}
	for key in lists:
		actions[key].disabled = lists[key].is_empty()
		actions[key].modulate.a = c.disabled_alpha if actions[key].disabled else 1.0
	if not page.is_empty():
		_update_list()
