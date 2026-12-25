class_name EyeIcons
## 手机端界面的图标（11-13）：一套线条图标，全用画的（不带图标字体、不用表情符号），线宽跟着调用的地方给。
## draw(画在谁身上, 哪个, 中心, 半径, 颜色, 线宽)：图标画在以中心为心、边长两个半径的方框里。

enum Glyph { MIC, MIC_OFF, FLIP, GEAR, DOT, PLAY, CLOSE, LINK_OFF, PAUSE, MOON,
	CAMERA, CAMERA_OFF, SPEAKER, SPEAKER_OFF, SEND, EAR, BACK, NEXT, ARROW, COIN, WARN, PAW, DOWN, AGAIN }

const SEGMENTS := 24


class Icon extends Control:
	## 一个不能点的小图标（语音那条的开头、字前面的小麦克风和小喇叭）
	var glyph: Glyph
	var color: Color

	func _init(which: Glyph, side: float, ink: Color) -> void:
		glyph = which
		color = ink
		custom_minimum_size = Vector2(side, side)
		size_flags_vertical = Control.SIZE_SHRINK_CENTER
		mouse_filter = Control.MOUSE_FILTER_IGNORE

	func paint(which: Glyph, ink: Color) -> void:
		glyph = which
		color = ink
		queue_redraw()

	func _draw() -> void:
		EyeIcons.draw(self, glyph, size / 2.0, minf(size.x, size.y) * UiStyle.EYE_GLYPH_RATIO, color, UiStyle.EYE_STROKE)


