class_name TileButton
extends Control
## 手机端界面的按钮（11-14 定稿）：一块贴纸（Paper），中间一个图标，铺满给它的格子。
## 按下去纸面沉到厚边上，松开在按钮上才算点了。样子由 look() 给：纸的颜色、图标色、线的颜色、厚边的颜色。
## 上面还能带几样小标记（麦克风那颗用，11-22）：底下跟着音量跳的小条（set_level）、角上正在录的红点（set_recording）、
## 送出去在等的白点（set_dots）、闪一下的叉（blink_bad）。意思和桌面她头顶的小牌子一样。

signal pressed

var _glyph := EyeIcons.Glyph.DOT
var _fill := UiStyle.EYE_COLOR_PAPER
var _ink := UiStyle.EYE_COLOR_INK
var _line := UiStyle.EYE_COLOR_LINE
var _lip := UiStyle.EYE_COLOR_LIP
var radius := UiStyle.EYE_TILE_RADIUS  # 四个角多圆（返回那颗是圆的）
var _down := false
var _sink := 0.0  # 纸面沉下去多少（0～1）
var _tween: Tween
var _levels := PackedFloat32Array()  # 最近几小块的音量（0～1），新的在后
var _dots := 0  # 角上挂几个白点（送出去了、在等）
var _recording := false  # 正在录一段：角上一个红点
var _bad_until := 0  # 叉留到什么时候（毫秒）


func _init() -> void:
	custom_minimum_size = UiStyle.EYE_TILE_MIN


func look(glyph: EyeIcons.Glyph, fill: Color, ink: Color, line := UiStyle.EYE_COLOR_LINE, lip := UiStyle.EYE_COLOR_LIP) -> void:
	_glyph = glyph
	_fill = fill
	_ink = ink
	_line = line
	_lip = lip
	queue_redraw()


## 这一小块的音量（0～1）。都静下来了小条就不画
func set_level(level: float) -> void:
	_levels.append(clampf(level, 0.0, 1.0))
	if _levels.size() > UiStyle.EYE_LEVEL_BARS:
		_levels = _levels.slice(_levels.size() - UiStyle.EYE_LEVEL_BARS)
	queue_redraw()


## 小条收掉（关了麦克风）
func clear_level() -> void:
	_levels = PackedFloat32Array()
	queue_redraw()


func set_recording(on: bool) -> void:
	_recording = on
	queue_redraw()


func set_dots(count: int) -> void:
	_dots = count
	queue_redraw()


## 角上一个叉闪一下（有一段没送成）
func blink_bad() -> void:
	_bad_until = Time.get_ticks_msec() + int(UiStyle.EYE_LOST_SECONDS * 1000.0)
	queue_redraw()
	get_tree().create_timer(UiStyle.EYE_LOST_SECONDS + 0.05).timeout.connect(queue_redraw)


func _gui_input(event: InputEvent) -> void:
	if not (event is InputEventMouseButton and event.button_index == MOUSE_BUTTON_LEFT):
		return
	if event.pressed:
		_press(true)
	elif _down:
		_press(false)
		if Rect2(Vector2.ZERO, size).has_point(event.position):
			pressed.emit()


func _notification(what: int) -> void:
	if what == NOTIFICATION_MOUSE_EXIT and _down:
		_press(false)


func _press(down: bool) -> void:
	_down = down
	if _tween != null:
		_tween.kill()
	_tween = create_tween()
	_tween.tween_method(func(v: float) -> void:
		_sink = v
		queue_redraw(), _sink, 1.0 if down else 0.0, UiStyle.EYE_PRESS_SECONDS)


func _draw() -> void:
	var lip := UiStyle.EYE_LIP
	var drop := _sink * (lip - 1.0)
	var face := Rect2(Vector2(0.0, drop), size - Vector2(0.0, lip))
	Paper.draw(self, face, _fill, _line, _lip, lip - drop, [radius])
	var loud := false
	for v in _levels:
		loud = loud or v >= UiStyle.EYE_LEVEL_SHOW
	var lift := Vector2(0.0, UiStyle.EYE_LEVEL_LIFT if loud else 0.0)
	EyeIcons.draw(self, _glyph, face.get_center() - lift, UiStyle.EYE_TILE_GLYPH, _ink, UiStyle.EYE_STROKE)
	if loud:
		var bar := UiStyle.EYE_LEVEL_BAR
		var wide := _levels.size() * bar.x + (_levels.size() - 1) * UiStyle.EYE_LEVEL_GAP
		var base := Vector2(face.get_center().x - wide / 2.0, face.end.y - UiStyle.EYE_LINE - 2.0)
		for i in _levels.size():
			var tall := maxf(2.0, _levels[i] * bar.y)
			draw_rect(Rect2(base.x + i * (bar.x + UiStyle.EYE_LEVEL_GAP), base.y - tall, bar.x, tall), UiStyle.EYE_COLOR_HOT)
	var r := UiStyle.EYE_MARK_DOT
	var corner := Vector2(face.end.x - r, face.position.y + r * 0.2)
	if Time.get_ticks_msec() < _bad_until:
		draw_circle(corner, r * 1.4, UiStyle.EYE_COLOR_BAD_FILL, true, -1.0, true)
		draw_arc(corner, r * 1.4, 0.0, TAU, 24, UiStyle.EYE_COLOR_BAD_INK, UiStyle.EYE_LINE * 0.75, true)
		EyeIcons.draw(self, EyeIcons.Glyph.CLOSE, corner, r * 0.7, UiStyle.EYE_COLOR_BAD_INK, UiStyle.EYE_STROKE * 0.7)
		corner.x -= r * 2.8
	if _recording:
		draw_circle(corner, r, UiStyle.EYE_COLOR_HOT, true, -1.0, true)
		draw_arc(corner, r, 0.0, TAU, 20, UiStyle.EYE_COLOR_LINE, UiStyle.EYE_LINE * 0.75, true)
		corner.x -= r * 2.0 + 2.0
	for i in mini(_dots, UiStyle.EYE_MARK_DOTS_MAX):
		var at := corner - Vector2(i * (r * 2.0 + 2.0), 0.0)
		draw_circle(at, r, UiStyle.EYE_COLOR_PAPER, true, -1.0, true)
		draw_arc(at, r, 0.0, TAU, 20, UiStyle.EYE_COLOR_LINE, UiStyle.EYE_LINE * 0.75, true)
