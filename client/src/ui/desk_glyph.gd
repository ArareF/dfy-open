class_name DeskGlyph
extends Control
## 桌面上的小图标（设计稿 docs/新框架/客户端设计稿.html）：屏幕、麦克风、喇叭（各有划掉的）、眼睛、耳朵、
## 键盘、播放。按 24×24 的设计稿画，缩放到控件大小；颜色由用的地方给。界面上能用图形说的不用字。

enum Kind { SCREEN, MIC, MIC_OFF, SPEAKER, SPEAKER_OFF, EYE, EAR, KEYS, PLAY }

var kind := Kind.SCREEN:
	set(v):
		kind = v
		queue_redraw()
var color := UiStyle.DESK_INK:
	set(v):
		color = v
		queue_redraw()


func _init(k := Kind.SCREEN, c := UiStyle.DESK_INK, side := UiStyle.DESK_GLYPH_SIZE) -> void:
	kind = k
	color = c
	custom_minimum_size = Vector2(side, side)
	mouse_filter = Control.MOUSE_FILTER_IGNORE


func _draw() -> void:
	draw_glyph(self, kind, color, Rect2(Vector2.ZERO, size))


## 在 canvas 上 rect 里画一个图标（按 24×24 的格子缩放）
static func draw_glyph(canvas: CanvasItem, k: Kind, c: Color, rect: Rect2) -> void:
	var s := minf(rect.size.x, rect.size.y) / 24.0
	var o := rect.position + (rect.size - Vector2(24, 24) * s) / 2.0
	var w := maxf(1.2, 2.2 * s)
	var p := func(x: float, y: float) -> Vector2: return o + Vector2(x, y) * s
	match k:
		Kind.SCREEN:
			_box(canvas, p.call(2.5, 4), p.call(21.5, 17), c, w)
			canvas.draw_line(p.call(12, 17), p.call(12, 21), c, w)
			canvas.draw_line(p.call(8, 21), p.call(16, 21), c, w)
		Kind.MIC, Kind.MIC_OFF:
			_box(canvas, p.call(8.5, 3), p.call(15.5, 15), c, w)
			canvas.draw_arc(p.call(12, 11), 7 * s, 0.0, PI, 16, c, w)
			canvas.draw_line(p.call(12, 18), p.call(12, 21), c, w)
			if k == Kind.MIC_OFF:
				canvas.draw_line(p.call(4, 3), p.call(20, 21), c, w)
		Kind.SPEAKER, Kind.SPEAKER_OFF:
			var cone := PackedVector2Array([p.call(4, 9.5), p.call(8, 9.5), p.call(13, 5.5), p.call(13, 18.5),
				p.call(8, 14.5), p.call(4, 14.5), p.call(4, 9.5)])
			canvas.draw_polyline(cone, c, w)
			if k == Kind.SPEAKER:
				canvas.draw_arc(p.call(13, 12), 3.5 * s, -PI / 3, PI / 3, 8, c, w)
				canvas.draw_arc(p.call(13, 12), 6.5 * s, -PI / 3, PI / 3, 10, c, w)
			else:
				canvas.draw_line(p.call(16, 9), p.call(21, 15), c, w)
				canvas.draw_line(p.call(21, 9), p.call(16, 15), c, w)
		Kind.EYE:
			canvas.draw_arc(p.call(12, 19), 10 * s, -PI * 0.83, -PI * 0.17, 16, c, w)
			canvas.draw_arc(p.call(12, 5), 10 * s, PI * 0.17, PI * 0.83, 16, c, w)
			canvas.draw_circle(p.call(12, 12), 3.2 * s, c)
		Kind.EAR:
			canvas.draw_arc(p.call(12.5, 9), 5.5 * s, PI * 0.95, PI * 2.25, 18, c, w)
			canvas.draw_polyline(PackedVector2Array([p.call(15.5, 13.5), p.call(14, 16.5), p.call(12.5, 19.5),
				p.call(10, 20), p.call(8.5, 18.5)]), c, w)
			canvas.draw_arc(p.call(12.5, 9.5), 2.4 * s, PI * 1.0, PI * 2.3, 10, c, w)
		Kind.KEYS:
			_box(canvas, p.call(2.5, 6), p.call(21.5, 18), c, w)
			for x in [6.5, 10, 13.5, 17]:
				canvas.draw_circle(p.call(x, 10), 1.1 * s, c)
			canvas.draw_line(p.call(8, 14), p.call(16, 14), c, w)
		Kind.PLAY:
			canvas.draw_colored_polygon(PackedVector2Array([p.call(7, 4.5), p.call(7, 19.5), p.call(19, 12)]), c)


static func _box(canvas: CanvasItem, a: Vector2, b: Vector2, c: Color, w: float) -> void:
	canvas.draw_rect(Rect2(a, b - a), c, false, w)
