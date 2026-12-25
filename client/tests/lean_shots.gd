extends SceneTree
## 她贴着屏幕左边、右边时的样子，存成 PNG 看：在看他的屏幕时探头，没在看时背靠着那条边（插兜，做手机上的事时玩手机）。
## 用桌面同一份 DeskLayout.along_edge 贴边（不起整个应用、不连身体），高度不锁，这里放在屏幕中间偏下。
## 要开窗口，不能 --headless。
## 跑法（在 client/ 里）：Godot_v4.7.2-stable_win64_console.exe --path . --resolution 900x640 --script tests/lean_shots.gd -- <输出目录>

const SIZE := Vector2i(900, 640)
const DESK := Color("#1d2738")
const CASES := [  # [名字, 边, 在不在看他的屏幕, 身体发的 scene, 该画哪张]
	["right_seeing", "right", true, "idle", "peek_right"],
	["right_idle", "right", false, "idle", "lean_idle_right"],
	["right_phone", "right", false, "phone", "lean_phone_right"],
	["right_desk", "right", false, "desk", "lean_idle_right"],  # 包里没有这个 scene 的：插兜
	["left_idle", "left", false, "idle", "lean_idle_left"],
	["left_phone", "left", false, "phone", "lean_phone_left"],
	["top_idle", "top", false, "idle", "peek_top"],  # 上下边照旧探头
]


func _initialize() -> void:
	var args := OS.get_cmdline_user_args()
	if args.is_empty():
		printerr("lean_shots: 要给输出目录")
		quit(2)
		return
	root.size = SIZE
	var failed := 0
	for c: Array in CASES:
		if not await _shot(c, args[0].path_join("lean_%s.png" % c[0])):
			failed += 1
	quit(1 if failed else 0)


func _shot(c: Array, path: String) -> bool:
	var host := Control.new()
	host.set_anchors_preset(Control.PRESET_FULL_RECT)
	root.add_child(host)
	var back := ColorRect.new()
	back.color = DESK
	back.set_anchors_preset(Control.PRESET_FULL_RECT)
	host.add_child(back)
	var avatar := Avatar.new()
	host.add_child(avatar)
	await process_frame
	avatar.setup(CharacterPack.load_pack("placeholder"), UiStyle.AVATAR_HEIGHT)
	avatar.set_online(true)
	avatar.set_edge(c[1])
	avatar.set_doing(c[2], c[3])
	var shown: String = avatar._edge_state(c[1])
	var ok: bool = shown == c[4]
	if not ok:
		printerr("lean_shots: %s 画的是 %s，该是 %s" % [c[0], shown, c[4]])
	var rect := avatar.edge_rect(c[1])
	var area := Vector2(SIZE)
	avatar.position = DeskLayout.along_edge(c[1], rect, area * Vector2(0.5, 0.75), area)
	await create_timer(1.2).timeout  # 等上线的过场放完
	for i in 4:
		await process_frame
	RenderingServer.force_draw()
	root.get_texture().get_image().save_png(path)
	print("saved ", path, "" if ok else "  （画错了）")
	host.queue_free()
	await process_frame
	return ok
