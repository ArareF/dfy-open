extends SceneTree
## 桌面上她和身旁的聊天列（气泡、输入条）照真实尺寸摆出来，存成 PNG 对设计稿看比例（11-26）：
## 她站在右下（列在她左边，输入条在最下）、她贴着屏幕上边倒挂（整列倒过来，输入条在上）；浅色、深色桌面各一遍。
## 摆法照 src/app/main.gd 的 _layout 抄的（不起整个应用、不连身体）。要开窗口，不能 --headless。
## 跑法（在 client/ 里）：Godot_v4.7.2-stable_win64_console.exe --path . --resolution 900x640 --script tests/desk_shots.gd -- <输出目录> [聊天列大小=1.0]
## 聊天列大小不是 1 时，文件名后面带上百分比（desk_light_130.png）

const SIZE := Vector2i(900, 640)
const DESKS := {"light": Color("#e3e8ef"), "dark": Color("#1d2738")}


func _initialize() -> void:
	var args := OS.get_cmdline_user_args()
	if args.is_empty():
		printerr("desk_shots: 要给输出目录")
		quit(2)
		return
	root.size = SIZE
	var col := float(args[1]) if args.size() > 1 else 1.0
	var tail := "" if is_equal_approx(col, 1.0) else "_%d" % roundi(col * 100.0)
	for desk: String in DESKS:
		for top in [false, true]:
			await _shot(DESKS[desk], top, col, args[0].path_join("desk_%s%s%s.png" % [desk, "_top" if top else "", tail]))
	quit(0)


func _shot(color: Color, top: bool, col: float, path: String) -> void:
	var host := Control.new()
	host.set_anchors_preset(Control.PRESET_FULL_RECT)
	host.theme = UiStyle.build_theme()
	root.add_child(host)
	var back := ColorRect.new()
	back.color = color
	back.set_anchors_preset(Control.PRESET_FULL_RECT)
	host.add_child(back)
	var avatar := Avatar.new()
	var bubbles := BubbleStack.new()
	var bar := ControlBar.new()
	for node in [avatar, bubbles, bar]:
		host.add_child(node)
	await process_frame
	avatar.setup(CharacterPack.load_pack("placeholder"), UiStyle.AVATAR_HEIGHT)
	avatar.set_online(true)
	if top and avatar.can_peek():
		avatar.set_edge("top")
		avatar.position = Vector2(680.0, -avatar.edge_rect("top").position.y)
	else:
		avatar.position = Vector2(700.0, 620.0)
	bubbles.set_flipped(top)
	bubbles.add_her("今天的雨好大，窗外全是白的。")
	bubbles.add_mine("我也刚到家，鞋都湿了", "1", true)
	bubbles.add_her("那先去换双袜子吧，别着凉。我在这儿等你。")
	bar.show_input()
	bar.set_gives(false, true, true)
	await create_timer(1.2).timeout  # 等上线的过场放完
	var content := avatar.content_rect()
	bubbles.scale = Vector2.ONE * col
	bar.scale = bubbles.scale
	var x := content.position.x - UiStyle.COLUMN_GAP - UiStyle.BUBBLE_WIDTH * col
	var anchor := avatar.position
	bubbles.set_side(false)
	bar.size = Vector2(UiStyle.BUBBLE_WIDTH, bar.get_combined_minimum_size().y)
	var h := bubbles.get_combined_minimum_size().y
	bubbles.size = Vector2(UiStyle.BUBBLE_WIDTH, h)
	var gap := UiStyle.BUBBLE_SPACING * col
	if top:
		bar.position = Vector2(x, maxf(content.position.y, 0.0))
		bubbles.position = Vector2(x, bar.position.y + bar.size.y * col + gap)
	else:
		bar.position = Vector2(x, anchor.y - bar.size.y * col)
		bubbles.position = Vector2(x, bar.position.y - gap - h * col)
	await create_timer(0.3).timeout
	for i in 4:
		await process_frame
	RenderingServer.force_draw()
	root.get_texture().get_image().save_png(path)
	print("saved ", path)
	host.queue_free()
	await process_frame
