extends Button
var c: Dictionary
var kind := ""
var lit := false
var active := false
var level := 0.0
var status := ""
const PATHS := {
	"screen": [[[-1,-0.7],[1,-0.7],[1,0.6],[-1,0.6],[-1,-0.7]], [[0,0.6],[0,1]], [[-0.6,1],[0.6,1]]],
	"mic": [[[-0.3,-0.9],[0.3,-0.9],[0.3,0.2],[-0.3,0.2],[-0.3,-0.9]], [[-0.7,-0.1],[-0.7,0.4],[0,0.65],[0.7,0.4],[0.7,-0.1]], [[0,0.65],[0,1]]],
	"speaker": [[[-1,-0.3],[-0.5,-0.3],[0,-0.8],[0,0.8],[-0.5,0.3],[-1,0.3],[-1,-0.3]], [[0.4,-0.5],[0.7,0],[0.4,0.5]], [[0.7,-0.8],[1,0],[0.7,0.8]]],
	"muted": [[[-1,-0.3],[-0.5,-0.3],[0,-0.8],[0,0.8],[-0.5,0.3],[-1,0.3],[-1,-0.3]], [[0.4,-0.35],[1,0.35]], [[0.4,0.35],[1,-0.35]]],
	"close": [[[-0.6,-0.6],[0.6,0.6]], [[-0.6,0.6],[0.6,-0.6]]],
	"house": [[[-1,0],[0,-1],[1,0]], [[-0.7,-0.2],[-0.7,1],[0.7,1],[0.7,-0.2]]],
	"chat": [[[-1,-0.7],[1,-0.7],[1,0.5],[0,0.5],[-0.6,1],[-0.6,0.5],[-1,0.5],[-1,-0.7]]],
	"fun": [[[-0.7,-0.5],[0.7,-0.5],[1,0.7],[0.5,0.7],[0.25,0.3],[-0.25,0.3],[-0.5,0.7],[-1,0.7],[-0.7,-0.5]], [[-0.7,0],[-0.2,0]], [[-0.45,-0.25],[-0.45,0.25]], [[0.35,-0.15],[0.55,0.05]]],
	"works": [[[-1,-0.5],[-0.2,-0.5],[0,-0.2],[1,-0.2],[1,1],[-1,1],[-1,-0.5]], [[-0.6,-0.5],[-0.6,-1],[0.7,-1],[0.7,-0.2]]],
	"back": [[[0.3,-0.7],[-0.4,0],[0.3,0.7]], [[-0.4,0],[0.9,0]]],
	"settings": [[[-1,-0.7],[1,-0.7]], [[-1,0],[1,0]], [[-1,0.7],[1,0.7]], [[-0.4,-1],[-0.4,-0.4]], [[0.4,-0.3],[0.4,0.3]], [[-0.4,0.4],[-0.4,1]]],
	"eye": [[[-1,0],[-0.5,-0.6],[0.5,-0.6],[1,0],[0.5,0.6],[-0.5,0.6],[-1,0]]]
}

func setup(config: Dictionary, shape: String, hint := "") -> void:
	c = config
	kind = shape
	tooltip_text = hint
	custom_minimum_size = Vector2(c.toggle_width + c.outline, c.icon_button) if shape == "toggle" else Vector2.ONE * c.icon_button
	focus_mode = Control.FOCUS_NONE
	for state in ["normal", "hover", "pressed", "focus", "disabled"]:
		add_theme_stylebox_override(state, StyleBoxEmpty.new())
	mouse_entered.connect(queue_redraw)
	mouse_exited.connect(queue_redraw)
	toggled.connect(func(_on): queue_redraw())

func _draw() -> void:
	if c.is_empty():
		return
	var center := size / 2
	var radius: float = c.toggle_width / 2.0 if kind == "toggle" else c.icon_button * 0.42
	if kind == "toggle":
		var style := StyleBoxFlat.new()
		style.bg_color = Color(c.gold if button_pressed else c.track)
		style.border_color = Color(c.ink)
		style.set_border_width_all(c.outline)
		style.set_corner_radius_all(int(radius))
		draw_style_box(style, Rect2(center - Vector2(radius, radius * 0.48), Vector2(radius * 2, radius * 0.96)))
		draw_circle(center + Vector2(radius * (0.49 if button_pressed else -0.49), 0), radius * 0.32, Color(c.ink), true, -1, true)
		return
	if lit or button_pressed or is_hovered():
		draw_circle(center, radius, Color(c.gold if lit or button_pressed else c.sign), true, -1, true)
	var color := Color(c.muted if disabled else c.ink)
	var r: float = c.icon_size / 2.0
	for path in PATHS[kind]:
		var points := PackedVector2Array()
		for p in path:
			points.append(center + Vector2(p[0], p[1]) * r)
		draw_polyline(points, color, c.outline, true)
	if kind == "eye":
		draw_circle(center, r * 0.3, color, true, -1, true)
	if active:
		draw_circle(center + Vector2(radius * 0.75, -radius * 0.75), c.active_dot + c.outline, Color(c.paper), true, -1, true)
		draw_circle(center + Vector2(radius * 0.75, -radius * 0.75), c.active_dot, Color(c.accent), true, -1, true)
	var mark := center + Vector2(radius * 0.75, radius * 0.75)
	match status:
		"recording":
			draw_circle(mark, c.active_dot * (1.0 + level), Color(c.warning), true, -1, true)
		"waiting": draw_arc(mark, c.active_dot, Time.get_ticks_msec() / 200.0, Time.get_ticks_msec() / 200.0 + PI * 1.5, 16, Color(c.accent), c.outline, true)
		"failed":
			draw_line(mark - Vector2.ONE * c.active_dot, mark + Vector2.ONE * c.active_dot, Color(c.warning), c.outline, true)
			draw_line(mark + Vector2(-1, 1) * c.active_dot, mark + Vector2(1, -1) * c.active_dot, Color(c.warning), c.outline, true)
