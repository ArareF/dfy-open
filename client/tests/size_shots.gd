extends SceneTree
## 她的几个样子、房子、屋里按桌面上真画的大小排成一排，存成 PNG 比大小：探头（右、下）、靠墙（插兜、玩手机）、被拎起来、房子、屋里。
## 大小照 src/app/main.gd 的 _apply_sizes 抄的（形象大小乘在最外面，房子和屋里画成和她靠墙站着一样高）。要开窗口，不能 --headless。
## 跑法（在 client/ 里）：Godot_v4.7.2-stable_win64_console.exe --path . --resolution 1800x560 --script tests/size_shots.gd -- <输出目录> [形象大小=1.0]

const SIZE := Vector2i(1800, 560)
const GROUND := 540.0
const GAP := 24.0
const STATES := [["peek_right", "right"], ["peek_bottom", "bottom"], ["lean_idle_right", "right"], ["lean_phone_right", "right"], ["held", ""]]


func _initialize() -> void:
	var args := OS.get_cmdline_user_args()
	if args.is_empty():
		printerr("size_shots: 要给输出目录")
		quit(2)
		return
	var figure := float(args[1]) if args.size() > 1 else 1.0
	root.size = SIZE
	var host := Control.new()
	host.set_anchors_preset(Control.PRESET_FULL_RECT)
	root.add_child(host)
	var back := ColorRect.new()
	back.color = Color("#e3e8ef")
	back.set_anchors_preset(Control.PRESET_FULL_RECT)
	host.add_child(back)
	var line := ColorRect.new()
	line.color = Color("#b8c0cc")
	line.position = Vector2(0.0, GROUND)
	line.size = Vector2(SIZE.x, 1.0)
	host.add_child(line)
	var x := GAP
	for s: Array in STATES:
		var avatar := Avatar.new()
		host.add_child(avatar)
		await process_frame
		avatar.setup(CharacterPack.load_pack("placeholder"), UiStyle.AVATAR_HEIGHT * figure)
		avatar.set_online(true)
		if s[1] != "":
			avatar.set_edge(s[1])
			avatar.set_doing(s[0].begins_with("peek"), "phone" if s[0].contains("phone") else "idle")
		else:
			avatar.set_held(true)
		await process_frame
		var rect: Rect2 = avatar.edge_rect(s[1]) if s[1] != "" else avatar.content_rect().grow(0.0)
		if s[1] == "":
			rect.position -= avatar.position
		avatar.position = Vector2(x - rect.position.x, GROUND - rect.end.y)
		x += rect.size.x + GAP
	var house := AwayHouse.new()
	host.add_child(house)
	await process_frame
	house.visible = true
	house.scale = Vector2.ONE * UiStyle.HOUSE_HEIGHT * figure / UiStyle.HOUSE_SIZE.y
	house.position = Vector2(x, GROUND - house.size.y * house.scale.y)
	x += house.size.x * house.scale.x + GAP
	var room := RoomView.new()
	host.add_child(room)
	await process_frame
	room.visible = true
	room.scale = Vector2.ONE * UiStyle.HOUSE_HEIGHT * figure / UiStyle.ROOM_SIZE.y
	room.position = Vector2(x, GROUND - room.size.y * room.scale.y)
	await create_timer(1.2).timeout
	for i in 4:
		await process_frame
	RenderingServer.force_draw()
	var path := args[0].path_join("sizes_%d.png" % roundi(figure * 100.0))
	root.get_texture().get_image().save_png(path)
	print("saved ", path)
	quit(0)
