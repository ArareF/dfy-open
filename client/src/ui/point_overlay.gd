class_name PointOverlay
extends Window
## 框出一块（交接文档 point）：她照最近送去的那张画面框一块，这里在他那块屏上画出来。
## 另起一个点击穿透、置顶、拿不到焦点的透明窗口，画一个橙红半透明的框（外面一圈淡光），停 seconds 秒淡掉；
## 不写字，不跟着窗口挪（他动了窗口也就过了）。截屏时它和别的窗口一样被排除（ScreenSense.grab）。
## 窗口只包住这个框（连那圈光），不铺满整块屏：Chrome 发现自己整个被盖住就停下不画（见 docs/架构.md"为什么不铺满屏幕"）。

var _box := Rect2()  # 框（这个窗口里的物理像素）
var _width := UiStyle.DESK_POINT_WIDTH
var _tween: Tween
var _canvas := Control.new()


func _init() -> void:
	borderless = true
	transparent = true
	transparent_bg = true
	always_on_top = true
	unfocusable = true
	mouse_passthrough = true
	transient = true  # 挂在主窗口下面：不进任务栏
	exclusive = false
	visible = false
	wrap_controls = false


func _ready() -> void:
	_canvas.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	_canvas.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_canvas.draw.connect(_draw_box)
	add_child(_canvas)


## 在 screen（那块屏，桌面物理像素）上框出 box（桌面物理像素），停 seconds 秒
func show_box(screen: Rect2i, box: Rect2i, seconds: float, dpi_scale: float) -> void:
	if not box.has_area():
		return
	_width = UiStyle.DESK_POINT_WIDTH * dpi_scale
	var margin := ceili((UiStyle.DESK_POINT_GLOW + UiStyle.DESK_POINT_WIDTH) * dpi_scale) + 1
	var around := box.grow(margin).intersection(screen)
	if not around.has_area():
		return
	position = around.position
	size = around.size
	_box = Rect2(box.position - around.position, box.size)
	_canvas.modulate.a = 1.0
	if not visible:
		show()
	_canvas.queue_redraw()
	if _tween != null and _tween.is_valid():
		_tween.kill()
	_tween = create_tween()
	_tween.tween_interval(maxf(0.5, seconds))
	_tween.tween_property(_canvas, "modulate:a", 0.0, UiStyle.DESK_POINT_FADE_SECONDS)
	_tween.tween_callback(hide)


func _draw_box() -> void:
	if not _box.has_area():
		return
	var hot := UiStyle.DESK_HOT
	var glow := UiStyle.DESK_POINT_GLOW * _width / UiStyle.DESK_POINT_WIDTH
	_canvas.draw_rect(_box.grow(glow / 2.0 + _width / 2.0), Color(hot, 0.15), false, glow)
	_canvas.draw_rect(_box, Color(hot, UiStyle.DESK_POINT_FILL_ALPHA))
	_canvas.draw_rect(_box, hot, false, _width)
