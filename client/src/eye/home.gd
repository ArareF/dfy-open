class_name EyeHome
extends Control
## 手机端的摘要页（11-21；11-29 重画，和监视器网页首屏的窄屏是一个样子）：打开应用先到这里，只看、不连她。
## 上面是天（几朵云、亮点、淡爪印；夜里多一弯月亮和一把星星），她屋里那一块的近景落在沙丘上（图自带笔触边；
## 联系不上、病了、还没有档案时是房子外面）。她左下角插着一块字的小木牌（她在干什么，底下一条到几点；没有"到几点"的写做了多久），
## 桩子落到指针牌上沿。沙上插着指针牌（体力、精力、脑子三根指针：轨道两头的黄区是到头了，快到头圆钮变橙、到头变红；
## 底下一行今天花的钱），再往下是出了事才有的一条（黄的是今天报过错、病了，红的是消息没发出去、联系不上）、
## 最底下一颗金色的按钮进面对面。右上角的齿轮是设置；查到新版时齿轮左边多一颗贴纸，从下载一直留到装上（UpdateTag）。
## 夜里天和那一块都换成夜里的（照手机的钟，和她睡没睡无关；她睡着看的是画里的她）；联系不上（身体没心跳、手机够不着
## 服务器）时天变灰、房子褪色、指针褪成最后知道的样子、按钮点不动，木牌照常。
## 横着：左边是她和字的小木牌，右边从上到下是按钮、出事的那一条、指针牌（窄一点）。
## 画法：天、沙丘、桩子、指针牌是这里用代码画的（_paint_back、_paint_front），木牌、草、云是网页导出的矢量图
## （UiStyle.EYE_HOME_ART）。位置照网页的数摆：单位是"屏宽的 460 分之一"（横着是 818 分之一），从屏幕底边往上量，
## 屏高出来的那截是天（_fit）。平涂加描边，不加渐变高光和投影。
## 只管画和收手指：画什么由 phone.gd 用 show_summary 喂（Vitals.digest 挑好的那一份），点了什么经信号交出去。

signal go_pressed        # 点了进面对面
signal settings_pressed  # 点了齿轮
signal update_pressed(state: Update)  # 点了更新那颗贴纸（下好了、没下成时才点得动）

enum Update { NONE, LOADING, READY, FAILED }  # 更新那颗贴纸：没有、在下、下好了、没下成

const TALL := 818.0  # 竖着：网页那张稿子多高（单位），东西的高低照它从底边往上量
const TITLE_SIZES := [42.0, 35.0, 29.5, 26.0, 23.0, 20.5, 18.0]  # 木牌上那行字：牌子不动，放不下就小一号（单位是木牌自己的）
const SIGN_SIZE := Vector2(231.0, 119.0)  # 字的木牌多大（木牌自己的单位）
const GROW := 1.3          # 竖着、屏比稿子长时，她那一块最多放大到几倍
const SIGN_SCALE := 0.88   # 竖着：木牌自己的 1 个单位是整页的几个（小一点，不挡她手里的东西）
const CURVE_STEPS := 20
# 草的图：根部中点在图里多高、图比草本身宽出几成（美术仓库的导出脚本打印的数）
const TUFT_ART := {"tuft": [0.876, 1.0925], "tuft_s": [0.8485, 1.1217], "tuft_b": [0.8985, 1.0757]}
# 天上的东西摆在哪（单位），竖着（false）、横着（true）各一套。云 [x, y, 宽, 淡几成, 贴着地平线（这时 y 是比沙丘顶高多少）]、
# 亮点 [x, y, 大小]、爪印 [x, y, 转几度]、夜里的小星星 [x, y]、月亮 [x, y]
const HEAVEN := {
	false: {"clouds": [[14, 26, 150, 1.0, false], [250, 74, 150, 1.0, false], [-70, 40, 210, 0.7, true], [330, 70, 190, 0.7, true]],
		"sparks": [[92, 74, 14], [404, 96, 12], [436, 214, 11], [18, 226, 12]], "paws": [[176, 20, -14], [410, 150, 12]],
		"stars": [[110, 44], [226, 18], [330, 40], [444, 70], [30, 150], [448, 300], [70, 110]], "moon": [22, 24]},
	true: {"clouds": [[14, 14, 150, 1.0, false], [286, 8, 150, 1.0, false], [-70, 40, 210, 0.7, true], [330, 70, 190, 0.7, true]],
		"sparks": [[40, 30, 13], [300, 18, 12], [452, 150, 11], [790, 138, 12], [18, 190, 11]], "paws": [[120, 14, -14], [770, 110, 12]],
		"stars": [[70, 60], [200, 26], [330, 44], [430, 110], [640, 150], [800, 190], [20, 120]], "moon": [18, 12]},
}
# 指针牌里的尺寸（单位），竖着、横着各一套。草 [离左边多远（负的是离右边）, 离牌顶多远, 哪种, 翻不翻]
const BOARD := {
	false: {"radius": 30.0, "line": 2.6, "pad_top": 8.0, "row_x": [30.0, 28.0], "name_w": 60.0, "stage_w": 66.0, "gap": 14.0,
		"name_size": 25.0, "stage_size": 17.0, "rail": 18.0, "rail_line": 1.9, "knob": 34.0, "knob_line": 2.4, "paw": 19.0,
		"pay_h": 46.0, "pay_x": 30.0, "coin": 24.0, "spend_size": 24.0, "today_size": 17.0,
		"post": [164.0, 56.0, 36.0, 2.4, 54.0], "tuft": [44.0, 34.0],
		"tufts": [[46, 222, "tuft", false], [100, 224, "tuft_s", true], [-112, 224, "tuft_s", false], [-58, 222, "tuft", true]]},
	true: {"radius": 26.0, "line": 2.2, "pad_top": 8.0, "row_x": [22.0, 20.0], "name_w": 48.0, "stage_w": 54.0, "gap": 11.0,
		"name_size": 21.0, "stage_size": 14.5, "rail": 15.0, "rail_line": 1.6, "knob": 28.0, "knob_line": 2.0, "paw": 15.5,
		"pay_h": 43.0, "pay_x": 24.0, "coin": 21.0, "spend_size": 20.0, "today_size": 14.5,
		"post": [158.0, 74.0, 30.0, 2.2, 36.0], "tuft": [44.0, 34.0],
		"tufts": [[30, 234, "tuft", false], [74, 236, "tuft_s", true], [-74, 236, "tuft_s", false], [-30, 234, "tuft", true]]},
}  # post：桩从牌顶往下多远开始、多长、多宽、描边多粗、离牌边多远
const GREY := """
shader_type canvas_item;
uniform float amount = 0.0;
void fragment() {
	vec4 c = COLOR;  // 这里的 COLOR 已经是贴图乘过颜色的
	float g = dot(c.rgb, vec3(0.299, 0.587, 0.114));
	COLOR = vec4(mix(c.rgb, vec3(g), amount), c.a);
}
"""  # 联系不上：房子褪成灰色调

