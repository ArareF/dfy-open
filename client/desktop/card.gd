extends PanelContainer
signal shown
var c: Dictionary
var transition: Tween
var opened := false

func reveal(on: bool) -> void:
	opened = on
	if transition:
		transition.kill()
	if on:
		if not visible:
			modulate.a = 0
		show()
		shown.emit()
	transition = create_tween().set_trans(Tween.TRANS_CUBIC).set_ease(Tween.EASE_OUT)
	transition.tween_property(self, "modulate:a", 1.0 if on else 0.0, c.motion_seconds)
	if not on:
		transition.tween_callback(hide)

func _process(_delta: float) -> void:
	if visible:
		size.y = get_combined_minimum_size().y
