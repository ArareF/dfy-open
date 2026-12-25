extends SceneTree

var _failed := 0


func _initialize() -> void:
	call_deferred("_run")


func _run() -> void:
	var cached := Paper.box(Color.WHITE, Color.BLACK, [UiStyle.EYE_CARD_RADIUS])
	var initial := Paper._boxes.size()
	var paper: Variant = load("res://src/eye/paper.gd")
	if paper.has_method("make_box"):
		var style: StyleBoxFlat = paper.make_box(Color.WHITE, Color.BLACK, [UiStyle.EYE_CARD_RADIUS])
		for i in range(1, 20):
			style.border_color.a = i / 20.0
		_check(Paper._boxes.size() == initial and cached.border_color.a == 1.0, "动态边框不写全局缓存")
	else:
		_check(false, "动态边框需要独立的样式")
	var link := BodyLink.new()
	root.add_child(link)
	var responses := []
	link._asks["test"] = {"done": func(answer: Dictionary) -> void: responses.append(answer)}
	link.set_privacy(true)
	link.set_privacy(true)
	_check(link.asking() == 0 and responses == [{"error": "开了隐私模式"}], "开隐私模式时只结束一次在途请求")
	link.free()
	var messages := EyeMessages.new()
	root.add_child(messages)
	messages._to_bottom()
	root.remove_child(messages)
	await process_frame
	await process_frame
	messages.free()
	print("eye_cleanup_test: %s" % ("通过" if _failed == 0 else "%d 条失败" % _failed))
	quit(0 if _failed == 0 else 1)


func _check(ok: bool, label: String) -> void:
	if not ok:
		_failed += 1
		printerr("失败：%s" % label)