static var _art := {}
static var _halo: GradientTexture2D

var _view := Vitals.blank()
var _scene := "day"
var _wide := false
var _u := 1.0             # 整页的 1 个单位是几个逻辑像素
var _land := 0.0          # 沙丘那一条的顶在哪（逻辑像素）
var _spots := {}          # 这一屏各样东西摆在哪（_fit 算好，两层画的时候用）
var _back: Layer          # 最底下一层：天和沙丘
var _figure: TextureRect  # 她那一块
var _front: Layer         # 她前面那一层：草、木牌、指针牌
var _bold: Font
var _heavy: Font
var _chip: Paper.Sheet
var _chip_icon: EyeIcons.Icon
var _chip_head: Label
var _chip_text: Label
var _go: GoButton
var _gear: TileButton
var _tag: UpdateTag


class Layer extends Control:
	## 一层画布：画什么交给 painter（EyeHome 的 _paint_back、_paint_front）
	var painter: Callable

	func _init(paint: Callable) -> void:
		painter = paint
		mouse_filter = Control.MOUSE_FILTER_IGNORE
		set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)

	func _draw() -> void:
		painter.call(self)


class UpdateTag extends Control:
	## 齿轮左边那颗更新的贴纸（11-28）：左头一个小圆圈着图标，后面一行字。在下时是纸色，金色照下了几成从左往右涨，
	## 右头写百分之几，点它没反应；下好了整颗变金、写"装新版"带一个朝右的尖；没下成是黄的，图标换成转一圈的箭头
	signal pressed(state: EyeHome.Update)

	const PAD_LEFT := 6.0
	const PAD_RIGHT := 14.0

	var state := EyeHome.Update.NONE
	var _fraction := -1.0
	var _row := HBoxContainer.new()
	var _dot := Control.new()  # 小圆的位置，圆和图标在 _draw 里画
	var _text := Label.new()
	var _percent := Label.new()
	var _next := EyeIcons.Icon.new(EyeIcons.Glyph.NEXT, 18.0, UiStyle.EYE_HOME_COLOR_INK)
	var _down := false
	var _sink := 0.0
	var _tween: Tween

	func _init() -> void:
		visible = false
		mouse_filter = Control.MOUSE_FILTER_IGNORE
		_row.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
		_row.offset_left = PAD_LEFT
		_row.offset_right = -PAD_RIGHT
		_row.offset_bottom = -UiStyle.EYE_LIP
		_row.add_theme_constant_override("separation", UiStyle.EYE_GAP - 1)
		_row.mouse_filter = Control.MOUSE_FILTER_IGNORE
		_row.minimum_size_changed.connect(update_minimum_size)
		_row.sort_children.connect(queue_redraw)  # 小圆画在排好的位置上
		add_child(_row)
		_dot.custom_minimum_size = Vector2(UiStyle.EYE_HOME_TAG_DOT, UiStyle.EYE_HOME_TAG_DOT)
		_dot.size_flags_vertical = Control.SIZE_SHRINK_CENTER
		_dot.mouse_filter = Control.MOUSE_FILTER_IGNORE
		_row.add_child(_dot)
		for label: Label in [_text, _percent]:
			label.add_theme_font_size_override("font_size", UiStyle.EYE_HOME_TAG_SIZE)
			_row.add_child(label)
		_percent.horizontal_alignment = HORIZONTAL_ALIGNMENT_RIGHT
		_row.add_child(_next)

	func _ready() -> void:
		var bold := EyeHome.font(self, false)
		_text.add_theme_font_override("font", bold)
		_percent.add_theme_font_override("font", bold)
		_percent.custom_minimum_size.x = bold.get_string_size("100%", HORIZONTAL_ALIGNMENT_LEFT, -1.0, UiStyle.EYE_HOME_TAG_SIZE).x

	## 换一种样子；fraction 是下了几成（0～1，不知道多大时是负的，不写百分之几）
	func show_state(which: EyeHome.Update, fraction := -1.0) -> void:
		if which == state and _percent_of(fraction) == _percent_of(_fraction):
			return
		state = which
		_fraction = fraction
		visible = which != EyeHome.Update.NONE
		mouse_filter = Control.MOUSE_FILTER_IGNORE if which in [EyeHome.Update.NONE, EyeHome.Update.LOADING] else Control.MOUSE_FILTER_STOP
		var ink := UiStyle.EYE_COLOR_WARN_INK if which == EyeHome.Update.FAILED else UiStyle.EYE_HOME_COLOR_INK
		_text.text = {EyeHome.Update.READY: UiStyle.EYE_HOME_TEXT_UPDATE_READY,
			EyeHome.Update.FAILED: UiStyle.EYE_HOME_TEXT_UPDATE_FAILED}.get(which, UiStyle.EYE_HOME_TEXT_UPDATE_LOADING)
		_text.add_theme_color_override("font_color", ink)
		_percent.visible = which == EyeHome.Update.LOADING and fraction >= 0.0
		_percent.text = UiStyle.EYE_HOME_TEXT_UPDATE_PERCENT % _percent_of(fraction)
		_percent.add_theme_color_override("font_color", ink)
		_next.visible = which == EyeHome.Update.READY
		queue_redraw()

	static func _percent_of(fraction: float) -> int:
		return int(fraction * 100.0) if fraction >= 0.0 else -1

	func _get_minimum_size() -> Vector2:
		return Vector2(_row.get_combined_minimum_size().x + PAD_LEFT + PAD_RIGHT, UiStyle.EYE_HOME_GEAR + UiStyle.EYE_LIP)

	func _gui_input(event: InputEvent) -> void:
		if not (event is InputEventMouseButton and event.button_index == MOUSE_BUTTON_LEFT):
			return
		if event.pressed:
			_press(true)
		elif _down:
			_press(false)
			if Rect2(Vector2.ZERO, size).has_point(event.position):
				pressed.emit(state)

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
		var done := state == EyeHome.Update.READY
		var failed := state == EyeHome.Update.FAILED
		var line := UiStyle.EYE_COLOR_WARN_LINE if failed else UiStyle.EYE_HOME_COLOR_LINE
		Paper.draw(self, face, UiStyle.EYE_HOME_COLOR_GOLD if done else UiStyle.EYE_COLOR_WARN_FILL if failed else UiStyle.EYE_HOME_COLOR_PAPER,
			line, UiStyle.EYE_HOME_COLOR_GO_LIP if done else UiStyle.EYE_COLOR_WARN_LIP if failed else EyeHome.soft_lip(),
			lip - drop, [int(face.size.y / 2.0)])
		if state == EyeHome.Update.LOADING and _fraction > 0.0:  # 金色涨到几成：整条圆头的里子切下左边那一截
			var inner := face.grow(-UiStyle.EYE_LINE)
			var cut := Rect2(inner.position, Vector2(inner.size.x * _fraction, inner.size.y))
			for part in Geometry2D.intersect_polygons(_capsule(inner), PackedVector2Array([cut.position,
					Vector2(cut.end.x, cut.position.y), cut.end, Vector2(cut.position.x, cut.end.y)])):
				draw_colored_polygon(part, UiStyle.EYE_HOME_COLOR_GOLD)
		var c := _row.position + _dot.position + _dot.size / 2.0
		var r := UiStyle.EYE_HOME_TAG_DOT / 2.0
		draw_circle(c, r, UiStyle.EYE_HOME_COLOR_PAPER, true, -1.0, true)
		draw_arc(c, r, 0.0, TAU, 32, line, UiStyle.EYE_LINE, true)
		EyeIcons.draw(self, EyeIcons.Glyph.AGAIN if failed else EyeIcons.Glyph.DOWN, c, r * 0.5,
			UiStyle.EYE_COLOR_WARN_INK if failed else UiStyle.EYE_HOME_COLOR_INK, UiStyle.EYE_STROKE)

	## 两头是半圆的一条
	static func _capsule(rect: Rect2) -> PackedVector2Array:
		var r := rect.size.y / 2.0
		var out := PackedVector2Array()
		for k in EyeIcons.SEGMENTS + 1:
			out.append(Vector2(rect.end.x - r, rect.position.y + r) + Vector2.from_angle(-PI / 2.0 + PI * k / EyeIcons.SEGMENTS) * r)
		for k in EyeIcons.SEGMENTS + 1:
			out.append(Vector2(rect.position.x + r, rect.position.y + r) + Vector2.from_angle(PI / 2.0 + PI * k / EyeIcons.SEGMENTS) * r)
		return out


