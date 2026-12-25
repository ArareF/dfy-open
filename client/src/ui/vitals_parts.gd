class_name VitalsParts
## 画她的状态用的几样小件（11-22 从手机的摘要页提出来，手机的摘要页 src/eye/home.gd 和桌面的立牌 src/ui/house_sign.gd 共用）：
## 到几点旁边那根走着的条、一根指针（轨道和肉垫圆钮）、指针那一行、一道虚线。样子是手机"晴天"那套贴纸，
## 颜色和尺寸在 UiStyle 的 EYE_*。画什么由 Vitals.digest 挑好的那一份喂。


class TimerBar extends Control:
	## 到几点旁边那根走着的条
	var progress := 0.0

	func _init() -> void:
		custom_minimum_size = UiStyle.EYE_HOME_TIMER_BAR
		size_flags_vertical = Control.SIZE_SHRINK_CENTER
		mouse_filter = Control.MOUSE_FILTER_IGNORE

	func _draw() -> void:
		var r := int(size.y / 2.0)
		var rect := Rect2(Vector2.ZERO, size)
		draw_style_box(Paper.box(UiStyle.EYE_COLOR_PAPER, Color.TRANSPARENT, [r]), rect)
		if progress > 0.0:
			var full := progress >= 0.999
			draw_style_box(Paper.box(UiStyle.EYE_COLOR_GOLD, Color.TRANSPARENT, [r, r if full else 0, r if full else 0, r]),
				Rect2(Vector2.ZERO, Vector2(maxf(size.y, size.x * progress), size.y)))
		draw_style_box(Paper.box(Color.TRANSPARENT, UiStyle.EYE_COLOR_LINE, [r]), rect)


class Rail extends Control:
	## 一根指针的轨道和上面那个肉垫圆钮。两头的黄区是到头了，中间那段蓝的是舒服；只有一头的（脑子）黄区只在左边
	var value := 0.0
	var one := false
	var hot := false

	func _init() -> void:
		custom_minimum_size.y = UiStyle.EYE_HOME_GAUGE_HEIGHT
		size_flags_horizontal = Control.SIZE_EXPAND_FILL
		mouse_filter = Control.MOUSE_FILTER_IGNORE

	func _draw() -> void:
		var knob := UiStyle.EYE_HOME_GAUGE_KNOB
		var thick := UiStyle.EYE_HOME_GAUGE_RAIL
		var r := int(thick / 2.0)
		var rail := Rect2(Vector2(knob, (size.y - thick) / 2.0), Vector2(size.x - knob * 2.0, thick))
		var part := func(from: float, to: float) -> Rect2:
			return Rect2(rail.position + Vector2(rail.size.x * from, 0.0), Vector2(rail.size.x * (to - from), thick))
		draw_style_box(Paper.box(UiStyle.EYE_COLOR_PAPER, Color.TRANSPARENT, [r]), rail)
		draw_style_box(Paper.box(UiStyle.EYE_COLOR_ZONE_END, Color.TRANSPARENT, [r, 0, 0, r]), part.call(0.0, 0.2))
		if one:
			draw_rect(part.call(0.2, 0.4), UiStyle.EYE_COLOR_ZONE_NEAR)
		else:
			draw_rect(part.call(0.4, 0.6), UiStyle.EYE_COLOR_SKY)
			draw_style_box(Paper.box(UiStyle.EYE_COLOR_ZONE_END, Color.TRANSPARENT, [0, r, r, 0]), part.call(0.8, 1.0))
		draw_style_box(Paper.box(Color.TRANSPARENT, UiStyle.EYE_COLOR_LINE, [r]), rail)
		var at := Vector2(rail.position.x + rail.size.x * value / 100.0, size.y / 2.0)
		var fill := UiStyle.EYE_COLOR_HOT if hot else UiStyle.EYE_COLOR_GOLD
		draw_circle(at + Vector2(0.0, 2.0), knob, UiStyle.EYE_COLOR_BAD_INK if hot else UiStyle.EYE_COLOR_GOLD_DEEP, true, -1.0, true)
		draw_circle(at, knob, fill, true, -1.0, true)
		draw_arc(at, knob - UiStyle.EYE_LINE / 2.0, 0.0, TAU, 40, UiStyle.EYE_COLOR_LINE, UiStyle.EYE_LINE, true)
		EyeIcons.draw(self, EyeIcons.Glyph.PAW, at, knob * 0.62, UiStyle.EYE_COLOR_PAPER if hot else UiStyle.EYE_COLOR_LINE, 1.0)


class GaugeRow extends HBoxContainer:
	## 一根指针那一行：名字、轨道、现在是哪一档
	var title := Label.new()
	var rail := Rail.new()
	var stage := Label.new()

	func _init() -> void:
		add_theme_constant_override("separation", UiStyle.EYE_GAP)
		title.custom_minimum_size.x = UiStyle.EYE_HOME_GAUGE_NAME
		title.add_theme_font_size_override("font_size", UiStyle.EYE_FONT_SIZE_SMALL + 1)
		title.add_theme_color_override("font_color", UiStyle.EYE_COLOR_INK)
		stage.custom_minimum_size.x = UiStyle.EYE_HOME_GAUGE_STAGE
		stage.horizontal_alignment = HORIZONTAL_ALIGNMENT_RIGHT
		stage.add_theme_font_size_override("font_size", UiStyle.EYE_FONT_SIZE_SMALL - 1)
		add_child(title)
		add_child(rail)
		add_child(stage)

	func show_gauge(gauge: Dictionary) -> void:
		title.text = gauge["name"]
		stage.text = gauge["stage"]
		stage.add_theme_color_override("font_color", UiStyle.EYE_COLOR_HOT if gauge["hot"] else UiStyle.EYE_COLOR_MUTED)
		rail.value = gauge["value"]
		rail.one = gauge["one"]
		rail.hot = gauge["hot"]
		rail.queue_redraw()


class Dashes extends Control:
	## 卡片里指针和花的钱之间那道虚线
	func _init() -> void:
		custom_minimum_size.y = UiStyle.EYE_GAP
		mouse_filter = Control.MOUSE_FILTER_IGNORE

	func _draw() -> void:
		draw_dashed_line(Vector2(0.0, size.y / 2.0), Vector2(size.x, size.y / 2.0), UiStyle.EYE_COLOR_RULE, UiStyle.EYE_LINE,
			UiStyle.EYE_GAP / 2.0)
