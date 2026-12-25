class_name TransitionLoader
extends Node2D
## 形象过场中间的小进度条：圆角槽从空填到满循环，一只爪印骑在填充头上一蹦一蹦。
## 原点是进度条中心。透明度由 avatar 的过场 Tween 控制，看不见时不重画。尺寸颜色见 UiStyle。

var _t := 0.0


func _process(delta: float) -> void:
	if modulate.a <= 0.0:
		_t = 0.0
		return
	_t = fmod(_t + delta, UiStyle.LOADER_LOOP_SECONDS)
	queue_redraw()


func _draw() -> void:
	if modulate.a <= 0.0:
		return
	var size := UiStyle.LOADER_SIZE
	var r := size.y / 2.0
	var track := Rect2(-size / 2.0, size)
	var progress := _t / UiStyle.LOADER_LOOP_SECONDS
	_pill(track, UiStyle.COLOR_LOADER_TRACK)
	var fill_w := lerpf(size.y, size.x, progress)
	_pill(Rect2(track.position, Vector2(fill_w, size.y)), UiStyle.COLOR_LOADER_FILL)
	_pill_outline(track, UiStyle.COLOR_LOADER_BORDER)
	# 爪印在填充头上方，每轮蹦两下
	var hop := absf(sin(progress * TAU)) * UiStyle.LOADER_PAW_HOP
	var paw := Vector2(track.position.x + fill_w - r, track.position.y - UiStyle.LOADER_PAW_RADIUS * 1.6 - hop)
	_paw(paw, UiStyle.LOADER_PAW_RADIUS)


func _pill(rect: Rect2, color: Color) -> void:
	var r := rect.size.y / 2.0
	draw_circle(rect.position + Vector2(r, r), r, color)
	draw_circle(rect.end - Vector2(r, r), r, color)
	if rect.size.x > rect.size.y:
		draw_rect(Rect2(rect.position + Vector2(r, 0.0), Vector2(rect.size.x - rect.size.y, rect.size.y)), color)


func _pill_outline(rect: Rect2, color: Color) -> void:
	var r := rect.size.y / 2.0
	var w := float(UiStyle.BORDER_WIDTH)
	draw_arc(rect.position + Vector2(r, r), r, PI / 2.0, PI * 1.5, 16, color, w, true)
	draw_arc(rect.end - Vector2(r, r), r, -PI / 2.0, PI / 2.0, 16, color, w, true)
	draw_line(rect.position + Vector2(r, 0.0), Vector2(rect.end.x - r, rect.position.y), color, w, true)
	draw_line(Vector2(rect.position.x + r, rect.end.y), rect.end - Vector2(r, 0.0), color, w, true)


## 爪印：一个大肉垫 + 四个小趾垫，中心在大肉垫中心
func _paw(at: Vector2, r: float) -> void:
	draw_set_transform(at, 0.0, Vector2(1.0, 0.85))
	draw_circle(Vector2.ZERO, r, UiStyle.COLOR_LOADER_PAW)
	draw_circle(Vector2.ZERO, r * 0.55, UiStyle.COLOR_LOADER_PAW_PAD)
	draw_set_transform(Vector2.ZERO)
	for i in 4:
		var a := deg_to_rad(-135.0 + i * 30.0)
		draw_circle(at + Vector2(cos(a), sin(a)) * r * 1.45, r * 0.42, UiStyle.COLOR_LOADER_PAW)
