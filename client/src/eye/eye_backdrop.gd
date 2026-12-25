class_name EyeBackdrop
extends Control
## 手机端界面的背景（11-14 定稿"晴天"，取自她头像的背景）：一片天，斜着一片更浅的天，底边一道奶黄的弧，几颗四角星。
## 按屏幕的大小画、铺到边；横着、竖着各一套位置（都是占屏宽、屏高的几成）。

const CURVE_STEPS := 24


func _ready() -> void:
	set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	mouse_filter = Control.MOUSE_FILTER_IGNORE
	resized.connect(queue_redraw)


func _draw() -> void:
	var wide := size.x > size.y
	draw_rect(Rect2(Vector2.ZERO, size), UiStyle.EYE_COLOR_SKY)
	if wide:
		_band(Vector2(0.34, 1.0), Vector2(0.56, 0.86), Vector2(0.81, 0.68), Vector2(1.0, 0.44), UiStyle.EYE_COLOR_SKY_BAND)
		_band(Vector2(0.56, 1.0), Vector2(0.72, 0.97), Vector2(0.88, 0.93), Vector2(1.0, 0.86), UiStyle.EYE_COLOR_SAND)
		_star(Vector2(0.93, 0.32), 10.0)
		_star(Vector2(0.62, 0.82), 7.0)
	else:
		_band(Vector2(0.0, 0.68), Vector2(0.32, 0.64), Vector2(0.68, 0.57), Vector2(1.0, 0.47), UiStyle.EYE_COLOR_SKY_BAND)
		_band(Vector2(0.0, 0.965), Vector2(0.36, 0.945), Vector2(0.72, 0.92), Vector2(1.0, 0.875), UiStyle.EYE_COLOR_SAND)
		_star(Vector2(0.84, 0.36), 10.0)
		_star(Vector2(0.11, 0.58), 7.0)
		_star(Vector2(0.9, 0.69), 5.0)


## 一条曲线（起点、两个控制点、终点，都是屏幕的几成）往下、往右一直到边的那一片
func _band(a: Vector2, c1: Vector2, c2: Vector2, b: Vector2, color: Color) -> void:
	var points := PackedVector2Array()
	for k in CURVE_STEPS + 1:
		points.append(a.bezier_interpolate(c1, c2, b, float(k) / CURVE_STEPS) * size)
	points.append(size)
	if a.x > 0.0:  # 从底边起的：不用再绕回左下角
		draw_colored_polygon(points, color)
		return
	points.append(Vector2(0.0, size.y))
	draw_colored_polygon(points, color)


func _star(at: Vector2, radius: float) -> void:
	draw_colored_polygon(star(at * size, radius), UiStyle.EYE_COLOR_STAR)


## 一颗四角星的轮廓：四个尖、四个凹进去的腰
static func star(center: Vector2, radius: float) -> PackedVector2Array:
	var points := PackedVector2Array()
	for k in 8:
		var r := radius if k % 2 == 0 else radius * 0.3
		points.append(center + Vector2.from_angle(TAU * k / 8.0 - PI / 2.0) * r)
	return points