class GoButton extends Control:
	## 进面对面的那颗按钮：一块金色的牌子（平涂、描边，底下一道厚边），她的头像、三个字、一个朝右的尖。
	## 进不去时是纸色的、字淡下去、点不动
	signal pressed

	var enabled := true
	var _face: EyeMessages.Face
	var _text := Label.new()
	var _next := EyeIcons.Icon.new(EyeIcons.Glyph.NEXT, UiStyle.EYE_HOME_GO_FACE * 0.6, UiStyle.EYE_HOME_COLOR_INK)
	var _down := false
	var _sink := 0.0
	var _tween: Tween

	func _init() -> void:
		custom_minimum_size.y = UiStyle.EYE_HOME_GO_MIN
		var row := HBoxContainer.new()
		row.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
		row.offset_left = UiStyle.EYE_SPACING
		row.offset_right = -UiStyle.EYE_SPACING - 4.0
		row.offset_bottom = -UiStyle.EYE_LIP - 2.0
		row.add_theme_constant_override("separation", UiStyle.EYE_SPACING)
		row.mouse_filter = Control.MOUSE_FILTER_IGNORE
		add_child(row)
		_face = EyeMessages.Face.new(load(UiStyle.EYE_AVATAR_TEXTURE) if ResourceLoader.exists(UiStyle.EYE_AVATAR_TEXTURE) else null)
		_face.custom_minimum_size = Vector2(UiStyle.EYE_HOME_GO_FACE, UiStyle.EYE_HOME_GO_FACE)
		_face.size_flags_vertical = Control.SIZE_SHRINK_CENTER
		row.add_child(_face)
		_text.text = UiStyle.EYE_HOME_TEXT_GO
		_text.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		_text.add_theme_font_size_override("font_size", UiStyle.EYE_HOME_GO_SIZE)
		row.add_child(_text)
		row.add_child(_next)
		set_enabled(true)

	func _ready() -> void:
		_text.add_theme_font_override("font", EyeHome.font(self, true))

	func set_enabled(on: bool) -> void:
		enabled = on
		var ink := UiStyle.EYE_HOME_COLOR_INK if on else UiStyle.EYE_HOME_COLOR_STALE_INK
		_text.add_theme_color_override("font_color", ink)
		_next.paint(EyeIcons.Glyph.NEXT, ink)
		_face.modulate = Color.WHITE if on else Color(1.0, 1.0, 1.0, UiStyle.EYE_HOME_STALE_ALPHA)
		queue_redraw()

	func _gui_input(event: InputEvent) -> void:
		if not enabled or not (event is InputEventMouseButton and event.button_index == MOUSE_BUTTON_LEFT):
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
		var lip := UiStyle.EYE_LIP + 2.0
		var drop := _sink * (lip - 1.0)
		var face := Rect2(Vector2(0.0, drop), size - Vector2(0.0, lip))
		var radius := [mini(UiStyle.EYE_HOME_GO_RADIUS, int(face.size.y / 2.0))]
		var line := UiStyle.EYE_HOME_COLOR_LINE if enabled else UiStyle.EYE_HOME_COLOR_OFF_LINE
		Paper.draw(self, face, UiStyle.EYE_HOME_COLOR_GOLD if enabled else UiStyle.EYE_HOME_COLOR_OFF_FILL, line,
			UiStyle.EYE_HOME_COLOR_GO_LIP if enabled else UiStyle.EYE_HOME_COLOR_OFF_LIP, lip - drop, radius)


func _ready() -> void:
	set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	_bold = font(self, false)
	_heavy = font(self, true)
	_back = Layer.new(_paint_back)
	add_child(_back)
	_figure = TextureRect.new()
	_figure.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
	_figure.stretch_mode = TextureRect.STRETCH_SCALE
	_figure.mouse_filter = Control.MOUSE_FILTER_IGNORE
	var grey := ShaderMaterial.new()
	grey.shader = Shader.new()
	grey.shader.code = GREY
	_figure.material = grey
	add_child(_figure)
	_front = Layer.new(_paint_front)
	add_child(_front)

	_chip = Paper.Sheet.new()
	_chip.lip = 0.0
	_chip.pad(Vector2(UiStyle.EYE_SPACING + 2.0, 5.0))
	add_child(_chip)
	var line := HBoxContainer.new()
	line.add_theme_constant_override("separation", UiStyle.EYE_GAP)
	_chip.add_child(line)
	_chip_icon = EyeIcons.Icon.new(EyeIcons.Glyph.WARN, 20.0, UiStyle.EYE_COLOR_WARN_INK)
	line.add_child(_chip_icon)
	_chip_head = Label.new()
	line.add_child(_chip_head)
	_chip_text = Label.new()
	_chip_text.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_chip_text.clip_text = true
	_chip_text.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	line.add_child(_chip_text)
	for label: Label in [_chip_head, _chip_text]:
		label.add_theme_font_size_override("font_size", UiStyle.EYE_FONT_SIZE_SMALL)
		label.add_theme_font_override("font", _bold)

	_go = GoButton.new()
	_go.pressed.connect(func() -> void: go_pressed.emit())
	add_child(_go)
	_gear = TileButton.new()
	_gear.radius = int(UiStyle.EYE_HOME_GEAR / 2.0)
	_gear.look(EyeIcons.Glyph.GEAR, UiStyle.EYE_HOME_COLOR_PAPER, UiStyle.EYE_HOME_COLOR_INK, UiStyle.EYE_HOME_COLOR_LINE, soft_lip())
	_gear.pressed.connect(func() -> void: settings_pressed.emit())
	add_child(_gear)
	_tag = UpdateTag.new()
	_tag.pressed.connect(func(state: Update) -> void: update_pressed.emit(state))
	_tag.minimum_size_changed.connect(_fit)
	_tag.visibility_changed.connect(_fit)
	add_child(_tag)
	resized.connect(_fit)
	show_summary(Vitals.blank(), null, Daylight.night())


