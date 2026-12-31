extends RefCounted
var app: Node

func run(client: Node) -> void:
	app = client
	await _wait(1)
	await _shot("01_不在这台")
	app._show_room()
	for scene in ["idle", "phone", "desk", "rest", "studio", "asleep", "draw", "chess"]:
		var preview: Dictionary = app.state.duplicate(true)
		preview.scene = scene
		preview.asleep = scene == "asleep"
		preview.doing = {"idle": "在歇着", "phone": "在看手机", "desk": "在看书", "rest": "有点累，躺一会儿", "studio": "在做音乐", "asleep": "睡着了", "draw": "在画画", "chess": "在下棋"}[scene]
		app.room.refresh(preview)
		await _shot("屋里_%s" % scene)
	app._action("fun")
	await _shot("屋里_娱乐")
	app._action("works")
	await _shot("屋里_作品集")
	app.room.reveal(false)
	app._text("过来")
	await _wait(0.4)
	_clear_chat()
	await _shot("03_在这台_收着")
	app.chat.open_input()
	await _shot("04_在这台_输入条")
	app.chat.input.text = "等一下"
	_key(KEY_ENTER)
	await _shot("05_等确认")
	assert(app.chat.rows[-1].pending)
	await _wait(0.8)
	await _shot("06_正在出声")
	assert(app.speech.player.playing and not app.chat.rows[0].pending)
	app._switch("voice", false)
	assert(not app.speech.player.playing)
	await _shot("07_关声留字")
	await _wait(7)
	app.chat.add_message("mine-preview", "我刚到家，鞋都湿了。", true)
	app.chat.add_message("her-preview", "先暖和一下，别着凉。", false)
	app.chat.finish("her-preview")
	await _shot("08_一来一回")
	app.chat.input.text = "第一行"
	app.chat.input.set_caret_column(3)
	_key(KEY_ENTER, true)
	await app.get_tree().process_frame
	assert(app.chat.input.get_line_count() == 2)
	app.chat.input.text = "第一行\n第二行\n第三行\n第四行\n第五行"
	app.chat._edited()
	await _shot("09_输入长高")
	app.chat.input.clear()
	app.chat._edited()
	app.chat.request_history()
	await _wait(0.3)
	await _shot("10_翻聊过的")
	var first_before: float = app.chat.before
	app.chat.request_history()
	await _wait(0.2)
	assert(app.chat.before < first_before)
	app.chat.close_history()
	app.chat.close_input()
	app.menu.open(Vector2(480, 300), app.state, app.settings, Vector2(app.get_window().size), false)
	await _shot("11_右键菜单")
	app.menu.reveal(false)
	app.preferences.open(false)
	await _shot("12_设置_平时")
	app.settings.avatar_scale = 0.75
	app.settings.text_scale = 1.25
	app._sizes()
	app._place()
	await _shot("12_独立大小")
	app.settings.avatar_scale = 1.0
	app.settings.text_scale = 1.0
	app._sizes()
	app.avatar.hide()
	app.preferences.open(true)
	app.preferences.fields.server.text = ""
	app.preferences.fields.token.text = ""
	await _shot("13_设置_第一次")
	app.preferences.reveal(false)
	app._show_state()
	app._text("断线")
	await _wait(0.3)
	_clear_chat()
	await _shot("14_连不上")
	assert(app.chat.notice_box.visible)
	app._text("连上")
	app._text("睡觉")
	await _wait(0.3)
	assert(app.avatar.asleep)
	_clear_chat()
	await _shot("15_睡着")
	assert(not app.chat.notice_box.visible)
	app._text("醒来")
	await _wait(0.3)
	assert(not app.avatar.asleep and not app.avatar.clip.is_empty())
	_clear_chat()
	app._switch("private", true)
	assert(app.chat.rows.is_empty() and app.chat.past.is_empty() and app.speech.current.is_empty() and app.speech.queue.is_empty())
	await _shot("16_隐私")
	app._switch("private", false)
	app._receive({"type": "update", "version": "新版本"}, PackedByteArray())
	app.preferences.open(false)
	await _shot("17_新版")
	app.preferences.reveal(false)
	await _wait(0.3)
	app.chat.open_input()
	app.chat.add_message("edge-her", "我在这边。", false)
	app.chat.finish("edge-her")
	app.chat.add_message("edge-mine", "看见你啦。", true)
	for edge in ["left", "top"]:
		app.edge = edge
		app.state.watching = true
		app.settings.switches.picture = true
		app._show_state()
		app._place()
		await _shot("18_贴着" + ("左边" if edge == "left" else "上边"))
	app.avatar.touched = "head"
	var head: Array = app.avatar.manifest.states[app.avatar.state_name].touch.head
	app.avatar.touch_at(app.avatar.rig.to_global(Vector2(head[0], head[1])))
	await _shot("19_摸头")
	app.avatar.touched = ""
	app.edge = "right"
	app.state.watching = false
	app.state.scene = "phone"
	app._show_state()
	app._place()
	await _shot("20_手机姿势")
	app.state.scene = "draw"
	app._show_state()
	await _shot("21_画画时插兜")
	app.state.watching = true
	app.state.listening = true
	app.settings.switches.mic = true
	app._show_state()
	app.chat.close_input()
	await _shot("22_正在看和听")
	app._receive({"type": "capture", "phase": "recording"}, PackedByteArray())
	await _shot("23_正在录音")
	app._receive({"type": "capture", "phase": "waiting", "id": "heard-preview"}, PackedByteArray())
	await _shot("24_正在听写")
	app._receive({"type": "heard", "id": "heard-preview", "text": "听见我了吗"}, PackedByteArray())
	await _shot("25_听写回显")
	app.chat.close_input()
	app._text("重连")
	await _wait(2)
	assert(app.online)
	app.get_tree().quit()

func _clear_chat() -> void:
	for row in app.chat.rows.duplicate():
		app.chat._remove(row)

func _wait(seconds: float) -> void:
	await app.get_tree().create_timer(seconds).timeout

func _shot(name: String) -> void:
	await _wait(0.35)
	await RenderingServer.frame_post_draw
	for panel in [app.room, app.preferences, app.menu]:
		if panel.visible:
			assert(panel.get_global_rect().end.y <= app.get_window().size.y, name + " 超出窗口：" + str(panel.get_global_rect()))
	var image: Image = app.get_viewport().get_texture().get_image()
	image.save_png("res://shots/" + name + ".png")
	for rect in app.shape:
		image.fill_rect(Rect2i(rect.grow(1)), Color.TRANSPARENT)
	var left := image.get_used_rect()
	var strongest := 0.0
	for y in range(left.position.y, left.end.y):
		for x in range(left.position.x, left.end.x):
			strongest = maxf(strongest, image.get_pixel(x, y).a)
	assert(strongest < 0.1, name + " 有东西画在窗口留出的地方外面：" + str(left) + str(strongest))

func _key(key: Key, shift := false) -> void:
	var event := InputEventKey.new()
	event.keycode = key
	event.pressed = true
	event.shift_pressed = shift
	Input.parse_input_event(event)
	event = event.duplicate()
	event.pressed = false
	Input.parse_input_event(event)
