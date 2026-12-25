class_name Paper
## 手机端界面的"贴纸"质感（11-14 定稿）：一块纸、一圈线、底下一道厚边（像贴纸落在天上的影子，不是模糊的阴影）。
## 卡片、按钮、气泡都用它画。draw() 直接画在谁身上；Sheet 是带这种样子的容器。

static var _boxes := {}


## 一块圆角的色块带一圈线。四个角的半径按 左上、右上、右下、左下 给，只给一个就是四个角一样
static func box(fill: Color, line: Color, radius: Array, width := UiStyle.EYE_LINE) -> StyleBoxFlat:
	var key := [fill, line, radius, width]
	var sb: StyleBoxFlat = _boxes.get(key)
	if sb == null:
		sb = make_box(fill, line, radius, width)
		_boxes[key] = sb
	return sb


## 动画使用自己的样式，每帧只改透明度。
static func make_box(fill: Color, line: Color, radius: Array, width := UiStyle.EYE_LINE) -> StyleBoxFlat:
	var sb := StyleBoxFlat.new()
	sb.bg_color = fill
	sb.border_color = line
	sb.set_border_width_all(width if line.a > 0.0 else 0)
	var corners := radius if radius.size() == 4 else [radius[0], radius[0], radius[0], radius[0]]
	sb.corner_radius_top_left = corners[0]
	sb.corner_radius_top_right = corners[1]
	sb.corner_radius_bottom_right = corners[2]
	sb.corner_radius_bottom_left = corners[3]
	sb.anti_aliasing = true
	return sb


## 画一块贴纸：face 是纸面的位置，厚边在它下面露出 lip 那么高
static func draw(ci: CanvasItem, face: Rect2, fill: Color, line: Color, lip_color: Color, lip: float, radius: Array) -> void:
	if lip > 0.0:
		ci.draw_style_box(box(lip_color, Color.TRANSPARENT, radius), Rect2(face.position + Vector2(0.0, lip), face.size))
	ci.draw_style_box(box(fill, line, radius), face)


class Sheet extends PanelContainer:
	## 一张贴纸做的容器：里面的东西排在纸面上，底下留出厚边的位置
	var fill := UiStyle.EYE_COLOR_PAPER
	var line := UiStyle.EYE_COLOR_LINE
	var lip_color := UiStyle.EYE_COLOR_SHADE
	var lip := UiStyle.EYE_LIP
	var radius: Array = [UiStyle.EYE_CARD_RADIUS]

	func _init(padding := Vector2(UiStyle.EYE_CARD_PADDING, UiStyle.EYE_CARD_PADDING)) -> void:
		pad(padding)

	## 纸面四边留多少（横、竖）
	func pad(padding: Vector2) -> void:
		var room := StyleBoxEmpty.new()
		room.content_margin_left = padding.x
		room.content_margin_right = padding.x
		room.content_margin_top = padding.y
		room.content_margin_bottom = padding.y + lip
		add_theme_stylebox_override("panel", room)

	## 换一种线的颜色（正在放的那条语音）
	func outline(color: Color) -> void:
		line = color
		queue_redraw()

	func _draw() -> void:
		Paper.draw(self, Rect2(Vector2.ZERO, size - Vector2(0.0, lip)), fill, line, lip_color, lip, radius)
