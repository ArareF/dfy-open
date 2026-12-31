extends Node2D
## 占位形象：一个灰蓝剪影，参数的读写和原来的绑定模型一样，换成自己的模型时照这几个函数接。
const BODY := Color("8ea0b8")
const LINE := Color("607088")

var rect: Rect2
var head: Array
var values := {}

func setup(area: Array, touch: Array, parameters: Array) -> void:
	rect = Rect2(area[0], area[1], area[2], area[3])
	var middle := rect.get_center()
	head = touch if touch else [middle.x, rect.position.y + rect.size.y * 0.3, rect.size.x * 0.2, rect.size.x * 0.17]
	for parameter in parameters:
		values[parameter] = 1.0 if parameter in ["ParamEyeLOpen", "ParamEyeROpen"] else 0.0

func get_parameter_ids() -> Array:
	return values.keys()

func get_parameter(parameter: String) -> float:
	return values[parameter]

func set_parameter(parameter: String, value: float) -> void:
	if values[parameter] != value:
		values[parameter] = value
		queue_redraw()

func _draw() -> void:
	var center := Vector2(head[0], head[1])
	var radius := Vector2(head[2], head[3])
	var top := center.y + radius.y * 0.8
	var body := StyleBoxFlat.new()
	body.bg_color = BODY
	body.set_corner_radius_all(int(radius.x * 0.6))
	draw_style_box(body, Rect2(center.x - radius.x * 0.8, top, radius.x * 1.6, maxf(rect.end.y - top, radius.y)))
	draw_set_transform(center, deg_to_rad(values.get("ParamAngleZ", 0.0)), radius)
	draw_circle(Vector2.ZERO, 1.0, BODY)
	for eye in [["ParamEyeROpen", -0.35], ["ParamEyeLOpen", 0.35]]:
		var open := clampf(values.get(eye[0], 1.0), 0.1, 1.0) * 0.16
		draw_rect(Rect2(eye[1] - 0.05, 0.1 - open / 2, 0.1, open), LINE)
	var mouth := clampf(values.get("ParamMouthOpenY", 0.0), 0.12, 1.0) * 0.2
	draw_rect(Rect2(-0.1, 0.45 - mouth / 2, 0.2, mouth), LINE)
