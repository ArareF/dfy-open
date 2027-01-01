extends RefCounted

static func box(c: Dictionary, color: String) -> StyleBoxFlat:
	var result := StyleBoxFlat.new()
	result.bg_color = Color(color)
	result.border_color = Color(c.ink)
	result.set_border_width_all(c.outline)
	result.border_width_bottom = c.bottom_edge
	result.set_corner_radius_all(c.radius)
	result.content_margin_left = c.padding[0]
	result.content_margin_right = c.padding[0]
	result.content_margin_top = c.padding[1]
	result.content_margin_bottom = c.padding[1] + c.bottom_edge - c.outline
	return result

static func theme(c: Dictionary) -> Theme:
	var result := Theme.new()
	result.default_font = load("res://assets/fonts/maoken_tangyuan.ttf")
	result.default_font_size = c.font_size
	for kind in ["Label", "Button", "LineEdit", "TextEdit", "RichTextLabel"]:
		for key in ["font_color", "font_pressed_color", "font_hover_color", "font_focus_color"]:
			result.set_color(key, kind, Color(c.ink))
		result.set_color("font_placeholder_color", kind, Color(c.muted))
		result.set_color("font_disabled_color", kind, Color(c.muted))
	result.set_stylebox("panel", "PanelContainer", box(c, c.paper))
	result.set_stylebox("panel", "TooltipPanel", box(c, c.sign))
	for state in ["normal", "hover", "pressed", "focus", "disabled"]:
		result.set_stylebox(state, "Button", box(c, c.gold if state == "pressed" else c.paper))
	for kind in ["LineEdit", "TextEdit"]:
		result.set_stylebox("normal", kind, box(c, c.paper))
		result.set_stylebox("focus", kind, box(c, c.mine))
		result.set_color("caret_color", kind, Color(c.ink))
	result.set_color("default_color", "RichTextLabel", Color(c.ink))
	result.set_stylebox("slider", "HSlider", _bar(c.track, c.gauge_track, c))
	for state in ["grabber_area", "grabber_area_highlight"]:
		result.set_stylebox(state, "HSlider", _bar(c.gold, c.gauge_track, c))
	var knob := Image.new()
	var r: float = c.gauge_knob
	knob.load_svg_from_string('<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d"><circle cx="%f" cy="%f" r="%f" fill="#%s" stroke="#%s" stroke-width="%d"/></svg>'
		% [r * 2, r * 2, r, r, r - c.outline / 2.0, c.gold, c.ink, c.outline])
	for state in ["grabber", "grabber_highlight", "grabber_disabled"]:
		result.set_icon(state, "HSlider", ImageTexture.create_from_image(knob))
	result.set_stylebox("scroll", "VScrollBar", _bar(c.track, c.scroll_width))
	for state in ["grabber", "grabber_highlight", "grabber_pressed"]:
		result.set_stylebox(state, "VScrollBar", _bar(c.rule if state == "grabber" else c.gold, c.scroll_width))
	for kind in ["VBoxContainer", "HBoxContainer"]:
		result.set_constant("separation", kind, c.spacing)
	return result

## 滑杆和滚动条的条，给了 edge 就描边
static func _bar(color: String, thickness: float, edge := {}) -> StyleBoxFlat:
	var result := StyleBoxFlat.new()
	result.bg_color = Color(color)
	result.set_corner_radius_all(int(thickness))
	result.set_content_margin_all(thickness / 2)
	if not edge.is_empty():
		result.border_color = Color(edge.ink)
		result.set_border_width_all(edge.outline)
	return result

static func label(text: String, wrap := false) -> Label:
	var node := Label.new()
	node.text = text
	if wrap:
		node.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	node.mouse_filter = Control.MOUSE_FILTER_IGNORE
	return node

static func button(text: String, callback: Callable) -> Button:
	var node := Button.new()
	node.text = text
	node.pressed.connect(callback)
	return node

static func title(text: String, c: Dictionary) -> Label:
	var node := label(text)
	node.add_theme_font_size_override("font_size", c.title_size)
	return node
