class_name HerMarks
extends Control
## 她那头开着什么：挂在她头上的一条小牌子，两个小圆——眼睛是她在看（call 的 see）、耳朵是她在听（hear），
## 亮金色是开着；他开着麦克风、她也在听时，耳朵旁的小格子跟着他的音量跳。不写字。
## 小格子右边是他这句话走到哪了（11-23）：正在录这一段时小格子和牌子的边变橙红、亮一个红点（他停下以后还亮着，等静够了才切）；
## 切下来送出去、还在等写成字的，每段一个圈；到了圈就没了（他的话出在气泡里）；没成的闪一个叉。

var _see := false
var _hear := false
var _live := false  # 声音那一路通着（两头都开着）：小格子才跳
var _level := 0.0
var _recording := false  # 正在录一段
var _pending := 0  # 送出去了、还在等的有几段
var _lost_until := 0  # 叉留到什么时候（毫秒）


func _init() -> void:
	mouse_filter = Control.MOUSE_FILTER_IGNORE


func set_marks(see: bool, hear: bool, live: bool) -> void:
	if see == _see and hear == _hear and live == _live:
		return
	_see = see
	_hear = hear
	_live = live
	if not live:
		_level = 0.0
		_recording = false
	update_minimum_size()
	queue_redraw()


## 他的麦克风现在多响（0～1）
func set_level(level: float) -> void:
	if not _live:
		return
	_level = clampf(level, 0.0, 1.0)
	queue_redraw()


## 正在录一段（MicSense.recording_changed）
func set_recording(on: bool) -> void:
	_recording = on and _live
	queue_redraw()


## 送出去了、还在等的有几段（Picker.sound_pending）
func set_pending(count: int) -> void:
	_pending = count
	queue_redraw()


## 有一段没成：闪一个叉
func blink_lost() -> void:
	_lost_until = Time.get_ticks_msec() + int(UiStyle.DESK_MARK_LOST_SECONDS * 1000.0)
	queue_redraw()
	if is_inside_tree():  # 到点把叉擦掉
		get_tree().create_timer(UiStyle.DESK_MARK_LOST_SECONDS + 0.05).timeout.connect(queue_redraw)


func _get_minimum_size() -> Vector2:
	var pad := UiStyle.DESK_MARK_PAD
	var w := UiStyle.DESK_MARK_SIZE * 2.0 + UiStyle.DESK_MARK_GAP
	if _live:
		w += UiStyle.DESK_MARK_GAP + UiStyle.DESK_MARK_BARS * (UiStyle.DESK_MARK_BAR.x + 2.0)
		w += UiStyle.DESK_MARK_GAP + UiStyle.DESK_MARK_SLOTS * (UiStyle.DESK_MARK_SLOT + 3.0)
	return Vector2(w + pad.x * 2.0, UiStyle.DESK_MARK_SIZE + pad.y * 2.0)


func _draw() -> void:
	var box := Rect2(Vector2.ZERO, size)
	var sb := UiStyle.panel(UiStyle.COLOR_BUBBLE_BG, UiStyle.DESK_HOT if _recording else UiStyle.COLOR_BUBBLE_BORDER)
	sb.set_corner_radius_all(int(size.y / 2.0))
	draw_style_box(sb, box)
	var pad := UiStyle.DESK_MARK_PAD
	var d := UiStyle.DESK_MARK_SIZE
	var x := pad.x
	for item in [[DeskGlyph.Kind.EYE, _see], [DeskGlyph.Kind.EAR, _hear]]:
		var on: bool = item[1]
		var c := Vector2(x + d / 2.0, pad.y + d / 2.0)
		draw_circle(c, d / 2.0, UiStyle.DESK_GOLD if on else UiStyle.DESK_OFF_BG)
		var g := d * 0.64
		DeskGlyph.draw_glyph(self, item[0], UiStyle.DESK_INK if on else UiStyle.DESK_OFF_INK, Rect2(c - Vector2(g, g) / 2.0, Vector2(g, g)))
		x += d + UiStyle.DESK_MARK_GAP
	if not _live:
		return
	var bar := UiStyle.DESK_MARK_BAR
	var bottom := pad.y + d / 2.0 + bar.y / 2.0
	for i in UiStyle.DESK_MARK_BARS:
		# 中间的格子高、两边的矮，整体按音量伸缩；安静时留一点点
		var shape := 1.0 - absf(i - (UiStyle.DESK_MARK_BARS - 1) / 2.0) / UiStyle.DESK_MARK_BARS
		var h := maxf(2.0, bar.y * shape * _level)
		var ink := UiStyle.DESK_HOT if _recording else (UiStyle.DESK_GOLD if _level > 0.02 else UiStyle.DESK_OFF_INK)
		draw_rect(Rect2(x + i * (bar.x + 2.0), bottom - h, bar.x, h), ink)
	# 小格子右边的几个位子：先是正在录的红点，再是没成的叉，剩下的给在等的圈
	x += UiStyle.DESK_MARK_BARS * (bar.x + 2.0) + UiStyle.DESK_MARK_GAP
	var r := UiStyle.DESK_MARK_SLOT / 2.0
	var slot := 0
	var at := func(n: int) -> Vector2: return Vector2(x + r + n * (UiStyle.DESK_MARK_SLOT + 3.0), pad.y + d / 2.0)
	if _recording:
		draw_circle(at.call(slot), r, UiStyle.DESK_HOT, true, -1.0, true)
		slot += 1
	if Time.get_ticks_msec() < _lost_until and slot < UiStyle.DESK_MARK_SLOTS:
		var c: Vector2 = at.call(slot)
		draw_line(c - Vector2(r, r) * 0.7, c + Vector2(r, r) * 0.7, UiStyle.DESK_HOT, 2.0, true)
		draw_line(c - Vector2(r, -r) * 0.7, c + Vector2(r, -r) * 0.7, UiStyle.DESK_HOT, 2.0, true)
		slot += 1
	for i in mini(_pending, UiStyle.DESK_MARK_SLOTS - slot):
		draw_arc(at.call(slot + i), r - 1.0, 0.0, TAU, 24, UiStyle.DESK_GOLD_DEEP, 2.0, true)
