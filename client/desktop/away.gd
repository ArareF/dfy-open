extends Control
## 爪印旁显示近况，单击先看一眼，双击敲门。
signal room_requested
signal menu_requested
signal knock_requested
var paw := TextureButton.new()
var click := Timer.new()
var tapped := false
const Style = preload("res://style.gd")
var sign := Button.new()
var hover := Timer.new()
var gap: float

func setup(c: Dictionary) -> void:
	mouse_filter = Control.MOUSE_FILTER_IGNORE
	paw.ignore_texture_size = true
	paw.stretch_mode = TextureButton.STRETCH_KEEP_ASPECT_CENTERED
	paw.size = Vector2.ONE * c.paw_size
	paw.position.y = -c.paw_size
	click.one_shot = true
	click.wait_time = c.tap_seconds
	click.timeout.connect(func(): if is_visible_in_tree(): room_requested.emit())
	add_child(click)
	paw.gui_input.connect(func(event):
		if event is InputEventMouseButton and event.pressed:
			if event.button_index == MOUSE_BUTTON_RIGHT:
				click.stop()
				menu_requested.emit()
			elif event.button_index == MOUSE_BUTTON_LEFT:
				tapped = not event.double_click
				if event.double_click:
					click.stop()
					knock_requested.emit())
	add_child(paw)
	gap = c.paw_size
	sign.hide()
	sign.custom_minimum_size.x = c.glimpse_width
	sign.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	sign.add_theme_stylebox_override("normal", Style.box(c, c.sign))
	sign.pressed.connect(func(): room_requested.emit())
	add_child(sign)
	hover.one_shot = true
	hover.wait_time = c.paw_hover
	add_child(hover)
	hover.timeout.connect(func():
		if is_visible_in_tree() and paw.is_hovered() and not Input.is_mouse_button_pressed(MOUSE_BUTTON_LEFT):
			sign.show())
	paw.mouse_entered.connect(func(): hover.start())
	visibility_changed.connect(func(): sign.hide(); hover.stop())

func layout(left: bool, top: bool) -> void:
	if not sign.visible:
		return
	sign.position = Vector2(gap if left else -sign.size.x, -gap if top else -sign.size.y)
	var mouse := get_local_mouse_position()
	if not paw.get_rect().grow(1).has_point(mouse) and not sign.get_rect().grow(1).has_point(mouse):
		sign.hide()

func refresh(state: Dictionary, settings: Dictionary, online: bool, present: bool) -> void:
	var look := 0
	if settings.switches.private:
		look = 3
	elif not online or not state.online:
		look = 4
	elif not settings.present:
		look = 2
	elif not present:
		look = 1
	sign.text = (state.doing + "\n" + state.feeling).strip_edges() if look == 0 else ["", "暂时离开", "已离开", "隐私模式", "连接中断"][look]
	paw.texture_normal = load("res://assets/ui/house/paw_%d.svg" % look)