## 摘要页的字：资源圆体的子集，粗体和特粗两档（heavy 是特粗：她在干什么那行、按钮上的字）；子集里没有的字退回界面原来的字
static func font(from: Control, heavy: bool) -> Font:
	var path := UiStyle.EYE_HOME_FONT_HEAVY if heavy else UiStyle.EYE_HOME_FONT_BOLD
	if not ResourceLoader.exists(path):
		return from.get_theme_default_font()
	var out := FontVariation.new()
	out.base_font = load(path)
	out.fallbacks = [from.get_theme_default_font()]
	return out


## 纸色的小件（齿轮、更新贴纸）底下那道厚边：一道半透明的棕
static func soft_lip() -> Color:
	return Color(UiStyle.EYE_HOME_COLOR_LINE, 0.28)


# ---- 喂状态 ----

## 画这一份（Vitals.digest 挑好的；还没问到时是 Vitals.blank()）。picture 是她屋里那一块（或房子外面）这会儿那张，
## 没拿到给 null；night 是这会儿是不是夜里（Daylight.night()）。联系不上时天是灰的，不分白天夜里
func show_summary(view: Dictionary, picture: Texture2D, night: bool) -> void:
	_view = view
	_scene = "dead" if view["stale"] else "night" if night else "day"
	_figure.texture = picture
	_figure.visible = picture != null
	(_figure.material as ShaderMaterial).set_shader_parameter("amount", UiStyle.EYE_HOME_STALE_GREY if view["stale"] else 0.0)

	var chip: Dictionary = view["chip"]
	_chip.visible = not chip.is_empty()
	if not chip.is_empty():
		var bad: bool = chip["bad"]
		var chip_ink := UiStyle.EYE_COLOR_BAD_INK if bad else UiStyle.EYE_COLOR_WARN_INK
		_chip.fill = UiStyle.EYE_COLOR_BAD_FILL if bad else UiStyle.EYE_COLOR_WARN_FILL
		_chip.line = UiStyle.EYE_COLOR_BAD_INK if bad else UiStyle.EYE_COLOR_WARN_LINE
		_chip.queue_redraw()
		_chip_icon.paint(EyeIcons.Glyph.WARN, chip_ink)
		_chip_head.text = chip["head"]
		_chip_head.visible = chip["head"] != ""
		_chip_head.add_theme_color_override("font_color", chip_ink)
		_chip_text.text = chip["text"]
		_chip_text.add_theme_color_override("font_color", chip_ink)
	_go.set_enabled(view["can_enter"])
	_fit()


## 更新那颗贴纸换一种样子（phone.gd 照 Updater 的信号喂）；fraction 是下了几成，不知道时是负的
func show_update(state: Update, fraction := -1.0) -> void:
	_tag.show_state(state, fraction)


func update_state() -> Update:
	return _tag.state


# ---- 摆 ----

## 照屏幕横竖把每样东西摆好。数都是网页那张稿子上的（单位），竖着从底边往上量：屏比稿子高出来的那截是天。
## 横着：左边那一组（她、木牌）往中间靠一点，右边那一列贴着右边
func _fit() -> void:
	if _tag == null:
		return
	var w := size.x
	var h := size.y
	_wide = w > h
	var house: bool = _view["scene"] == Vitals.SCENE_HOUSE
	var gear := Vector2(UiStyle.EYE_HOME_GEAR, UiStyle.EYE_HOME_GEAR + UiStyle.EYE_LIP)
	_gear.size = gear
	_chip.size = Vector2.ZERO  # 先缩回最小的高度，下面再给宽度
	var chip_h := _chip.get_combined_minimum_size().y
	_spots = {}
	if _wide:
		_u = minf(w / UiStyle.EYE_HOME_WIDE.x, h / UiStyle.EYE_HOME_WIDE.y)
		var u := _u
		var left := (w - UiStyle.EYE_HOME_WIDE.x * u) * 0.4  # 屏比稿子宽出来的那截：左边那一组往右挪四成
		var at := func(x: float, y: float) -> Vector2: return Vector2(left + x * u, h - (UiStyle.EYE_HOME_WIDE.y - y) * u)
		var right := func(x: float) -> float: return w - (UiStyle.EYE_HOME_WIDE.x - x) * u
		_land = h - 120.0 * u
		_spots["sky_x"] = w / UiStyle.EYE_HOME_WIDE.x
		_spots["glow"] = Rect2(at.call(252.0, 236.0) - Vector2(310.0, 220.0) * u, Vector2(620.0, 440.0) * u)
		_spots["pool"] = Rect2(at.call(258.0, 396.0) - Vector2(230.0, 32.0) * u, Vector2(460.0, 64.0) * u)
		_figure.size = Vector2(470.0, 470.0) * u if house else Vector2(506.0, 506.0 / 1.5) * u
		_figure.position = at.call(250.0, -6.0) - Vector2(235.0 * u, 0.0) if house else at.call(252.0, 68.0) - Vector2(253.0 * u, 0.0)
		_spots["tuft"] = at.call(440.0, 412.0)
		_spots["sign"] = [at.call(12.0, 266.0), u, 60.0, [[98.0, 166.0], [136.0, 168.0]]]
		_spots["board"] = Rect2(Vector2(right.call(500.0), h - (UiStyle.EYE_HOME_WIDE.y - 162.0) * u), Vector2(268.0, 176.0) * u)
		_gear.position = Vector2(w - 18.0 * u - gear.x, maxf(26.0 * u, UiStyle.EYE_MARGIN) - 4.0)
		_go.size = Vector2(_gear.position.x - 12.0 * u - right.call(468.0), clampf(72.0 * u, UiStyle.EYE_HOME_GO_MIN, UiStyle.EYE_HOME_GO_HEIGHT) + UiStyle.EYE_LIP + 2.0)
		_go.position = Vector2(right.call(468.0), _gear.position.y - (_go.size.y - gear.y) / 2.0)
		_chip.size = Vector2(w - 18.0 * u - right.call(468.0), chip_h)
		_chip.position = Vector2(right.call(468.0), _go.position.y + _go.size.y + 6.0 * u)
		_tag.size = _tag.get_combined_minimum_size()
		_tag.position = Vector2(_go.position.x - 12.0 * u - _tag.size.x, _gear.position.y)
	else:
		_u = minf(w / UiStyle.EYE_HOME_WIDTH, h / UiStyle.EYE_HOME_TALL_MIN)
		var u := _u
		var left := (w - UiStyle.EYE_HOME_WIDTH * u) / 2.0
		# 屏比稿子长出来的那截：先把她那一块放大（最多到 GROW 倍，脚下那条线不动、往上长），剩下的一半让她、木牌、指针牌整组往上提，
		# 另一半留在指针牌和按钮之间的沙上；16:9 的屏没有多出来的，和稿子一样
		var spare := maxf(0.0, h / u - TALL)
		var grow := minf(GROW, 1.0 + spare / 301.0)
		var lift := (spare - 301.0 * (grow - 1.0)) * 0.5 * u
		var at := func(x: float, y: float) -> Vector2: return Vector2(left + x * u, h - (TALL - y) * u - lift)
		_land = h - (TALL - 340.0) * u - lift
		_spots["sky_x"] = u
		_spots["sky_left"] = left
		_spots["glow"] = Rect2(at.call(236.0, 236.0) - Vector2(290.0, 260.0) * u, Vector2(580.0, 520.0) * u)
		_spots["pool"] = Rect2(at.call(250.0, 392.0) - Vector2(210.0, 32.0) * u, Vector2(420.0, 64.0) * u)
		_figure.size = (Vector2(440.0, 440.0) if house else Vector2(452.0, 452.0 / 1.5)) * u * grow
		var foot: Vector2 = at.call(240.0, 460.0) if house else at.call(231.0, 82.0 + 452.0 / 1.5)  # 图的底边正中，放大时它不动
		_figure.position = foot - Vector2(_figure.size.x / 2.0, _figure.size.y)
		_spots["tuft"] = at.call(428.0, 410.0)
		var k := u * SIGN_SCALE
		_spots["sign"] = [Vector2(left + 9.0 * k, h - TALL * u + 342.0 * k - lift), k, 46.0, [[98.0, 151.0], [136.0, 153.0]]]
		_spots["board"] = Rect2(at.call(18.0, 446.0), Vector2(424.0, 184.0) * u)
		var side := left + 18.0 * u
		_go.size = Vector2(w - side * 2.0, clampf(70.0 * u, UiStyle.EYE_HOME_GO_MIN, UiStyle.EYE_HOME_GO_HEIGHT) + UiStyle.EYE_LIP + 2.0)
		_go.position = Vector2(side, h - 20.0 * u - _go.size.y)
		_chip.size = Vector2(w - side * 2.0, chip_h)
		_chip.position = Vector2(side, _go.position.y - 6.0 * u - chip_h)
		_gear.position = Vector2(w - left - 16.0 * u - gear.x, maxf(16.0 * u, UiStyle.EYE_MARGIN))
		_tag.size = _tag.get_combined_minimum_size()
		_tag.position = Vector2(_gear.position.x - UiStyle.EYE_GAP - _tag.size.x, _gear.position.y)
	_chip.radius = [int(chip_h / 2.0)]
	_back.queue_redraw()
	_front.queue_redraw()


