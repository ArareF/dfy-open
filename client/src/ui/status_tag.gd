class_name StatusTag
extends PanelContainer
## 被同名设备顶掉时占在形象位置上的小状态牌（拖动和右键菜单都落在它身上）；在装耳朵时挂在她头顶。

var _label := Label.new()


func _ready() -> void:
	add_theme_stylebox_override("panel", UiStyle.panel(UiStyle.COLOR_STATUS_BG, UiStyle.COLOR_BUBBLE_BORDER))
	mouse_filter = Control.MOUSE_FILTER_IGNORE
	_label.add_theme_color_override("font_color", UiStyle.COLOR_TEXT_MUTED)
	add_child(_label)
	visible = false


func show_text(text: String) -> void:
	_label.text = text
	visible = true
