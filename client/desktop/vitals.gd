extends VBoxContainer
const Style = preload("res://style.gd")
var c: Dictionary
var rails: Array[Control] = []
var stages: Array[Label] = []
var spent := Label.new()
var asks := Label.new()

func setup(config: Dictionary) -> void:
	c = config
	for title in ["体力", "精力", "脑子"]:
		var row := HBoxContainer.new()
		var name_label := Style.label(title)
		name_label.custom_minimum_size.x = c.gauge_name
		row.add_child(name_label)
		var rail := Rail.new()
		rail.c = c
		rail.custom_minimum_size.y = c.gauge_height
		rail.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		row.add_child(rail)
		rails.append(rail)
		var stage := Style.label("")
		stage.custom_minimum_size.x = c.gauge_stage
		stage.horizontal_alignment = HORIZONTAL_ALIGNMENT_RIGHT
		stages.append(stage)
		row.add_child(stage)
		add_child(row)
	var line := HSeparator.new()
	var rule := StyleBoxLine.new()
	rule.color = Color(c.rule)
	rule.thickness = c.outline
	line.add_theme_stylebox_override("separator", rule)
	add_child(line)
	add_child(spent)
	asks.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	asks.add_theme_color_override("font_color", Color(c.warning))
	add_child(asks)

func refresh(state: Dictionary) -> void:
	var values := [state.levels.stamina, state.levels.energy, 100 - state.levels.clutter]
	for i in range(3):
		rails[i].value = values[i]
		rails[i].queue_redraw()
		var words: Array = c.gauge_words[i]
		stages[i].text = words[0 if values[i] < c.gauge_limits[0] else (1 if values[i] < c.gauge_limits[1] else 2)]
		stages[i].add_theme_color_override("font_color", Color(c.warning if values[i] < c.gauge_limits[0] else c.ink))
	spent.text = "今天花了  $%.2f" % state.spent
	asks.text = "\n".join(state.asks)
	asks.visible = not state.asks.is_empty()

class Rail extends Control:
	var c: Dictionary
	var value := 0.0
	func _draw() -> void:
		var r: float = c.gauge_knob
		var start := Vector2(r + c.outline, size.y / 2)
		var end := Vector2(size.x - r - c.outline, size.y / 2)
		var track := StyleBoxFlat.new()
		track.bg_color = Color(c.track)
		track.border_color = Color(c.ink)
		track.set_border_width_all(c.outline)
		track.set_corner_radius_all(int(c.gauge_track))
		var thickness: float = c.gauge_track + c.outline * 2
		draw_style_box(track, Rect2(start - Vector2(thickness / 2, thickness / 2), Vector2(end.x - start.x + thickness, thickness)))
		var at := start.lerp(end, value / 100.0)
		draw_line(start, at, Color(c.mine), c.gauge_track, true)
		draw_circle(at + Vector2(0, c.outline), r, Color(c.ink), true, -1, true)
		draw_circle(at, r, Color(c.gold), true, -1, true)
		draw_arc(at, r, 0, TAU, 32, Color(c.ink), c.outline, true)
		draw_circle(at + Vector2(0, r * 0.25), r * 0.30, Color(c.ink), true, -1, true)
		for p in [Vector2(-0.48, -0.12), Vector2(-0.18, -0.46), Vector2(0.18, -0.46), Vector2(0.48, -0.12)]:
			draw_circle(at + p * r, r * 0.15, Color(c.ink), true, -1, true)