# ---- 画 ----

## 最底下一层：天、云、爪印、亮点（夜里多月亮和星星）、她背后那团光、远近两道沙丘、她脚下那团影
func _paint_back(ci: CanvasItem) -> void:
	var colors: Dictionary = UiStyle.EYE_HOME_SCENES[_scene]
	var u := _u
	var w := size.x
	var h := size.y
	var sky: Array = colors["sky"]
	var fade := h * 0.78
	ci.draw_polygon(PackedVector2Array([Vector2.ZERO, Vector2(w, 0.0), Vector2(w, fade), Vector2(0.0, fade)]),
		PackedColorArray([sky[0], sky[0], sky[1], sky[1]]))
	ci.draw_rect(Rect2(0.0, fade, w, h - fade), sky[1])
	var heaven: Dictionary = HEAVEN[_wide]
	var sx: float = _spots.get("sky_x", u)   # 天上的东西横着铺满：稿子的 1 个单位在这块屏上是几个像素
	var x0: float = _spots.get("sky_left", 0.0)
	var cloud := art("cloud_" + _scene)
	for c: Array in heaven["clouds"]:
		var wide: float = c[2] * u
		var y: float = _land - c[1] * u if c[4] else c[1] * u
		if cloud != null:
			ci.draw_texture_rect(cloud, Rect2(x0 + c[0] * sx, y, wide, wide * cloud.get_height() / cloud.get_width()), false,
				Color(1.0, 1.0, 1.0, float(colors["cloud"]) * float(c[3])))
	for p: Array in heaven["paws"]:
		ci.draw_set_transform(Vector2(x0 + p[0] * sx, p[1] * u) + Vector2(13.0, 13.0) * u, deg_to_rad(float(p[2])))
		EyeIcons.draw(ci, EyeIcons.Glyph.PAW, Vector2.ZERO, 13.0 * u, Color(colors["paw"], 0.8), 1.0)
		ci.draw_set_transform(Vector2.ZERO)
	var spark := art("spark")
	for s: Array in heaven["sparks"]:
		if spark != null:
			ci.draw_texture_rect(spark, Rect2(x0 + s[0] * sx, s[1] * u, s[2] * u, s[2] * u), false, colors["star"])
	if _scene == "night":
		for s: Array in heaven["stars"]:
			ci.draw_circle(Vector2(x0 + s[0] * sx, s[1] * u), 1.5 * u, colors["star"], true, -1.0, true)
		_moon(ci, Vector2(x0 + heaven["moon"][0] * sx, heaven["moon"][1] * u), 46.0 * u)
	ci.draw_texture_rect(halo(), _spots["glow"], false, colors["glow"])

	# 沙丘：照网页那张 1180×131 的图，横着拉满、竖着按单位
	var kx := w / 1180.0
	var place := func(x: float, y: float) -> Vector2: return Vector2(x * kx, _land + y * u)
	var far_left := _curve(place.call(0, 40), place.call(110, 26), place.call(230, 30), place.call(372, 54))
	far_left.append_array([place.call(420, 80), place.call(0, 80)])
	ci.draw_colored_polygon(far_left, colors["far"])
	var far_right := _curve(place.call(790, 58), place.call(900, 30), place.call(1050, 18), place.call(1180, 28))
	far_right.append_array([place.call(1180, 80), place.call(760, 80)])
	ci.draw_colored_polygon(far_right, colors["far"])
	var crest := _curve(place.call(0, 66), place.call(150, 54), place.call(330, 34), place.call(590, 30))
	crest.append_array(_curve(place.call(590, 30), place.call(850, 34), place.call(1030, 52), place.call(1180, 64)).slice(1))
	var dune: Array = colors["dune"]
	var foot := _land + 131.0 * u
	for k in crest.size() - 1:  # 一竖条一竖条地铺：上浅下深
		var a := crest[k]
		var b := crest[k + 1]
		ci.draw_polygon(PackedVector2Array([a, b, Vector2(b.x, foot), Vector2(a.x, foot)]), PackedColorArray([
			(dune[0] as Color).lerp(dune[1], (a.y - _land) / (131.0 * u)), (dune[0] as Color).lerp(dune[1], (b.y - _land) / (131.0 * u)), dune[1], dune[1]]))
	ci.draw_rect(Rect2(0.0, foot - 1.0, w, maxf(0.0, h - foot + 1.0)), dune[1])
	ci.draw_polyline(crest, colors["rim"], 2.0, true)
	for r: Array in [[70, 100, 132, -9], [936, 94, 150, -10], [470, 116, 170, -7]]:  # 风纹：一道道浅弧
		var from: Vector2 = place.call(r[0], r[1])
		var to: Vector2 = place.call(r[0] + r[2], r[1] - (2 if r[3] != -7 else 0))
		var mid: Vector2 = place.call(r[0] + r[2] * 0.45, r[1] + r[3])
		var arc := PackedVector2Array()
		for k in CURVE_STEPS + 1:
			var t := float(k) / CURVE_STEPS
			arc.append(from.lerp(mid, t).lerp(mid.lerp(to, t), t))
		ci.draw_polyline(arc, Color(colors["ripple"], 0.7), 1.5, true)
	if _figure.visible:
		ci.draw_texture_rect(halo(), _spots["pool"], false, colors["pool"])