static func draw(ci: CanvasItem, glyph: Glyph, c: Vector2, s: float, color: Color, width: float) -> void:
	match glyph:
		Glyph.MIC, Glyph.MIC_OFF:
			var w := s * 0.36
			var top := c + Vector2(0, -s * 0.62)
			var bottom := c + Vector2(0, s * 0.08)
			ci.draw_arc(top, w, PI, TAU, SEGMENTS, color, width, true)
			ci.draw_arc(bottom, w, 0.0, PI, SEGMENTS, color, width, true)
			ci.draw_line(top + Vector2(-w, 0), bottom + Vector2(-w, 0), color, width, true)
			ci.draw_line(top + Vector2(w, 0), bottom + Vector2(w, 0), color, width, true)
			ci.draw_arc(bottom, s * 0.7, 0.0, PI, SEGMENTS, color, width, true)
			ci.draw_line(c + Vector2(0, s * 0.78), c + Vector2(0, s), color, width, true)
			if glyph == Glyph.MIC_OFF:
				ci.draw_line(c + Vector2(-s * 0.85, -s * 0.85), c + Vector2(s * 0.85, s * 0.85), color, width, true)
		Glyph.FLIP:
			_arrow_arc(ci, c, s * 0.78, PI * 1.12, PI * 1.88, color, width, s)
			_arrow_arc(ci, c, s * 0.78, PI * 0.12, PI * 0.88, color, width, s)
		Glyph.GEAR:
			ci.draw_arc(c, s * 0.3, 0.0, TAU, SEGMENTS, color, width, true)
			ci.draw_arc(c, s * 0.68, 0.0, TAU, SEGMENTS * 2, color, width, true)
			for k in 8:
				var d := Vector2.from_angle(TAU * k / 8.0)
				ci.draw_line(c + d * s * 0.68, c + d * s, color, width * 1.6, true)
		Glyph.DOT:
			ci.draw_circle(c, s * 0.5, color, true, -1.0, true)
		Glyph.PLAY:
			ci.draw_colored_polygon(PackedVector2Array([c + Vector2(-s * 0.55, -s * 0.8), c + Vector2(s * 0.85, 0.0),
				c + Vector2(-s * 0.55, s * 0.8)]), color)
		Glyph.CLOSE:
			ci.draw_line(c + Vector2(-s, -s) * 0.6, c + Vector2(s, s) * 0.6, color, width, true)
			ci.draw_line(c + Vector2(-s, s) * 0.6, c + Vector2(s, -s) * 0.6, color, width, true)
		Glyph.LINK_OFF:  # 没连上：两个环扣在一起，划一道
			ci.draw_arc(c + Vector2(-s * 0.38, s * 0.38), s * 0.46, 0.0, TAU, SEGMENTS, color, width, true)
			ci.draw_arc(c + Vector2(s * 0.38, -s * 0.38), s * 0.46, 0.0, TAU, SEGMENTS, color, width, true)
			ci.draw_line(c + Vector2(-s, -s) * 0.9, c + Vector2(s, s) * 0.9, color, width, true)
		Glyph.PAUSE:
			ci.draw_line(c + Vector2(-s * 0.4, -s * 0.75), c + Vector2(-s * 0.4, s * 0.75), color, width * 1.6, true)
			ci.draw_line(c + Vector2(s * 0.4, -s * 0.75), c + Vector2(s * 0.4, s * 0.75), color, width * 1.6, true)
		Glyph.MOON:  # 一弯月亮：大半个圆，缺口朝右上
			var r := s * 0.85
			var from := deg_to_rad(15.0)
			var to := deg_to_rad(285.0)
			ci.draw_arc(c, r, from, to, SEGMENTS * 2, color, width, true)
			_line(ci, _curve(c + Vector2.from_angle(to) * r, c + Vector2(-r, r) * 0.3, c + Vector2.from_angle(from) * r), color, width)
		Glyph.CAMERA, Glyph.CAMERA_OFF:  # 摄像机：一个方盒子，右边一个喇叭口（给她画面）
			var body := Rect2(c + Vector2(-s, -s * 0.55), Vector2(s * 1.25, s * 1.1))
			_line(ci, PackedVector2Array([body.position, Vector2(body.end.x, body.position.y), body.end,
				Vector2(body.position.x, body.end.y), body.position]), color, width)
			_line(ci, PackedVector2Array([Vector2(body.end.x, c.y - s * 0.15), c + Vector2(s, -s * 0.5),
				c + Vector2(s, s * 0.5), Vector2(body.end.x, c.y + s * 0.15)]), color, width)
			if glyph == Glyph.CAMERA_OFF:
				ci.draw_line(c + Vector2(-s, -s) * 0.9, c + Vector2(s, s) * 0.9, color, width, true)
		Glyph.SPEAKER, Glyph.SPEAKER_OFF:  # 喇叭：一个小方块加喇叭口；开着是两道声波，关着是一个叉
			_line(ci, PackedVector2Array([c + Vector2(-s, -s * 0.3), c + Vector2(-s * 0.55, -s * 0.3), c + Vector2(-s * 0.05, -s * 0.75),
				c + Vector2(-s * 0.05, s * 0.75), c + Vector2(-s * 0.55, s * 0.3), c + Vector2(-s, s * 0.3), c + Vector2(-s, -s * 0.3)]),
				color, width)
			if glyph == Glyph.SPEAKER:
				ci.draw_arc(c + Vector2(-s * 0.05, 0), s * 0.45, -PI / 3.5, PI / 3.5, SEGMENTS, color, width, true)
				ci.draw_arc(c + Vector2(-s * 0.05, 0), s * 0.85, -PI / 3.5, PI / 3.5, SEGMENTS, color, width, true)
			else:
				ci.draw_line(c + Vector2(s * 0.35, -s * 0.35), c + Vector2(s, s * 0.35), color, width, true)
				ci.draw_line(c + Vector2(s * 0.35, s * 0.35), c + Vector2(s, -s * 0.35), color, width, true)
		Glyph.SEND:  # 纸飞机
			var nose := c + Vector2(s, -s * 0.85)
			_line(ci, PackedVector2Array([c + Vector2(-s, -s * 0.05), nose, c + Vector2(s * 0.15, s), c + Vector2(-s * 0.15, s * 0.2),
				c + Vector2(-s, -s * 0.05)]), color, width)
			ci.draw_line(c + Vector2(-s * 0.15, s * 0.2), nose, color, width, true)
		Glyph.EAR:  # 耳朵：外面一道弯，里面一个小卷
			_line(ci, _curve(c + Vector2(-s * 0.55, -s * 0.15), c + Vector2(-s * 0.4, -s * 1.3), c + Vector2(s * 0.6, -s * 0.45)), color, width)
			_line(ci, _curve(c + Vector2(s * 0.6, -s * 0.45), c + Vector2(s * 0.75, s * 0.2), c + Vector2(s * 0.1, s * 0.55)), color, width)
			_line(ci, _curve(c + Vector2(s * 0.1, s * 0.55), c + Vector2(-s * 0.15, s * 1.05), c + Vector2(-s * 0.55, s * 0.75)), color, width)
			_line(ci, _curve(c + Vector2(-s * 0.15, -s * 0.05), c + Vector2(0.0, -s * 0.6), c + Vector2(s * 0.25, -s * 0.15)), color, width)


		Glyph.BACK:  # 返回：一个朝左的尖
			_line(ci, PackedVector2Array([c + Vector2(s * 0.3, -s * 0.75), c + Vector2(-s * 0.45, 0.0), c + Vector2(s * 0.3, s * 0.75)]),
				color, width)
		Glyph.NEXT:  # 进去：一个朝右的尖
			_line(ci, PackedVector2Array([c + Vector2(-s * 0.3, -s * 0.75), c + Vector2(s * 0.45, 0.0), c + Vector2(-s * 0.3, s * 0.75)]),
				color, width)
		Glyph.ARROW:  # 到几点：一支朝右的箭头
			ci.draw_line(c + Vector2(-s, 0.0), c + Vector2(s, 0.0), color, width, true)
			_line(ci, PackedVector2Array([c + Vector2(s * 0.3, -s * 0.65), c + Vector2(s, 0.0), c + Vector2(s * 0.3, s * 0.65)]), color, width)
		Glyph.COIN:  # 花的钱：一枚硬币，中间一道竖、两道弯
			ci.draw_arc(c, s, 0.0, TAU, SEGMENTS * 2, color, width, true)
			ci.draw_line(c + Vector2(0.0, -s * 0.62), c + Vector2(0.0, s * 0.62), color, width * 0.8, true)
			ci.draw_arc(c + Vector2(0.0, -s * 0.2), s * 0.3, PI * 0.5, PI * 1.85, SEGMENTS, color, width * 0.8, true)
			ci.draw_arc(c + Vector2(0.0, s * 0.2), s * 0.3, -PI * 0.5, PI * 0.85, SEGMENTS, color, width * 0.8, true)
		Glyph.WARN:  # 出了事：三角里一个叹号
			_line(ci, PackedVector2Array([c + Vector2(0.0, -s * 0.9), c + Vector2(s, s * 0.8), c + Vector2(-s, s * 0.8),
				c + Vector2(0.0, -s * 0.9)]), color, width)
			ci.draw_line(c + Vector2(0.0, -s * 0.25), c + Vector2(0.0, s * 0.2), color, width, true)
			ci.draw_circle(c + Vector2(0.0, s * 0.5), width * 0.6, color, true, -1.0, true)
		Glyph.DOWN:  # 下新版：一支朝下的箭头落在一道横线上
			ci.draw_line(c + Vector2(0.0, -s * 0.85), c + Vector2(0.0, s * 0.35), color, width, true)
			_line(ci, PackedVector2Array([c + Vector2(-s * 0.55, -s * 0.15), c + Vector2(0.0, s * 0.4), c + Vector2(s * 0.55, -s * 0.15)]),
				color, width)
			ci.draw_line(c + Vector2(-s * 0.75, s * 0.85), c + Vector2(s * 0.75, s * 0.85), color, width, true)
		Glyph.AGAIN:  # 再来一次：转了大半圈的弧，末端一个箭头
			_arrow_arc(ci, c, s * 0.75, PI * 0.25, PI * 1.85, color, width, s * 1.8)
		Glyph.PAW:  # 肉垫：一块掌心、四个趾（实心）
			ci.draw_set_transform(c + Vector2(0.0, s * 0.32), 0.0, Vector2(1.0, 0.8))
			ci.draw_circle(Vector2.ZERO, s * 0.52, color, true, -1.0, true)
			ci.draw_set_transform(Vector2.ZERO)
			for toe: Vector2 in [Vector2(-0.68, -0.12), Vector2(-0.25, -0.58), Vector2(0.25, -0.58), Vector2(0.68, -0.12)]:
				ci.draw_circle(c + toe * s, s * 0.21, color, true, -1.0, true)


static func _line(ci: CanvasItem, points: PackedVector2Array, color: Color, width: float) -> void:
	ci.draw_polyline(points, color, width, true)


## 二次曲线上的一串点
static func _curve(a: Vector2, ctrl: Vector2, b: Vector2) -> PackedVector2Array:
	var out := PackedVector2Array()
	for k in SEGMENTS + 1:
		var t := float(k) / SEGMENTS
		out.append(a.lerp(ctrl, t).lerp(ctrl.lerp(b, t), t))
	return out


## 一段弧，末端带箭头（顺时针画）
static func _arrow_arc(ci: CanvasItem, c: Vector2, r: float, from: float, to: float, color: Color, width: float, s: float) -> void:
	ci.draw_arc(c, r, from, to, SEGMENTS, color, width, true)
	var tip := c + Vector2.from_angle(to) * r
	var along := Vector2.from_angle(to + PI / 2.0)  # 顺时针的切线方向
	var head := s * 0.34
	ci.draw_line(tip, tip - along.rotated(0.6) * head, color, width, true)
	ci.draw_line(tip, tip - along.rotated(-0.6) * head, color, width, true)
