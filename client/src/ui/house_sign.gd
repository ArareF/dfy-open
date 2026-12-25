class_name HouseSign
extends VBoxContainer
## 小房子旁边的立牌（11-22，取代原来灯上的小窗）：一块木牌插在地上，写她在干什么，底下一行到几点。
## 今天出过事时牌子上多一个叹号。鼠标停上去（open）展开成一块板子：三根指针、今天花的钱、出的那件事。
## 上面一行字是身体广播的 state（马上变），其余的是隔一阵向监视器要的那一份（Vitals.digest 挑好的）。
## 只管画：鼠标在不在上面由 main.gd 按位置判。

var _board := Paper.Sheet.new(Vector2(UiStyle.EYE_SPACING, UiStyle.EYE_GAP - 2.0))
var _text := Label.new()
var _mark: EyeIcons.Icon
var _sub := Label.new()
var _more := VBoxContainer.new()  # 展开才有的那一截
var _rows: Array[VitalsParts.GaugeRow] = []
var _spend := Label.new()
var _chip := Label.new()
var _open := false
var _has_more := false  # 监视器那份要到了、里面有指针


func _ready() -> void:
	mouse_filter = Control.MOUSE_FILTER_IGNORE
	visible = false
	add_theme_constant_override("separation", 0)
	_board.fill = UiStyle.EYE_COLOR_SAND
	_board.lip_color = UiStyle.EYE_COLOR_SAND_SHADE
	_board.radius = [UiStyle.EYE_FIELD_RADIUS]
	_board.mouse_filter = Control.MOUSE_FILTER_IGNORE
	add_child(_board)
	var box := VBoxContainer.new()
	box.add_theme_constant_override("separation", 1)
	box.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_board.add_child(box)

	var head := HBoxContainer.new()
	head.alignment = BoxContainer.ALIGNMENT_CENTER
	head.add_theme_constant_override("separation", 4)
	box.add_child(head)
	_text.add_theme_color_override("font_color", UiStyle.EYE_COLOR_INK)
	_text.add_theme_font_size_override("font_size", UiStyle.FONT_SIZE)
	head.add_child(_text)
	_mark = EyeIcons.Icon.new(EyeIcons.Glyph.WARN, 16.0, UiStyle.EYE_COLOR_WARN_INK)
	head.add_child(_mark)
	_sub.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	_sub.add_theme_color_override("font_color", UiStyle.EYE_COLOR_MUTED)
	_sub.add_theme_font_size_override("font_size", UiStyle.FONT_SIZE_SMALL - 1)
	box.add_child(_sub)

	_more.add_theme_constant_override("separation", UiStyle.EYE_GAP - 3)
	_more.custom_minimum_size.x = UiStyle.HOUSE_BOARD_WIDTH
	box.add_child(_more)
	var gap := Control.new()
	gap.custom_minimum_size.y = 2.0
	_more.add_child(gap)
	for k in Vitals.GAUGES.size():
		var row := VitalsParts.GaugeRow.new()
		_more.add_child(row)
		_rows.append(row)
	_more.add_child(VitalsParts.Dashes.new())
	var pay := HBoxContainer.new()
	pay.add_theme_constant_override("separation", UiStyle.EYE_GAP - 2)
	_more.add_child(pay)
	pay.add_child(EyeIcons.Icon.new(EyeIcons.Glyph.COIN, 18.0, UiStyle.EYE_COLOR_GOLD_DEEP))
	_spend.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_spend.add_theme_color_override("font_color", UiStyle.EYE_COLOR_INK)
	_spend.add_theme_font_size_override("font_size", UiStyle.FONT_SIZE + 1)
	pay.add_child(_spend)
	var today := Label.new()
	today.text = UiStyle.EYE_HOME_TEXT_TODAY
	today.add_theme_color_override("font_color", UiStyle.EYE_COLOR_MUTED)
	today.add_theme_font_size_override("font_size", UiStyle.FONT_SIZE_SMALL - 1)
	pay.add_child(today)
	_chip.autowrap_mode = TextServer.AUTOWRAP_ARBITRARY
	_chip.add_theme_font_size_override("font_size", UiStyle.FONT_SIZE_SMALL - 1)
	_more.add_child(_chip)

	var post := Control.new()  # 插在地上的那根桩
	post.custom_minimum_size = Vector2(0.0, UiStyle.HOUSE_SIGN_POST.y)
	post.mouse_filter = Control.MOUSE_FILTER_IGNORE
	post.draw.connect(func() -> void:
		var w := UiStyle.HOUSE_SIGN_POST.x
		post.draw_rect(Rect2((post.size.x - w) / 2.0, -UiStyle.EYE_LIP, w, post.size.y + UiStyle.EYE_LIP), UiStyle.EYE_COLOR_LINE))
	add_child(post)
	show_vitals(Vitals.blank())
	_fold()


## 牌子上那一行：她在干什么（敲门的结果临时盖在上面）
func set_text(text: String) -> void:
	if _text.text != text:
		_text.text = text


## 监视器那一份（Vitals.digest 挑好的；还没要到是 Vitals.blank()，这次没要到是 Vitals.unreachable()）
func show_vitals(view: Dictionary) -> void:
	_sub.text = UiStyle.TEXT_SIGN_UNTIL % view["until"] if view["until"] != "" else ""
	_sub.visible = _sub.text != ""
	var gauges: Array = view["gauges"]
	_has_more = not gauges.is_empty()
	for k in mini(gauges.size(), _rows.size()):
		_rows[k].show_gauge(gauges[k])
		_rows[k].modulate.a = UiStyle.EYE_HOME_STALE_ALPHA if view["stale"] else 1.0
	_spend.text = view["spend"]
	var chip: Dictionary = view["chip"]
	_mark.visible = not chip.is_empty()
	_chip.visible = not chip.is_empty()
	if not chip.is_empty():
		var ink := UiStyle.EYE_COLOR_BAD_INK if chip["bad"] else UiStyle.EYE_COLOR_WARN_INK
		_mark.paint(EyeIcons.Glyph.WARN, ink)
		_chip.text = ("%s　%s" % [chip["head"], chip["text"]]).strip_edges()
		_chip.add_theme_color_override("font_color", ink)
	_fold()


## 展开 / 收回
func set_open(on: bool) -> void:
	if on != _open:
		_open = on
		_fold()


func _fold() -> void:
	_more.visible = _open and _has_more
	reset_size()