## 她前面那一层：她右边沙上的一簇草、字的木牌、指针牌
func _paint_front(ci: CanvasItem) -> void:
	var u := _u
	if _figure.visible:
		_tuft(ci, "tuft", _spots["tuft"], 58.0 * u, true)
	if _view["label"] != "":
		_paint_sign(ci)
	if not (_view["gauges"] as Array).is_empty():
		_paint_board(ci)


## 字的木牌：桩、木牌的图、上面一行她在干什么（两边各一个爪印），下面一条到几点（或者一句做了多久），桩脚两簇草
func _paint_sign(ci: CanvasItem) -> void:
	var origin: Vector2 = _spots["sign"][0]
	var k: float = _spots["sign"][1]   # 木牌自己的 1 个单位
	var post_h: float = _spots["sign"][2]
	var at := func(x: float, y: float) -> Vector2: return origin + Vector2(x, y) * k
	_post(ci, Rect2(at.call(SIGN_SIZE.x / 2.0 - 15.0, 104.0), Vector2(30.0, post_h) * k), 1.8 * k)
	var frame := art("sign")
	if frame != null:
		ci.draw_texture_rect(frame, Rect2(origin, SIGN_SIZE * k), false)
	var ink := UiStyle.EYE_HOME_COLOR_BAD if _view["stale"] else UiStyle.EYE_HOME_COLOR_INK
	var until: String = _view["until"]
	var note: String = _view["note"] if until == "" else ""
	var face_top := 18.0 + 4.0
	var title_bottom := 102.0   # 纸面的底
	if until != "":
		title_bottom = 67.0
		var pill := Rect2(at.call(14.0, 67.0), Vector2(203.0, 31.0) * k)
		ci.draw_style_box(_box(UiStyle.EYE_HOME_COLOR_PAPER, UiStyle.EYE_HOME_COLOR_PILL_LINE, 10.5 * k, 1.3 * k), pill)
		var cy := pill.get_center().y
		var x := pill.position.x + 10.0 * k
		EyeIcons.draw(ci, EyeIcons.Glyph.ARROW, Vector2(x + 6.75 * k, cy), 6.75 * k, UiStyle.EYE_HOME_COLOR_INK_SOFT, maxf(1.5, 2.0 * k))
		x += (13.5 + 6.0) * k
		var size_time := int(roundf(15.5 * k))
		_write(ci, _bold, until, Vector2(x, cy), size_time, UiStyle.EYE_HOME_COLOR_INK)
		x += _bold.get_string_size(until, HORIZONTAL_ALIGNMENT_LEFT, -1.0, size_time).x + 6.0 * k
		var bar := Rect2(x, cy - 5.5 * k, pill.end.x - 10.0 * k - x, 11.0 * k)
		if bar.size.x > 8.0 * k:
			ci.draw_style_box(_box(UiStyle.EYE_HOME_COLOR_BAR, Color.TRANSPARENT, 5.5 * k, 0.0), bar)
			var progress: float = _view["progress"]
			if progress > 0.0:
				ci.draw_style_box(_box(UiStyle.EYE_HOME_COLOR_GOLD, Color.TRANSPARENT, 5.5 * k, 0.0),
					Rect2(bar.position, Vector2(maxf(bar.size.y, bar.size.x * minf(progress, 1.0)), bar.size.y)))
			ci.draw_style_box(_box(Color.TRANSPARENT, UiStyle.EYE_HOME_COLOR_BAR_LINE, 5.5 * k, 1.3 * k), bar)
	elif note != "":
		title_bottom = 64.0
		ci.draw_line(at.call(10.5, 64.0), at.call(SIGN_SIZE.x - 10.5, 64.0), UiStyle.EYE_HOME_COLOR_RULE, maxf(1.0, 1.3 * k), true)
		var size_note := 19.5
		while size_note > 12.6 and _bold.get_string_size(note, HORIZONTAL_ALIGNMENT_LEFT, -1.0, int(roundf(size_note * k))).x > 198.0 * k:
			size_note -= 1.0
		_write(ci, _bold, note, at.call(SIGN_SIZE.x / 2.0, 82.5), int(roundf(maxf(size_note, 12.6) * k)), UiStyle.EYE_HOME_COLOR_INK, 0.5)

	# 她在干什么：字加两个爪印要落在牌面两边留的空以内，放不下就小一号
	var label: String = _view["label"]
	var level := 0
	var text_size := 0
	var paw := 0.0
	var gap := 0.0
	var total := 0.0
	for n in TITLE_SIZES.size():
		level = n
		text_size = int(roundf(float(TITLE_SIZES[n]) * k))
		paw = maxf(float(TITLE_SIZES[n]) * (0.5 if n < 3 else 0.58), 15.0 if n < 3 else 13.0) * k
		gap = (7.0 if n < 2 else 6.0 if n == 2 else 4.0) * k
		total = _heavy.get_string_size(label, HORIZONTAL_ALIGNMENT_LEFT, -1.0, text_size).x + (paw + gap) * 2.0
		if total <= (210.0 - (14.0 if n < 3 else 12.0)) * k:
			break
	var cy_title := origin.y + (face_top + title_bottom) / 2.0 * k
	var x_title := origin.x + SIGN_SIZE.x / 2.0 * k - total / 2.0
	EyeIcons.draw(ci, EyeIcons.Glyph.PAW, Vector2(x_title + paw / 2.0, cy_title), paw / 2.0, UiStyle.EYE_HOME_COLOR_GOLD, 1.0)
	_write(ci, _heavy, label, Vector2(x_title + paw + gap, cy_title), text_size, ink)
	EyeIcons.draw(ci, EyeIcons.Glyph.PAW, Vector2(x_title + total - paw / 2.0, cy_title), paw / 2.0, UiStyle.EYE_HOME_COLOR_GOLD, 1.0)
	var tufts: Array = _spots["sign"][3]
	_tuft(ci, "tuft_s", at.call(tufts[0][0], tufts[0][1]), 34.0 * k, false)
	_tuft(ci, "tuft", at.call(tufts[1][0], tufts[1][1]), 44.0 * k, true)


