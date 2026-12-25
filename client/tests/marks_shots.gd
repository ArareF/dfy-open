extends SceneTree
## 桌面上她头顶那条小牌子（src/ui/her_marks.gd）几种情形排成一列，存成一张 PNG 看样子（11-23）：
## 安静、有声音没到线、正在录、送出去在等、又录又等、没成。要开窗口，不能 --headless。
## 跑法（在 client/ 里）：Godot_v4.7.2-stable_win64_console.exe --path . --resolution 360x420 --script tests/marks_shots.gd -- <输出目录>


func _initialize() -> void:
	var args := OS.get_cmdline_user_args()
	if args.is_empty():
		printerr("marks_shots: 要给输出目录")
		quit(2)
		return
	root.size = Vector2i(360, 420)
	root.content_scale_factor = 2.0
	var back := ColorRect.new()
	back.color = Color("#cfe6ff")
	back.set_anchors_preset(Control.PRESET_FULL_RECT)
	root.add_child(back)
	var box := VBoxContainer.new()
	box.position = Vector2(16.0, 12.0)
	box.add_theme_constant_override("separation", 8)
	back.add_child(box)
	var cases := [[0.0, false, 0, false], [0.5, false, 0, false], [0.8, true, 0, false], [0.0, false, 2, false],
		[0.7, true, 1, false], [0.0, false, 1, true]]
	for c in cases:
		var marks := HerMarks.new()
		box.add_child(marks)
		marks.set_marks(true, true, true)
		marks.set_level(c[0])
		marks.set_recording(c[1])
		marks.set_pending(c[2])
		if c[3]:
			marks.blink_lost()
		marks.custom_minimum_size = marks.get_combined_minimum_size()
	await create_timer(0.3).timeout
	for i in 4:
		await process_frame
	RenderingServer.force_draw()
	root.get_texture().get_image().save_png(args[0].path_join("marks.png"))
	print("saved marks")
	quit(0)
