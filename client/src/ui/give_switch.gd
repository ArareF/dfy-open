class_name GiveSwitch
extends BaseButton
## 他那头的一个开关：收在输入条右端的一个小图标，开着垫一个金色的圆，关着只是淡色的图标（11-26 设计稿 B）。
## 点一下只发 pressed，开没开由 app 按设置喂回来（on）。

var glyph_on := DeskGlyph.Kind.SCREEN  # 开着时画哪个图标
var glyph_off := DeskGlyph.Kind.SCREEN  # 关着时画哪个（麦克风、喇叭关着画划掉的）
var on := false:
	set(v):
		on = v
		queue_redraw()


func _init(when_on: DeskGlyph.Kind, when_off: DeskGlyph.Kind, hint: String) -> void:
	glyph_on = when_on
	glyph_off = when_off
	tooltip_text = hint
	focus_mode = Control.FOCUS_NONE
	mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND
	custom_minimum_size = Vector2(UiStyle.CHAT_SWITCH_SIZE, UiStyle.CHAT_SWITCH_SIZE)
	size_flags_vertical = Control.SIZE_SHRINK_CENTER


func _draw() -> void:
	var r := minf(size.x, size.y) / 2.0
	var c := size / 2.0
	if on:
		draw_circle(c, r, UiStyle.DESK_GOLD, true, -1.0, true)
	var g := UiStyle.CHAT_SWITCH_GLYPH
	DeskGlyph.draw_glyph(self, glyph_on if on else glyph_off, UiStyle.DESK_INK if on else UiStyle.COLOR_CHAT_HINT,
		Rect2(c - Vector2(g, g) / 2.0, Vector2(g, g)))