## 指针牌：两根桩，一块纸面的板（描边、底下一道厚边），三行指针，一道虚线，今天花的钱；桩脚各两簇草
func _paint_board(ci: CanvasItem) -> void:
	var u := _u
	var d: Dictionary = BOARD[_wide]
	var rect: Rect2 = _spots["board"]
	var stale: bool = _view["stale"]
	var post: Array = d["post"]
	for x: float in [rect.position.x + post[4] * u, rect.end.x - (post[4] + post[2]) * u]:
		_post(ci, Rect2(x, rect.position.y + post[0] * u, post[2] * u, post[1] * u), post[3] * u)
	var radius: float = d["radius"] * u
	var line: float = d["line"] * u
	ci.draw_style_box(_box(UiStyle.EYE_HOME_COLOR_LINE, Color.TRANSPARENT, radius, 0.0), Rect2(rect.position + Vector2(0.0, 6.8 * u), rect.size))
	ci.draw_style_box(_box(UiStyle.EYE_HOME_COLOR_BOARD_LIP, Color.TRANSPARENT, radius, 0.0), Rect2(rect.position + Vector2(0.0, 4.2 * u), rect.size))
	ci.draw_style_box(_box(UiStyle.EYE_HOME_COLOR_PAPER, UiStyle.EYE_HOME_COLOR_LINE, radius, line), rect)

	var gauges: Array = _view["gauges"]
	var top: float = rect.position.y + line + d["pad_top"] * u
	var pay_h: float = d["pay_h"] * u
	var row_h: float = (rect.end.y - line - pay_h - top) / maxf(1.0, gauges.size())
	var x_name: float = rect.position.x + d["row_x"][0] * u
	var x_end: float = rect.end.x - d["row_x"][1] * u
	var x_rail: float = x_name + (d["name_w"] + d["gap"]) * u
	var rail_w: float = x_end - (d["stage_w"] + d["gap"]) * u - x_rail
	var soft := UiStyle.EYE_HOME_COLOR_STALE_INK if stale else UiStyle.EYE_HOME_COLOR_INK_SOFT
	for n in gauges.size():
		var gauge: Dictionary = gauges[n]
		var cy: float = top + row_h * (n + 0.5)
		_write(ci, _bold, gauge["name"], Vector2(x_name, cy), int(roundf(d["name_size"] * u)),
			UiStyle.EYE_HOME_COLOR_STALE_INK if stale else UiStyle.EYE_HOME_COLOR_INK)
		var thick: float = d["rail"] * u
		var rail := Rect2(x_rail, cy - thick / 2.0, rail_w, thick)
		var r := thick / 2.0
		ci.draw_style_box(_box(UiStyle.EYE_HOME_COLOR_PAPER, Color.TRANSPARENT, r, 0.0), rail)
		if not stale:  # 两头的黄区是到头了，中间那段蓝的是舒服；只有一头的（脑子）黄区只在左边
			ci.draw_style_box(_box(UiStyle.EYE_HOME_COLOR_ZONE_END, Color.TRANSPARENT, r, 0.0, [true, false, false, true]),
				Rect2(rail.position, Vector2(rail.size.x * 0.2, thick)))
			if not gauge["one"]:
				ci.draw_rect(Rect2(rail.position.x + rail.size.x * 0.4, rail.position.y, rail.size.x * 0.2, thick), UiStyle.EYE_HOME_COLOR_ZONE_CALM)
				ci.draw_style_box(_box(UiStyle.EYE_HOME_COLOR_ZONE_END, Color.TRANSPARENT, r, 0.0, [false, true, true, false]),
					Rect2(rail.position.x + rail.size.x * 0.8, rail.position.y, rail.size.x * 0.2, thick))
		ci.draw_style_box(_box(Color.TRANSPARENT, UiStyle.EYE_HOME_COLOR_RAIL_LINE, r, d["rail_line"] * u), rail)
		var tone: String = gauge.get("tone", "")
		var knob_r: float = d["knob"] * u / 2.0
		var knob_line: float = d["knob_line"] * u
		var c := Vector2(rail.position.x + rail.size.x * clampf(float(gauge["value"]), 5.0, 95.0) / 100.0, cy)
		var fill := UiStyle.EYE_HOME_COLOR_GOLD
		var rim := UiStyle.EYE_HOME_COLOR_GOLD_DEEP
		var pad_ink := UiStyle.EYE_HOME_COLOR_KNOB_INK
		var word := soft
		if stale:
			fill = UiStyle.EYE_HOME_COLOR_STALE_KNOB
			rim = UiStyle.EYE_HOME_COLOR_STALE_LINE
			pad_ink = UiStyle.EYE_HOME_COLOR_STALE_LINE
		elif tone == "bad":
			fill = UiStyle.EYE_HOME_COLOR_HOT
			rim = UiStyle.EYE_HOME_COLOR_HOT_DEEP
			word = UiStyle.EYE_HOME_COLOR_BAD
		elif tone == "warn":
			fill = UiStyle.EYE_HOME_COLOR_WARN
			rim = UiStyle.EYE_HOME_COLOR_WARN_DEEP
			word = UiStyle.EYE_HOME_COLOR_WARN_DEEP
		ci.draw_circle(c, knob_r, fill, true, -1.0, true)
		ci.draw_arc(c, knob_r - knob_line / 2.0, 0.0, TAU, 48, rim, knob_line, true)
		EyeIcons.draw(ci, EyeIcons.Glyph.PAW, c + Vector2(0.0, 0.5 * u), d["paw"] * u / 2.0, pad_ink, 1.0)
		_write(ci, _bold, gauge["stage"], Vector2(x_end, cy), int(roundf(d["stage_size"] * u)), word, 1.0)

	var pay_top: float = rect.end.y - line - pay_h
	var x_pay: float = rect.position.x + d["pay_x"] * u
	var x_pay_end: float = rect.end.x - d["pay_x"] * u
	ci.draw_dashed_line(Vector2(x_pay - 4.0 * u, pay_top + 2.0 * u), Vector2(x_pay_end + 4.0 * u, pay_top + 2.0 * u),
		UiStyle.EYE_HOME_COLOR_DASH, maxf(1.0, 1.8 * u), 4.0 * u, true, true)
	var cy_pay: float = pay_top + 2.0 * u + (pay_h - 5.0 * u) / 2.0
	var coin_r: float = d["coin"] * u / 2.0
	ci.draw_circle(Vector2(x_pay + coin_r, cy_pay), coin_r, UiStyle.EYE_HOME_COLOR_GOLD, true, -1.0, true)
	ci.draw_arc(Vector2(x_pay + coin_r, cy_pay), coin_r - 0.9 * u, 0.0, TAU, 40, UiStyle.EYE_HOME_COLOR_GOLD_DEEP, 1.8 * u, true)
	_write(ci, _bold, "$", Vector2(x_pay + coin_r, cy_pay), int(roundf(coin_r * 1.15)), UiStyle.EYE_HOME_COLOR_KNOB_INK, 0.5)
	var spend: String = _view["spend"]
	_write(ci, _bold, spend, Vector2(x_pay + coin_r * 2.0 + 9.0 * u, cy_pay), int(roundf(d["spend_size"] * u)),
		UiStyle.EYE_HOME_COLOR_STALE_INK if stale else UiStyle.EYE_HOME_COLOR_NUMBER)
	_write(ci, _bold, UiStyle.EYE_HOME_TEXT_TODAY, Vector2(x_pay_end, cy_pay), int(roundf(d["today_size"] * u)), UiStyle.EYE_HOME_COLOR_INK_SOFT, 1.0)

	var sizes: Array = d["tuft"]
	for t: Array in d["tufts"]:
		var x: float = rect.position.x + t[0] * u if t[0] >= 0 else rect.end.x + t[0] * u
		_tuft(ci, t[2], Vector2(x, rect.position.y + t[1] * u), (sizes[0] if t[2] == "tuft" else sizes[1]) * u, t[3])


