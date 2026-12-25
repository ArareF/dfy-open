class_name VoiceBadge
extends Control
## 她现在用什么说（state 的 voice）：她脚边一个小圆章，喇叭是出声说、键盘是打字。只是显示，他按不动。

var voice := false:
	set(v):
		voice = v
		queue_redraw()


func _init() -> void:
	mouse_filter = Control.MOUSE_FILTER_IGNORE
	custom_minimum_size = Vector2(UiStyle.DESK_BADGE_SIZE, UiStyle.DESK_BADGE_SIZE)
	size = custom_minimum_size
	tooltip_text = ""


func _draw() -> void:
	var r := minf(size.x, size.y) / 2.0
	var c := size / 2.0
	draw_circle(c, r, UiStyle.COLOR_BUBBLE_BG)
	draw_arc(c, r - 0.75, 0.0, TAU, 32, UiStyle.COLOR_BUBBLE_BORDER, 1.5, true)
	var g := r * 1.1
	DeskGlyph.draw_glyph(self, DeskGlyph.Kind.SPEAKER if voice else DeskGlyph.Kind.KEYS, UiStyle.DESK_INK,
		Rect2(c - Vector2(g, g) / 2.0, Vector2(g, g)))
