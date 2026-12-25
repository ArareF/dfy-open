class_name AwayHouse
extends Control
## 她不在这台时，画在她位置上的小房子（11-22，取代原来的狐火）：一栋单坡顶的一户建，四周是笔触、没有硬边。
## 玻璃只反光，看不到她；要看她，单击房子（屋里那一层是 RoomView）。夜里换成夜里那张（照这台的钟，和她睡没睡无关）。
## 玄关那盏门灯的颜色说这台现在怎样（原来狐火的五种颜色）：亮（他在）和不在（自动熄）会慢慢呼吸，
## 手动熄、隐私、断开是静止的；断开时整栋房子灰下去。双击敲门时门灯亮一下。

enum Look { ON, AWAY, MANUAL, PRIVACY, OFFLINE }

var _look := Look.ON
var _night := false
var _t := 0.0
var _flash := 0.0  # 敲门那一下的亮光，1 → 0
var _picture := TextureRect.new()
var _lamp := Control.new()  # 门灯：盖在图上画
var _day: Texture2D
var _dark: Texture2D


func _ready() -> void:
	mouse_filter = Control.MOUSE_FILTER_IGNORE
	visible = false
	size = UiStyle.HOUSE_SIZE
	_day = load(UiStyle.HOUSE_DAY)
	_dark = load(UiStyle.HOUSE_NIGHT)
	_picture.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
	_picture.stretch_mode = TextureRect.STRETCH_SCALE
	_picture.size = size
	_picture.mouse_filter = Control.MOUSE_FILTER_IGNORE
	var material := ShaderMaterial.new()
	material.shader = load(UiStyle.HOUSE_SHADER)
	_picture.material = material
	add_child(_picture)
	_lamp.size = size
	_lamp.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_lamp.draw.connect(_draw_lamp)
	add_child(_lamp)
	_apply()


func set_look(look: Look) -> void:
	if look != _look:
		_look = look
		_apply()


## 夜里：换成夜里那张
func set_night(on: bool) -> void:
	if on != _night:
		_night = on
		_apply()


## 他双击敲门：门灯亮一下
func knock() -> void:
	_flash = 1.0
	_lamp.queue_redraw()


func _process(delta: float) -> void:
	if not visible or not (_breathing() or _flash > 0.0):
		return
	_t += delta
	_flash = maxf(0.0, _flash - delta / UiStyle.LIGHT_KNOCK_SECONDS)
	_lamp.queue_redraw()


func _breathing() -> bool:
	return _look == Look.ON or _look == Look.AWAY


func _apply() -> void:
	_picture.texture = _dark if _night else _day
	(_picture.material as ShaderMaterial).set_shader_parameter("gray", 1.0 if _look == Look.OFFLINE else 0.0)
	_lamp.queue_redraw()


## 门灯：一圈呼吸的光晕、一个状态色的芯、一圈棕线；断开时芯是空心的
func _draw_lamp() -> void:
	var color: Color = UiStyle.LIGHT_COLORS[_look]
	var at := UiStyle.HOUSE_LAMP_AT * size
	var breath := 0.5 + 0.5 * sin(_t * TAU / UiStyle.LIGHT_BREATH_SECONDS) if _breathing() else 1.0
	var glow := maxf(lerpf(UiStyle.LIGHT_GLOW_MIN, UiStyle.LIGHT_GLOW_MAX, breath), _flash)
	_lamp.draw_circle(at, UiStyle.HOUSE_LAMP_GLOW * (1.0 + 0.6 * _flash), Color(color, glow), true, -1.0, true)
	var core := UiStyle.HOUSE_LAMP_CORE
	if _look == Look.OFFLINE:
		_lamp.draw_circle(at, core, UiStyle.COLOR_BUBBLE_BG, true, -1.0, true)
		_lamp.draw_arc(at, core, 0.0, TAU, 24, color, 2.0, true)
	else:
		_lamp.draw_circle(at, core, color.lerp(Color.WHITE, 0.5 * _flash), true, -1.0, true)
		_lamp.draw_arc(at, core, 0.0, TAU, 24, UiStyle.EYE_COLOR_LINE, 1.5, true)