# ---- 画的时候用的小件 ----

## 导出的矢量图（木牌、草、云、亮点）
static func art(name: String) -> Texture2D:
	if not _art.has(name):
		var path := UiStyle.EYE_HOME_ART + name + ".svg"
		_art[name] = load(path) if ResourceLoader.exists(path) else null
	return _art[name]


## 一团往外淡出去的光（白的，颜色画的时候染）：她背后那团、她脚下那团影
static func halo() -> Texture2D:
	if _halo == null:
		var ramp := Gradient.new()
		ramp.set_color(0, Color.WHITE)
		ramp.set_color(1, Color(1.0, 1.0, 1.0, 0.0))
		_halo = GradientTexture2D.new()
		_halo.gradient = ramp
		_halo.fill = GradientTexture2D.FILL_RADIAL
		_halo.fill_from = Vector2(0.5, 0.5)
		_halo.fill_to = Vector2(1.0, 0.5)
		_halo.width = 128
		_halo.height = 128
	return _halo


## 一簇草：root 是根部中点，wide 是草本身多宽（图里还带一圈影子），flip 左右翻
func _tuft(ci: CanvasItem, kind: String, root: Vector2, wide: float, flip: bool) -> void:
	var picture := art("%s_%s" % [kind, _scene])
	if picture == null:
		return
	var full: float = wide * TUFT_ART[kind][1]
	var tall := full * picture.get_height() / picture.get_width()
	var top: float = root.y - tall * TUFT_ART[kind][0]
	ci.draw_texture_rect(picture, Rect2(root.x - full / 2.0, top, -full if flip else full, tall), false)  # 宽给负的就是左右翻，位置不变


## 一根木桩：平涂、描边，右边一道木纹，底下两个角圆一点
func _post(ci: CanvasItem, rect: Rect2, line: float) -> void:
	ci.draw_style_box(_box(UiStyle.EYE_HOME_COLOR_POST, UiStyle.EYE_HOME_COLOR_LINE, 4.0 * _u, line, [false, false, true, true]), rect)
	ci.draw_rect(Rect2(rect.position.x + rect.size.x * 0.62, rect.position.y + line, rect.size.x * 0.05, rect.size.y - line * 2.0),
		UiStyle.EYE_HOME_COLOR_POST_GRAIN)


## 一块圆角的色块带一圈线；corners 是哪几个角是圆的（左上、右上、右下、左下），不给就是四个都圆
static func _box(fill: Color, line: Color, radius: float, width: float, corners := [true, true, true, true]) -> StyleBoxFlat:
	var sb := StyleBoxFlat.new()
	sb.bg_color = fill
	sb.border_color = line
	sb.set_border_width_all(maxi(1, int(roundf(width))) if line.a > 0.0 and width > 0.0 else 0)
	var r := int(roundf(radius))
	sb.corner_radius_top_left = r if corners[0] else 0
	sb.corner_radius_top_right = r if corners[1] else 0
	sb.corner_radius_bottom_right = r if corners[2] else 0
	sb.corner_radius_bottom_left = r if corners[3] else 0
	sb.anti_aliasing = true
	return sb


## 写一行字：at 是这一行的竖直正中；align 是 at 在这行字的哪（0 左头、0.5 正中、1 右头）
static func _write(ci: CanvasItem, with: Font, text: String, at: Vector2, font_size: int, color: Color, align := 0.0) -> void:
	if text == "" or font_size <= 0:
		return
	var wide := with.get_string_size(text, HORIZONTAL_ALIGNMENT_LEFT, -1.0, font_size).x
	var base := at.y + (with.get_ascent(font_size) - with.get_descent(font_size)) / 2.0
	ci.draw_string(with, Vector2(at.x - wide * align, base), text, HORIZONTAL_ALIGNMENT_LEFT, -1.0, font_size, color)


## 夜里那弯月亮（at 是它那一格的左上角，side 是那一格多大）：一个圆减掉右上偏一点的另一个圆，外面一圈淡淡的光
func _moon(ci: CanvasItem, at: Vector2, side: float) -> void:
	var k := side / 40.0
	var c := at + Vector2(20.5, 21.0) * k
	ci.draw_texture_rect(halo(), Rect2(c - Vector2(34.0, 34.0) * k, Vector2(68.0, 68.0) * k), false, Color(UiStyle.EYE_HOME_COLOR_MOON, 0.28))
	var disc := PackedVector2Array()
	var bite := PackedVector2Array()
	for n in 48:
		var d := Vector2.from_angle(TAU * n / 48.0)
		disc.append(c + d * 16.5 * k)
		bite.append(c + Vector2(10.3, -5.4) * k + d * 13.0 * k)
	for part in Geometry2D.clip_polygons(disc, bite):
		ci.draw_colored_polygon(part, UiStyle.EYE_HOME_COLOR_MOON)
		var edge := part.duplicate()
		edge.append(part[0])
		ci.draw_polyline(edge, UiStyle.EYE_HOME_COLOR_MOON, 1.0, true)


## 一段三次曲线切成一串点
static func _curve(a: Vector2, b: Vector2, c: Vector2, d: Vector2) -> PackedVector2Array:
	var out := PackedVector2Array()
	for k in CURVE_STEPS + 1:
		var t := float(k) / CURVE_STEPS
		var s := 1.0 - t
		out.append(a * s * s * s + b * 3.0 * s * s * t + c * 3.0 * s * t * t + d * t * t * t)
	return out
